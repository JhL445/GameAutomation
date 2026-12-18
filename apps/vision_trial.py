"""Read-only navigation experiment. The IA owns retries and the task graph, not VP."""

from dataclasses import dataclass
from typing import NamedTuple

from visual_processing.stream import VisionRequest


class Move(NamedTuple):
    intent: str
    destination: str
    operation: str | None = None
    box: tuple | None = None

    @classmethod
    def element(cls, obs, key, destination):
        matches = [e for e in obs.elements if e.get("id") == key and e.get("box_client")]
        if len(matches) == 1:
            return cls(key, destination, "click_element", tuple(matches[0]["box_client"]))
        return None


@dataclass(frozen=True)
class Plan:
    request: VisionRequest
    grace: float = 2.5
    timeout: float = 14
    # Wait for freshly loaded HUDs and ignore partially drawn menu frames.
    settle: float = 0.55
    failures: int = 3
    stable_world: float = 3


class AttemptBudget:
    """Count completed local probes, never the individual levels of an upgrade."""

    def __init__(self, phase, plan, start_ns):
        self.phase, self.plan, self.start_ns = phase, plan, start_ns
        self.attempts = 0
        self.retry_ns = 0
        self.last_ns = -1
        self.previous = None
        self.first_ns = 0
        self.last_id = None
        self.unresolved = 0

    def next_request(self, item, result):
        """Hold a successful reading through confirmation. Throttle slow startup."""
        req = item.request
        d = item.decision
        if result == "retry":
            return VisionRequest("L3", 2, req.fields)
        if result == "confirm" or (self.phase == "entry" and d.kind == "accept"):
            self.unresolved = 0
            # Confirm at least at L2 even if the classifier already knows the page.
            level = max(req.level, "L2")
            return VisionRequest(level, 3 if level == "L2" else 2, req.fields)
        if self.phase in ("entry", "world") and req.level == "L3" and d.kind in ("review", "wait"):
            self.unresolved += 1
            if self.unresolved >= 3:
                return VisionRequest("L3", 1, req.fields)
        return None

    def update(self, item, move):
        obs, d = item.observation, item.decision
        f = obs.frame
        now = f.captured_ns
        if now <= self.last_ns:
            return "stale"
        if now - self.last_ns > 1_300_000_000:
            self.previous = None
        self.last_ns = now
        age = (now - self.start_ns) / 1e9
        if age >= self.plan.timeout:
            return "timeout"
        if move and d.kind in ("accept", "partial") and f.input_ready:
            # Consecutive observations of the same verified view and control only.
            key = (
                obs.scene,
                move,
                obs.facts.get("tab"),
                obs.facts.get("activity"),
                obs.facts.get("target_name"),
                obs.facts.get("target"),
                f.window.is_foreground,
            )
            if self.previous != key or self.last_id + 1 != f.frame_id:
                self.first_ns = now
            self.previous, self.last_id = key, f.frame_id
            # Read the open world repeatedly before sending a menu hotkey.
            stable = (
                self.plan.stable_world
                if obs.scene == "WORLD" and self.phase in ("world", "entry")
                else 0.15
            )
            if age >= self.plan.settle and (now - self.first_ns) / 1e9 >= stable:
                return "ready"
            return "confirm"
        self.previous = None
        return self._miss(now, d.kind, f.input_ready)

    def replay_miss(self, row):
        """Replay a historical failed check, never confer readiness on a replay frame."""
        now = row["captured_ns"]
        if now <= self.last_ns:
            return "stale"
        self.last_ns = now
        if now - self.start_ns >= self.plan.timeout * 1e9:
            return "timeout"
        return self._miss(now, row["decision"], row["ready"] is True)

    def escalate(self, advisor, frame, local, issues):
        """Share the same escalation boundary between captured and replayed failures."""
        if not advisor or local not in ("exhausted", "timeout"):
            return None
        if frame.captured_ns != self.last_ns or (
            local == "timeout" and self.last_ns - self.start_ns < self.plan.timeout * 1e9
        ):
            return None
        return advisor.review(
            frame.window.game,
            self.phase,
            local,
            self.attempts,
            self.plan.failures,
            frame.pixels,
            issues=issues,
        )

    def _miss(self, now, kind, usable):
        age = (now - self.start_ns) / 1e9
        if kind in ("wait", "upgrade"):
            return kind
        if age < self.plan.grace or now < self.retry_ns or not usable:
            return "settle"
        self.attempts += 1
        self.retry_ns = now + int((2.5 if self.plan.timeout >= 60 else 1.2) * 1e9)
        if self.attempts >= self.plan.failures:
            return "exhausted"
        return "retry"


def profile_plans(policy):
    return {
        "entry": Plan(VisionRequest("L1", 2), grace=35, timeout=120, settle=1, failures=4),
        "world": Plan(policy.STANDARD, grace=48, timeout=150, failures=4),
        "daily": Plan(policy.DAILY_PROGRESS),
        "detail": Plan(policy.DETAIL, settle=0.25),
        "return": Plan(policy.STANDARD),
    }
