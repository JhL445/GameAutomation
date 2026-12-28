"""Genshin soft aim: select a visible group, not a particular actor or damage target."""

from dataclasses import dataclass
from visual_processing.games.genshin_targets import Gauge


@dataclass(frozen=True)
class Focus:
    enemy: Gauge
    band: str
    matched: int
    visible: int
    retained: bool
    cluster: int


def _match(a, b):
    # Match one-to-one. A draining red bar can shrink dramatically between
    # exposures. Use the full gauge center and scale, never remaining HP.
    dx, dy = abs(a.x - b.x), abs(a.y - b.y)
    # A point-blank elite can cross the center in one camera tick. Only
    # permit large displacement when both long gauges still overlap.
    close_sweep = (
        min(a.thickness, b.thickness) >= 16
        and min(a.span, b.span) >= 350
        and dx <= min(a.span, b.span) * 0.8
    )
    if (dx > 180 and not close_sweep) or dy > 120 or abs(a.thickness - b.thickness) > 5:
        return None
    if not (a.clipped or b.clipped) and max(a.span, b.span) > 2 * min(a.span, b.span):
        return None
    return dx + dy + 8 * abs(a.thickness - b.thickness)


def distance_band(a, b):
    """Relative screen scale for these arenas. Not a range in world units."""
    if a.clipped or b.clipped:
        return "unknown"
    # Bar length varies with monster class. Require scale and vertical
    # placement to agree before ever recommending forward movement.
    if all(g.thickness <= 7 and 230 <= g.y < 400 and 56 <= g.span <= 145 for g in (a, b)):
        return "far"
    if all(g.thickness >= 11 or (g.thickness >= 9 and g.y < 150) for g in (a, b)):
        return "near"
    if abs(a.thickness - b.thickness) > 3:
        return "unknown"
    return "mid"


def choose(before, after, previous=None):
    """Rank stable groups. Prefer a reachable cluster over a remote centered bar."""
    edges = []
    for i, a in enumerate(before):
        for j, b in enumerate(after):
            cost = _match(a, b)
            if cost is not None:
                edges.append((cost, i, j))
    left, right, pairs = set(), set(), []
    for _, i, j in sorted(edges):
        if i not in left and j not in right:
            left.add(i)
            right.add(j)
            pairs.append((before[i], after[j]))

    def rank(pair):
        a, b = pair
        band = distance_band(a, b)
        # An enemy can walk in front of a much smaller distant bar near
        # the same pixel. Do not transfer the previous proximity history.
        keep = bool(
            previous
            and abs(previous.enemy.x - b.x) < 155
            and _match(previous.enemy, a) is not None
            and _match(previous.enemy, b) is not None
        )
        nearby = sum(abs(b.x - e.x) < 450 and abs(b.y - e.y) < 170 for _, e in pairs)
        score = {"near": 165, "mid": 0, "unknown": -170, "far": -500}[band]
        score += min(2, nearby - 1) * 90 + 115 * keep - abs(b.x - 960)
        return score, Focus(b, band, len(pairs), len(after), keep, nearby)

    ranked = [rank(pair) for pair in pairs]
    return max(ranked, key=lambda x: x[0])[1] if ranked else None


def correction(focus, previous, planned, *, walked):
    """No substitute for an ultimate, charged sequence or an uncertain group."""
    if planned not in ("field_attack", "field_skill", "gi_pair", "gi_triple", "gi_series"):
        return None
    if focus.band in ("near", "unknown") or focus.visible != focus.matched:
        return None
    delta = focus.enemy.x - 960
    if abs(delta) >= 570 and focus.visible == 1:
        return "field_fine_left" if delta < 0 else "field_fine_right"
    # field_walk lasts 800ms. A false approach easily runs past the target.
    # Require two consecutive decisions, no closer threat and a centered target.
    if (
        focus.band == "far"
        and focus.retained
        and previous
        and previous.band == "far"
        and not walked
        and abs(delta) <= 205
        and focus.visible == 1
    ):
        return "field_walk"
    return None
