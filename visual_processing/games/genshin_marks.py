"""Local level-prefix detector for enemies with hidden HP. No level-number lookup."""

from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np

from dataset_paths import DATASET

MODEL = DATASET / "genshin" / "models" / "level_marks_v1.npz"


class Tag(NamedTuple):
    x: int
    y: int
    size: int
    score: float


def contrast(im):
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    return cv2.subtract(gray, cv2.GaussianBlur(gray, (7, 7), 1.6))


@lru_cache(maxsize=1)
def templates():
    if not MODEL.is_file():
        return ()
    with np.load(MODEL, allow_pickle=False) as z:
        refs = [z[k] for k in ("small", "large")]
    if any(a.dtype != np.uint8 or a.shape != size for a, size in zip(refs, ((16, 22), (17, 27)))):
        return ()
    return tuple(
        (t, cv2.resize(t, (t.shape[1] // 2, t.shape[0] // 2), interpolation=cv2.INTER_AREA))
        for t in refs
    )


def labels(image):
    """Search at half scale and refine Lv. and trailing ink at reference scale."""
    if not templates():
        return ()
    ink = contrast(image[:620, :1760])
    small = cv2.resize(ink, (880, 310), interpolation=cv2.INTER_AREA)
    found = []
    for template, coarse in templates():
        h, w = template.shape
        mask = cv2.matchTemplate(small, coarse, cv2.TM_CCOEFF_NORMED)
        peaks = np.argwhere((mask > 0.51) & (mask == cv2.dilate(mask, None)))
        for y, x in peaks[:40]:
            y, x = 2 * int(y), 2 * int(x)
            if y < 48 or x < 142 or x + 2 * w > ink.shape[1] or (y < 295 and x < 285):
                continue
            core = ink[y - 3 : y + h + 3, x - 3 : x + w + 3]
            if core.shape[0] < h or core.shape[1] < w:
                continue
            _, v, _, (dx, dy) = cv2.minMaxLoc(
                cv2.matchTemplate(core, template, cv2.TM_CCOEFF_NORMED)
            )
            if v < 0.625:
                continue
            x, y = x + dx - 3, y + dy - 3
            if 0.095 < np.mean(ink[y : y + h, x + w : x + 2 * w] > 28) < 0.58:
                found.append(Tag(x + w, y + h // 2, w, round(v, 3)))
    best = []
    for g in sorted(found, key=lambda x: -x.score):
        if not any(abs(g.x - t.x) < 42 and abs(g.y - t.y) < 25 for t in best):
            best.append(g)
    return tuple(best[:6])


def slot_contrast(im):
    """On bright snow the translucent active key looks almost white, but
    its number stays much lighter than all three opaque keys' digits.
    """
    a = np.stack([im[y - 9 : y + 9, 1860:1884, :3].min(2) for y in (276, 366, 458, 549)]).reshape(
        4, -1
    )
    low, high = np.percentile(a, (5, 85), axis=1)
    opaque = (low < 80) & (high > 233)
    active = (low > 87) & (high - low > 28) & (high - low < 148)
    if opaque.sum() == 3 and active.sum() == 1:
        return int(np.argmax(active)) + 1
