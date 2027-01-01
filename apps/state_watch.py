"""Game-independent observation clocks. No action or game API belongs here."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    unknown_s: float = 8
    misses: int = 3
    conflict_frames: int = 3
    gap_s: float = 1.3


class Streak:
    """A discontinuity breaks proof. Wall time in a queue never proves a scene."""

    def __init__(self, gap_s=1.3):
        self.gap_ns = int(gap_s * 1e9)
        self.clear()

    def clear(self):
        self.last = None
        self.count = 0
        self.seconds = 0.0

    def push(self, frame, key):
        stamp = frame.captured_ns
        group = (key, frame.session_id, frame.window.pid, frame.window.hwnd)
        if self.last is not None:
            prev, index, ts = self.last
            if group != prev or frame.frame_id != index + 1 or not 0 < stamp - ts <= self.gap_ns:
                self.clear()
        if not self.count:
            self.first = stamp
        self.last = group, frame.frame_id, stamp
        self.count += 1
        self.seconds = (stamp - self.first) / 1e9
        return self.seconds


class StateWatch:
    """Separate lack of evidence, contradictory evidence and real loading."""

    def __init__(self, limits=Limits()):
        self.limits = limits
        self.bad = Streak(limits.gap_s)
        self.attempts = 0

    def reset(self):
        self.attempts = 0
        self.bad.clear()

    def check(self, frame, scene, *, conflict=False, waiting=False):
        if waiting or (scene != "UNKNOWN" and not conflict):
            self.reset()
            return None
        self.bad.push(frame, scene)
        if conflict:
            self.attempts = self.bad.count
            if self.attempts >= self.limits.conflict_frames:
                return "conflict"
        else:
            # Count only completed observation periods, not each raw frame.
            period = self.limits.unknown_s / self.limits.misses
            self.attempts = min(self.limits.misses, int(self.bad.seconds / period))
            if self.bad.seconds >= self.limits.unknown_s:
                return "unknown"
        return None


class ProgressClock:
    """Repeated attempts within a node do not start a new no-progress window."""

    def __init__(self):
        self.key = None
        self.deadline = None

    def bound(self, key, now, seconds):
        if self.deadline is None or key != self.key:
            self.key, self.deadline = key, now + seconds
        return self.deadline


class ActionProgress:
    """Bounded watch of *sent* steps. Sampling rate cannot create a failed action.

    Call stalled only with a new, admitted observation. A game chooses the
    semantic key (including amounts/slots); repeated combat and loading are
    intentionally outside this watch. A signal requests review, never input.
    """

    def __init__(self):
        self.steps = []

    def clear(self):
        self.steps.clear()

    def sent(self, action, key):
        from copy import deepcopy

        self.steps.append((action, deepcopy(key)))
        del self.steps[:-6]

    def stalled(self, key):
        # A repeated menu or a closed two/three-step loop. Do not fire if the
        # latest action just broke the cycle or advanced a counter.
        for period, count in ((1, 3), (2, 4), (3, 6)):
            tail = self.steps[-count:]
            if len(tail) == count and key == tail[0][1] and tail[:-period] == tail[period:]:
                return True
        return False

    @property
    def actions(self):
        return [act for act, _ in self.steps]

    def reversing(self, proposed):
        """Three completed turns followed by a proposed fourth reversal."""
        turns = {"field_left": -1, "field_fine_left": -1, "field_right": 1, "field_fine_right": 1}
        signs = [turns.get(op) for op in self.actions[-3:] + [proposed]]
        return signs in ([-1, 1] * 2, [1, -1] * 2)
