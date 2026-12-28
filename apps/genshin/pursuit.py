"""Local Genshin pursuit and damage evidence. No inputs or fixture state."""

from dataclasses import dataclass
from .aim import _match


def distant(g):
    # Small and large enemies have different horizontal scales. Full or
    # partially damaged, both must also be thin and low enough on screen.
    if g.clipped or not 208 <= g.y < 400:
        return False
    if 56 <= g.span <= 150:
        return g.thickness <= 7 and (g.y >= 230 or g.thickness <= 6)
    return 155 <= g.span <= 244 and g.thickness <= 9 and g.span >= 20 * g.thickness


def lane(a, b, focus):
    """Two clean observations, no close enemy anywhere and a reachable lane."""
    if not (a and b and len(a) == len(b) == focus.matched <= 4):
        return False
    if not all(distant(g) for g in (*a, *b)):
        return False
    # Aim down the lane occupied by the group. Do not chase a flank.
    if abs(focus.enemy.x - 960) > 305:
        return False
    for group in (a, b):
        if min(abs(g.x - 960) for g in group) > 305:
            return False
        if max(g.x for g in group) - min(g.x for g in group) > 630:
            return False
    return True


def _peer(source, group):
    peers = [
        g
        for g in group
        if not g.clipped
        and abs(g.x - source.x) <= 155
        and _match(source, g) is not None
        and abs(source.thickness - g.thickness) <= 2
        and 0.78 <= g.span / source.span <= 1.24
    ]
    return peers[0] if len(peers) == 1 else None


@dataclass(frozen=True)
class Strike:
    frame: int
    at: int
    operation: str
    enemies: tuple


def assess(strike, sights, now):
    """Seek a sustained HP loss in a compatible gauge, never credit a kill
    for disappearance, and never infer which character caused that damage.
    """
    if not strike or len(sights) != 2:
        return None
    out = dict(source=strike.frame, action=strike.operation, result="unknown")
    if not 0 < now - strike.at <= 2_200_000_000:
        return out
    for old in strike.enemies:
        if old.clipped or old.span < 56:
            continue
        pair = [_peer(old, s.enemies) for s in sights]
        if any(g is None or _peer(g, strike.enemies) != old for g in pair):
            continue
        # A shorter red fill alone might be perspective. Also require the
        # measured empty track to have grown in both post-action frames.
        fraction = old.filled / old.span
        loss = min(fraction - g.filled / g.span for g in pair)
        if loss >= 0.065 and all(g.span - g.filled >= old.span - old.filled + 5 for g in pair):
            return dict(out, result="hp_drop", x=old.x, fraction=round(loss, 3))
        if all(abs(fraction - g.filled / g.span) <= 0.025 for g in pair):
            out.update(result="no_drop_seen", x=old.x)
    return out


class Pursuit:
    def __init__(self):
        self.strike = self.feedback = None
        self.last_hit = None
        self.steps = self.unchanged = 0
        self.anchor = None

    def read(self, sights, now):
        self.feedback = assess(self.strike, sights, now)
        self.strike = None
        if self.feedback and self.feedback["result"] == "hp_drop":
            self.last_hit = now
            self.unchanged = 0
        elif self.feedback and self.feedback["result"] == "no_drop_seen":
            self.unchanged += 1
        else:
            self.unchanged = 0

    def recently_hit(self, now):
        return self.last_hit is not None and 0 <= now - self.last_hit < 1_800_000_000

    def approach(self, a, b, focus, planned, now, *, opening):
        if (
            planned not in ("field_skill", "gi_pair", "gi_triple", "gi_series", "field_attack")
            or self.recently_hit(now)
            or self.steps >= 2
            or not lane(a, b, focus)
        ):
            return False
        if self.anchor:
            # A second step needs evidence the first one closed the gap.
            peer = _peer(self.anchor, b)
            return bool(
                peer
                and peer.thickness >= self.anchor.thickness
                and peer.span >= self.anchor.span * 1.06
                and abs(peer.x - 960) <= 240
            )
        return opening or (self.unchanged >= 2 and focus.retained)

    def sent(self, plan, sights, frame, operation, at):
        if plan.reason == "close_gap":
            self.steps += 1
            self.anchor = plan.focus.enemy if plan.focus else None
            self.unchanged = 0
        else:
            self.anchor = None
            if plan.phase in ("COMBO", "PROBE", "FOLLOW") and sights and operation:
                self.strike = Strike(frame, at, operation, sights[-1].enemies)
            if plan.phase == "COMBO" and (
                plan.level_xy or (plan.focus and plan.focus.band in ("mid", "near"))
            ):
                self.steps = 0
