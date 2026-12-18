"""Commission progress is independent of the resin balance and final bonus."""

from . import strategy


class GuideRecovery:
    """After F1 a stable world HUD is a failed open, never a second F1."""

    def __init__(self):
        from apps.state_watch import Streak

        self.streak = Streak()
        self.checks = 0
        self.since = self.last_check = None

    def check(self, frame, book, world):
        if book and not world:
            self.streak.clear()
            self.checks = 0
            self.since = self.last_check = None
            return "book"
        if not world or book:
            self.streak.clear()
            return "wait"
        self.streak.push(frame, "WORLD")
        if self.since is None:
            self.since = frame.captured_ns
        # A pruned trace can have gaps. Count only adjacent pairs, separated by
        # a cooldown. Never credit the missing interval as continuous evidence.
        if (
            self.streak.count >= 2
            and frame.captured_ns - self.since >= 3_000_000_000
            and (self.last_check is None or frame.captured_ns - self.last_check >= 2_000_000_000)
        ):
            self.checks += 1
            self.last_check = frame.captured_ns
            self.streak.clear()
            return "review" if self.checks >= 3 else "reread"
        return "wait"


def decide(facts, *, assume_points=False):
    # This assumption belongs to planning. Do not store it as observed OCR.
    if assume_points and facts.get("long_term_points") is None:
        facts = dict(facts, long_term_points=4)
    return strategy.next_step(facts)


def farm_fallback(facts, *, assume_points=False):
    value, count = facts.get("resin_progress"), facts.get("commission_rewards")
    points = facts.get("long_term_points")
    return (
        type(count) is int
        and 0 <= count < 4
        and type(value) is int
        and 0 <= value <= 80
        and (
            (points is None and assume_points)
            or (type(points) in (int, float) and (120 - value) / 30 <= points < 1e6)
        )
    )
