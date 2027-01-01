"""Off-camera opponent indicators in the 1920x1080 WuWa arena view."""

from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np


class Pointer(NamedTuple):
    x: int
    y: int
    contrast: int


@lru_cache(maxsize=1)
def _ring():
    a = np.arange(24) * (np.pi / 12)
    r = np.arange(14, 22)[:, None]
    return np.rint(r * np.cos(a)).astype(int), np.rint(r * np.sin(a)).astype(int)


def lock_marker(image):
    """Positive evidence only: a white diamond inside a small gold ring."""
    if getattr(image, "shape", ()) not in ((1080, 1920, 3), (1080, 1920, 4)):
        return None
    roi = image[155:883, 185:1735, :3]
    b, g, r = cv2.split(image[155:883, 185:1735])[:3]
    gold = cv2.inRange(cv2.subtract(g, b), 39, 255)
    gold[(g < 118) | (r < 140) | (cv2.subtract(g, r) > 15)] = 0
    dx, dy = _ring()
    for c in cv2.findContours(gold, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if not (30 <= w <= 44 and 30 <= h <= 44):
            continue
        x, y = x + w // 2, y + h // 2
        if not (22 <= x < gold.shape[1] - 22 and 22 <= y < gold.shape[0] - 22):
            continue
        if (roi[y - 3 : y + 4, x - 3 : x + 4].min(2) > 195).sum() < 19:
            continue
        # Reject yellow damage flashes: the lock diamond is small and the
        # space between it and the ring must be relatively clear.
        inner = roi[y - 10 : y + 11, x - 10 : x + 11]
        if (inner.min(2) > 190).sum() > 122 or cv2.countNonZero(
            gold[y - 10 : y + 11, x - 10 : x + 11]
        ) > 95:
            continue
        if cv2.countNonZero(gold[y - 21 : y + 22, x - 21 : x + 22]) > 540:
            continue
        if gold[y + dy, x + dx].any(0).sum() >= 17:
            return x + 185, y + 155
    return None


@lru_cache(maxsize=1)
def _samples():
    # In the 4.0 tacet recordings the arrow centres lie on this HUD ellipse.
    # Rotate the chevron probes, never the game image. Every colour variant
    # has a bright red channel, including white, amber and the red warning.
    t = np.arange(2048) * (2 * np.pi / 2048)
    x = 960 + 570 * np.cos(t)
    y = 495 + 315 * np.sin(t)
    angle = np.arctan2(y - 495, x - 960)[:, None]
    core = [(1, 0), (5, 0), (8, 0), (-3, 4), (-3, -4), (-7, 7), (-7, -7), (-1, -3), (-1, 3)]
    rim = [
        (-5, 0),
        (-7, 2),
        (-7, -2),
        (15, 0),
        (6, -6),
        (6, 6),
        (0, -10),
        (0, 10),
        (-6, -14),
        (-6, 14),
    ]
    u, v = np.array(core + rim).T
    xs = np.rint(x[:, None] + u * np.cos(angle) - v * np.sin(angle)).astype(np.int32)
    ys = np.rint(y[:, None] + v * np.cos(angle) + u * np.sin(angle)).astype(np.int32)
    return xs, ys, len(core), np.rint(x).astype(int), np.rint(y).astype(int), angle


@lru_cache(maxsize=1)
def _chevron():
    # A notched triangular head, with a smaller bright triangle in its tail.
    shape = np.zeros((33, 33), np.uint8)
    cv2.fillPoly(shape, [np.array([(5, 2), (29, 16), (5, 30), (5, 22), (15, 16), (5, 10)])], 255)
    cv2.fillConvexPoly(shape, np.array([(5, 13), (10, 16), (5, 19)]), 255)
    return cv2.GaussianBlur(shape, (5, 5), 1)


def _shape_score(image, x, y, angle):
    c, s = np.cos(angle), np.sin(angle)
    transform = np.float32([[c, -s, x - 20 * (c - s)], [s, c, y - 20 * (c + s)]])
    tile = cv2.warpAffine(image, transform, (41, 41), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    return cv2.minMaxLoc(cv2.matchTemplate(tile[:, :, 2], _chevron(), cv2.TM_CCOEFF_NORMED))[1]


def pointers(image):
    if getattr(image, "shape", ()) not in ((1080, 1920, 3), (1080, 1920, 4)):
        return ()
    xs, ys, n, x, y, angle = _samples()
    red = image[ys, xs, 2].astype(np.int16)
    fg, bg = red[:, :n], red[:, n:]
    bright = fg.mean(1)
    score = bright - bg.mean(1)
    valid = (bright > 164) & (fg.min(1) >= 90) & (score > 31) & (bright - bg[:, :3].mean(1) >= 23)
    found = []
    seen = []
    for i in np.flatnonzero(valid)[np.argsort(-score[valid])]:
        if any(abs(x[i] - x[j]) + abs(y[i] - y[j]) < 18 for j in seen):
            continue
        seen.append(i)
        # The brightest sample can sit one or two pixels off the notch,
        # especially on the white variant. Check its neighbouring orientations
        # before suppressing this peak. Keep the original shape threshold.
        if any(
            valid[j] and _shape_score(image, x[j], y[j], angle[j, 0]) >= 0.77
            for j in (i, (i - 1) % len(x), (i + 1) % len(x), (i - 2) % len(x), (i + 2) % len(x))
        ):
            found.append(Pointer(int(x[i]), int(y[i]), int(score[i])))
        if len(seen) >= 16:
            break
    return tuple(found)


def enemy_bar(im):
    """Approximate target bearing from horizontal opponent HP bars in the arena.

    The bottom player HP, portraits, minimap and timer are outside the ROI.
    Width is a weak cue for choosing among targets, never a range estimate.
    """
    import cv2

    if getattr(im, "shape", ())[:2] != (1080, 1920):
        return None
    b, g, r = cv2.split(im[165:675:2, 85:1735:2, :3])
    mask = cv2.inRange(cv2.merge((b, g, r)), (0, 34, 154), (132, 151, 255))
    mask[(cv2.subtract(r, g) < 74) | (cv2.subtract(r, b) < 72) | (cv2.absdiff(g, b) > 47)] = 0
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (32, 2))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    bars = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if (
            2 <= h <= 7
            and 33 <= w <= 190
            and w >= 8 * h
            and cv2.countNonZero(mask[y : y + h, x : x + w]) >= 0.62 * w * h
        ):
            bars.append((85 + 2 * x + w, 165 + 2 * y + h, 2 * w))
    return min(bars, key=lambda b: abs(b[0] - 960) - 0.45 * b[2], default=None)
