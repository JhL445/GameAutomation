"""One read-only recovery window, shared by game-specific control policies.

The request carries admissible destinations, not executable actions. Only the
local IA can accept a fresh observation or advance its transaction ledger.
"""

import time
from dataclasses import dataclass, field

from .state_watch import Limits, StateWatch
from .terra import Recheck
from . import incidents as ledger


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
    incidents: list = field(default_factory=list)
    on_change: object = None

    def changed(self):
        if self.on_change:
            self.on_change()

    def confirm(self, frame, scene, node):
        if self.incidents:
            before = sum(r["status"] == "open" for r in self.incidents)
            ledger.verified(self.incidents, frame, scene, node, restarted=self.restarts > 0)
            if sum(r["status"] == "open" for r in self.incidents) < before:
                self.changed()

    def finish(self):
        ledger.finish(self.incidents)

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
        if self.game == "wuthering" and self.context.get("resource_download"):
            report["resource_download"] = self.context["resource_download"].copy()
        if self.game == "wuthering" and self.context.get("maintenance_until"):
            report["maintenance_until"] = self.context["maintenance_until"]
            report["notice_closed"] = self.context.get("notice_closed", False)
        if self.incidents:
            report["incidents"] = list(self.incidents)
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
        self.trigger = None
        self.duration = 0
        self.interruption = ledger.Interruption(self)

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
        incident=None,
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
        self.trigger = trigger
        ctx = self.context(frame, scene, expected, targets or {}, pending, startup, level)
        if scene == "UPDATE_REQUIRED":
            ctx["allowed"] = ["hold", "escalate"]
        if self.owner.check:
            self.owner.check()
        count = self.watch.attempts if attempts is None else attempts
        if incident is None:
            kind = "loading" if startup and trigger in ("timeout", "unknown") else trigger
            incident = ledger.begin(
                self.owner.incidents,
                self.node,
                frame,
                scene,
                kind,
                trigger,
                startup=startup,
                pending=pending,
                attempts=count,
            )
        ctx.update(
            incident=incident["kind"],
            startup=startup,
            fault_frame=incident.get("frame"),
            observed_s=incident.get("observed_s"),
        )
        self.owner.changed()
        called = time.monotonic()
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
        if self.owner.advisor:
            incident.update(
                external=result["choice"],
                reply_valid=self.gate.accepted,
                reason=result.get("reason", ""),
                elapsed_s=round(time.monotonic() - called, 3),
                review_frame=ledger.reference(frame, scene),
            )
            self.owner.changed()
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

    def network_after_wait(self):
        """A confirmed new network overlay may interrupt one previous loading wait."""
        if (
            self.attempted
            and self.trigger != "network"
            and (self.gate.result or {}).get("choice") == "wait"
        ):
            self.gate = Recheck(self.owner.advisor)
            self.attempted = False

    def agrees(self, scene):
        return self.gate.agrees(scene)

    def unresolved(self):
        if self.owner.advisor and self.owner.disposition is None:
            self.owner.disposition = "hold"
