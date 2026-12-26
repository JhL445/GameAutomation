"""Action feedback for slow UI transitions. No frame capture, input or agent I/O.

The caller owns the deadline, response validation and business postcondition.
Only a named reversible edge can propose a re-send. Counts survive re-binding.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    retries: int = 2
    failures: int = 3
    grace_ms: int = 1500
    interval_ms: int = 1000


# Keys describe direct navigation only. No generic fallback for a click, key,
# payment, reward, toggle, combat action or user-supplied target.
TAB = Rule()
REVIEW_ONLY = Rule(retries=0, grace_ms=2500)
COUNTER = Rule(retries=1, grace_ms=3000)
RULES = {
    "starrail": {
        "OPEN_DAILY_TAB": TAB,
        "OPEN_BUILD": TAB,
        "OPEN_MISSIONS": TAB,
        "OPEN_REWARDS": TAB,
    },
    "wuthering": {"GUIDE>DAILY": TAB, "GUIDE>TARGET": TAB},
    "genshin": {"BOOK>DAILY": TAB, "BOOK>DOMAINS": TAB, "DOMAINS>TARGET": TAB},
    "nte": {
        "DAILY_DONE>exit_guide": Rule(retries=1),
        "PHONE>event": TAB,
        "PASS>tasks": TAB,
        "TASKS_OPEN>to_daily": TAB,
        "INDEX>target_tab": TAB,
        "LOGIN_TASK>target_tab": TAB,
        "DAILY20>target_tab": TAB,
        "DAILY_DONE>target_tab": TAB,
    },
    "zzz": {
        "ENTRY": TAB,
        "READY": TAB,
        "CAFE_COUNTER": COUNTER,
        "BOX_COUNTER": COUNTER,
        "STORE_COUNTER": COUNTER,
    },
}


def same_control(before, current, point, threshold=0.93):
    """Compare a textured patch around a button, in the 960 × 540 reference."""
    import cv2

    if before.shape != current.shape or before.shape[:2] != (1080, 1920):
        return False
    x, y = point
    if not (0 <= x < 960 and 0 <= y < 540):
        return False
    roi = (slice(max(0, 2 * y - 30), 2 * y + 30), slice(max(0, 2 * x - 70), 2 * x + 70))
    a, b = [cv2.cvtColor(im[roi][:, :, :3], cv2.COLOR_BGR2GRAY) for im in (before, current)]
    return bool(
        a.std() >= 8
        and b.std() >= 8
        and cv2.matchTemplate(b, a, cv2.TM_CCOEFF_NORMED)[0, 0] >= threshold
    )


class ActionRetry:
    """One in-flight action. An unchanged page is NOT necessarily a failed action.

    First check the task's postcondition, including fields on the same page.
    Call sample only on post-receipt frames from the verified window. A retry
    is a single-use proposal. The game must re-bind and submit its own command.
    """

    def __init__(self, game, action, completed_ns, *, session=None):
        self.game = game
        self.action = action
        self.rule = RULES[game].get(action, REVIEW_ONLY)
        self.session = session
        self.first_ns = self.after = completed_ns
        self.last_ns = completed_ns
        self.failures = self.retries = 0
        self.previous = self.last_id = None
        self.next_ns = completed_ns + self.rule.grace_ms * 1_000_000
        self.status = "wait"

    def sample(self, frame, *, same=False, reached=False, waiting=False, pending=False):
        """Count only disjoint pairs, never same-frame upgrades or animation."""
        if self.status in ("done", "exhausted", "retry"):
            return "wait"
        now = frame.captured_ns
        if self.session is not None and frame.session_id != self.session:
            raise ValueError("retry session changed")
        if now <= self.last_ns or self.last_id is not None and frame.frame_id <= self.last_id:
            return "stale"
        prior = self.previous
        self.last_ns, self.last_id = now, frame.frame_id
        self.previous = None
        if reached:
            self.status = "done"
            return "done"
        if waiting or not same or now < self.next_ns:
            return "wait"
        if prior is None or prior[0] + 1 != frame.frame_id or now - prior[1] > 1_300_000_000:
            self.previous = (frame.frame_id, now)
            return "wait"
        return self.confirmed_pair(now, pending=pending)

    def confirmed_pair(self, now, *, pending=False):
        """Alternate entry for game controllers which already validated a pair."""
        if now < self.next_ns or self.status in ("done", "exhausted", "retry"):
            return "wait"
        self.last_ns = now
        self.failures += 1
        self.next_ns = now + self.rule.interval_ms * 1_000_000
        if self.failures >= self.rule.failures:
            self.status = "exhausted"
        elif not pending and self.retries < self.rule.retries:
            self.status = "retry"
        else:
            self.status = "recheck"
        return self.status

    def sent(self, completed_ns):
        if self.status != "retry" or completed_ns < self.last_ns:
            raise ValueError("retry without fresh evidence")
        self.retries += 1
        self.after = self.last_ns = completed_ns
        self.next_ns = completed_ns + self.rule.grace_ms * 1_000_000
        self.previous = None
        self.status = "wait"

    def evidence(self):
        return {
            "edge": self.action,
            "decision": self.status,
            "observations": self.failures,
            "resends": self.retries,
            "limit": self.rule.failures,
            "max_resends": self.rule.retries,
            "elapsed_ms": (self.last_ns - self.first_ns) // 1_000_000,
        }
