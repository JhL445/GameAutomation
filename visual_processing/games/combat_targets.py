"""Combat cues on native 1080 reference pixels. A cue never asserts FIGHT or a hit."""

from dataclasses import dataclass

import cv2
import numpy as np

from .genshin_targets import Gauge, gauge


@dataclass(frozen=True)
class Sight:
    bar: tuple | None = None
    marker: tuple | None = None
    pointer: tuple | None = None
    split: bool = False
    enemies: tuple[Gauge, ...] = ()
    labels: tuple = ()


def gallery_pointer(image):
    """Pink skull beyond the camera, not the red damage numbers over the stage."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    # The skull and its ring form two concentric, disconnected components.
    for x0, y0, x1, y1 in ((275, 728, 1650, 986), (225, 280, 470, 728), (1450, 280, 1675, 728)):
        b, g, r = cv2.split(image[y0:y1, x0:x1, :3].astype(np.int16))
        pink = (r > 180) & (r - g > 23) & (r - b > 19) & (b > 70) & (g > 70)
        stats = cv2.connectedComponentsWithStats(pink.astype("uint8"))[2][1:]
        rings = [
            (x + w / 2, y + h / 2, w)
            for x, y, w, h, n in stats.tolist()
            if 24 <= w <= 31 and abs(w - h) <= 2 and 80 <= n <= 215
        ]
        for x, y, w, h, n in stats.tolist():
            if 16 <= w <= 22 and abs(w - h) <= 2 and 175 <= n <= 320:
                cx, cy = x + w / 2, y + h / 2
                if any(
                    abs(cx - u) + abs(cy - v) <= 3 and 6 <= size - w <= 11 for u, v, size in rings
                ):
                    return x0 + int(cx), y0 + int(cy)


def _bars(image, gallery, *, details=False):
    # The HP line is thin and solid. Exclude portraits, minimap, bottom player
    # gauge, bright orange damage numbers and broad red arena decorations.
    top = 88 if gallery else 0
    left = 229 if gallery else 0
    patch = image[top:683, left:1660]
    blue, green, red = cv2.split(patch)[:3]
    ink = cv2.inRange(red, 173, 255)
    ink[
        (cv2.subtract(red, green) < (108 if gallery else 81))
        | (cv2.subtract(red, blue) < (99 if gallery else 76))
        | (cv2.absdiff(green, blue) > 42)
    ] = 0
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (19 if gallery else 17, 2))
    flat = cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel)
    for c in cv2.findContours(flat, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        clipped = not gallery and x <= 2
        if not gallery and x < 150 and not (clipped and w < 56):
            continue  # ignore minimap / quest icons
        if not gallery and (17 if clipped else 18) <= w < 56 and 8 <= h <= 18 and w >= 1.2 * h:
            # A near-empty bar can sit above a nearby enemy while a second
            # opponent is off screen. Confirm the long dark-red empty track.
            # After turning, a bar may enter from the very left, behind
            # the minimap icons. Verify its empty track past that overlay.
            start = max(x + w + 5, 64) if clipped else x + w + 5
            # The two-row morphology kernel can shift the upper edge by one.
            first_row = max(0, y - 1)
            roi = np.s_[first_row : y + h, start : start + 94]
            tail = red[roi]
            if tail.shape[1] != 94:
                continue
            track = (
                (tail < 115)
                & (tail > 47)
                & (cv2.subtract(tail, green[roi]) > 18)
                & (cv2.subtract(tail, blue[roi]) > 9)
            )
            # A hit flash may obscure one edge. Require five adjacent rows
            # of the long track, never accept a lone red HUD fragment.
            if (
                np.mean(track[y - first_row + 3 : -3]) >= 0.76
                or np.convolve(track.mean(axis=1), np.ones(5), "valid").max() >= 4.1
            ):
                yield (
                    gauge(blue, green, red, x, y, w, h) if details else (x + w // 2, y + h // 2, w)
                )
            continue
        # Large close enemies in Steel can fill nearly a quarter of the
        # viewport. Retain only thin horizontal bars near the top here.
        wide = not gallery and y < 240 and 16 <= h <= 21 and 410 < w <= min(520, 28 * h)
        if not (
            3 <= h <= (9 if gallery else 21)
            and (wide or w <= (156 if gallery else 410))
            and w >= 5 * h
            and cv2.countNonZero(flat[y : y + h, x : x + w]) >= 0.79 * w * h
        ):
            continue
        if gallery:
            # Require a mostly dark outline or empty gauge when only a sliver
            # of HP remains. This rejects bright level text and floor lines.
            if w < 59:
                tail = red[y : y + h, x + w : x + 89]
                if tail.shape[1] < 25 or np.mean(tail < 83) < 0.58:
                    continue
            if 245 < y + top < 360 and x + left < 400:
                continue
        elif w < 56 or h < 5:
            continue
        yield (
            gauge(blue, green, red, x, y, w, h)
            if details
            else (int(left + x + w // 2), int(top + y + h // 2), w)
        )


def _red_arrows(image):
    """Genshin's small pink-red indicators below/alongside the avatar.

    Opposite directions are competing enemies. Do not chase either if another
    opponent is visible. Limit this detector to observed flanks of the HUD.
    """
    blue, green, red = cv2.split(image[315:879, 380:1540])[:3]
    mask = cv2.inRange(red, 183, 255)
    mask[
        (cv2.subtract(red, green) < 69)
        | (cv2.subtract(red, blue) < 45)
        | (cv2.subtract(blue, green) < 7)
        | (green > 158)
    ] = 0
    # The pink V and its outer rim are often separated by a two-pixel
    # dark seam. Join them before checking size and HUD-ring position.
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if not (21 <= w <= 36 and 18 <= h <= 34 and 0.32 < cv2.contourArea(c) / (w * h) < 0.84):
            continue
        x, y = x + 380 + w // 2, y + 315 + h // 2
        if 305 <= abs(x - 960) <= 510 and 421**2 <= (x - 960) ** 2 + (y - 540) ** 2 <= 527**2:
            yield x, y


def observe(game, image):
    if getattr(image, "shape", None) not in ((1080, 1920, 3), (1080, 1920, 4)):
        raise ValueError("combat_reference_view_required")
    if game == "wuthering":
        from .wuthering_targets import enemy_bar, lock_marker, pointers

        marker = lock_marker(image)
        bar = enemy_bar(image)
        if marker or bar:
            return Sight(bar, marker)
        found = pointers(image)
        # Match the existing WuWa approach sectors.
        sides = {sector(game, p) for p in found}
        return Sight(pointer=found[0] if len(sides) == 1 else None, split=len(sides) > 1)
    if game not in ("genshin", "nte"):
        raise ValueError("unknown_target_game")
    if game == "nte":
        bar = min(_bars(image, True), key=lambda b: abs(b[0] - 960), default=None)
        return Sight(bar=bar, pointer=None if bar else gallery_pointer(image))
    enemies = tuple(sorted(_bars(image, False, details=True), key=lambda b: abs(b.x - 960))[:8])
    from .genshin_marks import labels

    if enemies:
        # One side gauge at the limit of the VP crop may be truncated.
        tags = labels(image) if all(abs(g.x - 960) > 430 for g in enemies) else ()
        return Sight(bar=enemies[0].bar, enemies=enemies, labels=tags)
    tags = labels(image)
    if tags:
        return Sight(labels=tags)
    arrows = list(_red_arrows(image))
    sides = {sector(game, p) for p in arrows}
    return Sight(pointer=arrows[0] if len(sides) == 1 else None, split=len(sides) > 1)


def sector(game, p):
    x, y = p[:2]
    if game == "wuthering" and abs(x - 960) < 235:
        return "front" if y < 495 else "back"
    return "left" if x < 960 else "right"
