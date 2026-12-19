"""One read-only recovery window, shared by game-specific control policies.

The request carries admissible destinations, not executable actions. Only the
local IA can accept a fresh observation or advance its transaction ledger.
"""

import time
from dataclasses import dataclass, field

from .state_watch import Limits, StateWatch
from .terra import Recheck


@dataclass
class Supervisor:
    game: str
    advisor: object = None
    owned: bool = False
    reviews: list = field(default_factory=list)
    recent: list = field(default_factory=list)
    disposition: str | None = None
    restarts: int = 0
    check: object = None
    context: dict = field(default_factory=dict)

    def record(self, node, scene, intent=None):
        item = {"node": node, "scene": scene, "intent": intent}
        if not self.recent or self.recent[-1] != item:
            self.recent.append(item)
            del self.recent[:-5]

    def window(self, node, *, unknown=8):
        return ReviewWindow(self, node, unknown)

    @property
    def preserve(self):
        return self.disposition in ("hold", "escalate")

    def archive(self, report):
        if self.reviews:
            report["external_reviews"] = list(self.reviews)
        if self.disposition:
            report["disposition"] = self.disposition
        if self.restarts:
            report["restarts"] = self.restarts


class ReviewWindow:
    def __init__(self, owner, node, unknown):
        self.owner = owner
        self.node = node
        self.gate = Recheck(owner.advisor)
        self.watch = StateWatch(Limits(unknown_s=unknown))
        self.start = time.monotonic()
        self.attempted = False
        self.duration = 0

    def context(self, frame, scene, expected, targets, pending, startup, level):
        allowed = ["hold", "escalate"]
        if not pending:
            allowed.extend(("wait", "observe"))
            allowed.extend(sorted(k for k, v in targets.items() if v))
            if self.owner.owned:
                allowed.append("abort")
                if startup and self.owner.restarts < 3:
                    allowed.append("restart")
        return {
            "episode": f"{frame.session_id}:{frame.frame_id}",
            "state": self.node,
            "observed": scene,
            "expected": sorted(expected),
            "allowed": allowed,
            "targets": {} if pending else {k: sorted(v) for k, v in targets.items() if v},
            "owned": self.owner.owned,
            "restarts": self.owner.restarts,
            "elapsed_s": round(time.monotonic() - self.start, 3),
            "level": level,
            "recent": self.owner.recent.copy(),
            "task": self.owner.context.copy(),
        }

    def ask(
        self,
        frame,
        trigger,
        *,
        scene,
        expected=(),
        targets=None,
        pending=False,
        startup=False,
        issues=(),
        level="local",
        attempts=None,
        trace=None,
    ):
        if (
            self.attempted
            or frame is None
            or frame.window.game != self.owner.game
            or frame.origin != "WGC"
            or not frame.input_ready
            or not frame.window.is_foreground
        ):
            return False
        self.attempted = True
        ctx = self.context(frame, scene, expected, targets or {}, pending, startup, level)
        if self.owner.check:
            self.owner.check()
        count = self.watch.attempts if attempts is None else attempts
        ok = self.gate.ask(
            frame,
            self.node,
            trigger,
            count,
            pending=pending,
            issues=issues,
            control=ctx,
        )
        if self.owner.check:
            self.owner.check()
        result = self.gate.result or {
            "choice": "hold",
            "scene": "UNKNOWN",
            "reason": "no live reviewer",
        }
        audit = dict(
            result,
            phase=self.node,
            trigger=trigger,
            attempts=count,
            observed=scene,
            pending=pending,
            frame_id=frame.frame_id,
            session_id=frame.session_id,
            captured_ns=frame.captured_ns,
        )
        if trace:
            trace.append("external_review" if self.gate.result else "self_check", result=audit)
        if self.gate.result:
            self.owner.reviews.append(audit)
        if not ok:
            if self.owner.advisor:
                self.owner.disposition = result["choice"]
            return False
        self.duration = 30 if result["choice"] == "wait" else 12
        self.watch.reset()
        return True

    def fresh(self, frame):
        return self.gate.fresh(frame)

    def agrees(self, scene):
        return self.gate.agrees(scene)

    def unresolved(self):
        if self.owner.advisor and self.owner.disposition is None:
            self.owner.disposition = "hold"
