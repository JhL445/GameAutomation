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
