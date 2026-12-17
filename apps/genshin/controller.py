"""Commission progress is independent of the resin balance and final bonus."""

from . import strategy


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
