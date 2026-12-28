"""Genshin camera recovery. A label indicates direction, never a hit."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Bearing:
    x: int
    y: int
    size: int
    far: bool


def bearing(a, b):
    pairs = []
    for cur in b.labels:
        matched = [p for p in a.labels if abs(cur.x - p.x) <= 90 and abs(cur.y - p.y) <= 70]
        if not matched:
            continue
        prev = min(matched, key=lambda p: abs(p.x - cur.x) + abs(p.y - cur.y))
        # Small, low labels indicate a far group at the usual camera pitch.
        # Avoid walking if a second, closer opponent is also on screen.
        distant = all(t.size <= 22 and 253 <= t.y < 420 for t in (*a.labels, *b.labels))
        pairs.append(Bearing(cur.x, cur.y, max(prev.size, cur.size), distant))
    if pairs:
        return min(pairs, key=lambda t: (abs(t.x - 960) - 15 * t.size, t.y))


class Camera:
    def __init__(self):
        self.last_x = None
        self.last_seen = self.turned = 0
        self.lost = self.probes = self.scans = 0
        self.arrow = None
        self.repeats = 0

    def follow(self, xy):
        # A moving chevron may take more than three short gestures to
        # reach the viewport. Do not renew a stationary cue indefinitely.
        return (
            self.arrow is not None
            and (xy[0] - 960) * (self.arrow[0] - 960) > 0
            and (self.repeats < 3 or abs(self.arrow[1] - xy[1]) > 18)
        )

    def sweep(self, now):
        # No more than two cover attacks without an actual search. If the
        # camera has no anchor, look around in a consistent direction.
        if self.probes < 2:
            return None
        left = (
            self.last_x is not None and self.last_x < 960 and now - self.last_seen < 5_000_000_000
        )
        if self.scans >= 5:
            left = not left
        return "field_left" if left else "field_right"

    def sent(self, plan, now):
        if plan.phase in ("SEEK", "APPROACH"):
            self.turned = now
            self.probes = 0
            if plan.reason == "scan":
                self.scans = (self.scans + 1) % 10
        elif plan.phase == "PROBE" or plan.reason == "slot_cover":
            self.probes += 1
        elif plan.phase == "COMBO":
            self.probes = self.scans = 0
        if plan.reason == "offscreen":
            if not self.arrow or abs(plan.pointer[1] - self.arrow[1]) > 18:
                self.repeats = 0
            self.repeats += 1
            self.arrow = plan.pointer
            self.last_x, self.last_seen = plan.pointer[0], now
        elif plan.phase == "COMBO":
            self.arrow = None
            self.repeats = 0

    def decide(self, a, b, now, planned, *, mobile, can_walk):
        label = bearing(a, b)
        if label:
            self.last_x, self.last_seen, self.lost = label.x, now, 0
        elif a.enemies or b.enemies:
            if a.enemies and b.enemies:
                # A flash can resemble unrelated bars in both frames.
                # Never overwrite a verified flank with an unmatched pair.
                from .aim import choose

                focus = choose(a.enemies, b.enemies)
                if focus and not focus.enemy.clipped:
                    self.last_x, self.last_seen, self.lost = focus.enemy.x, now, 0
            return None, None
        else:
            self.lost += 1
        if not mobile or planned not in (
            "field_attack",
            "field_skill",
            "gi_pair",
            "gi_triple",
            "gi_series",
            "field_burst",
            "gi_charge",
        ):
            return label, None
        if label:
            dx = label.x - 960
            if abs(dx) >= (310 if label.far else 420) and now - self.turned > 280_000_000:
                return label, "field_fine_left" if dx < 0 else "field_fine_right"
            if (
                label.far
                and can_walk
                and not (a.bar or b.bar)
                and abs(dx) < 310
                and not (a.pointer or b.pointer or a.split or b.split)
            ):
                return label, "field_walk"
        # A very short occlusion in a burst is normal. Scan toward the
        # last observed flank on persistent loss, one correction per sighting.
        elif (
            self.lost >= 3
            and self.last_x is not None
            and self.turned < self.last_seen
            and 0 < now - self.last_seen < 6_000_000_000
            and abs(self.last_x - 960) >= 245
            and not (a.pointer or b.pointer or a.split or b.split)
        ):
            return None, "field_fine_left" if self.last_x < 960 else "field_fine_right"
        return label, None
