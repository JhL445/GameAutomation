"""Optional local navigation references. Mask only detected badge pixels' bounding
boxes in the comparison. Reference and current images remain available to L3.
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

import cv2
import numpy as np

from dataset_paths import DATASET
from visual_processing.badges import scan

MODEL = DATASET / "models" / "navigation-badges-v1.npz"

# Static glyphs and labels only. Every anchor must still match. No balances,
# claimed states, event artwork, avatars, names, or inventory in this bank.
PANELS = {
    ("starrail", "PHONE"): (
        (1680, 305, 1804, 423),
        (1553, 306, 1672, 423),
        (1420, 436, 1543, 542),
        (1278, 564, 1404, 683),
    ),
    ("zzz", "DAILY"): (
        (705, 137, 886, 214),
        (895, 137, 1074, 214),
        (1080, 137, 1255, 214),
        (390, 247, 655, 310),
    ),
    ("zzz", "TRAINING"): (
        (704, 136, 886, 215),
        (894, 136, 1074, 215),
        (1083, 136, 1258, 215),
        (218, 565, 402, 644),
    ),
    ("nte", "PHONE"): (
        (1500, 410, 1604, 556),
        (1612, 411, 1723, 555),
        (1731, 408, 1837, 553),
        (1494, 710, 1604, 854),
    ),
    ("wuthering", "WU_TERMINAL"): (
        (924, 141, 1031, 237),
        (1164, 139, 1275, 237),
        (1400, 138, 1515, 237),
        (1636, 154, 1733, 235),
    ),
    ("genshin", "PAIMON"): (
        (138, 487, 278, 611),
        (295, 486, 430, 612),
        (609, 510, 730, 625),
        (6, 564, 93, 657),
    ),
    ("genshin", "DAILY"): (
        (227, 596, 355, 683),
        (228, 402, 352, 483),
        (231, 501, 351, 583),
        (401, 198, 694, 248),
    ),
    ("silverpalace", "MENU"): (
        (500, 405, 610, 501),
        (613, 403, 720, 502),
        (1398, 407, 1518, 505),
        (278, 402, 494, 500),
    ),
}


def _crop(im, box):
    x, y, right, bottom = box
    return im[y:bottom, x:right, :3]


def _mask(rect, marks):
    x, y, r, b = rect
    out = np.ones((b - y, r - x), np.uint8)
    for badge in marks:
        l, t, u, v = badge.box
        x0, y0 = max(l - x - 4, 0), max(t - y - 4, 0)
        x1, y1 = min(u - x + 4, r - x), min(v - y + 4, b - y)
        if x0 < x1 and y0 < y1:
            out[y0:y1, x0:x1] = 0
    return out


def _prefix(key):
    return "_".join(key)


def fit(samples, destination):
    """Only store approved local icon crops. A partial bank cannot replace a full one."""
    if set(samples) != PANELS.keys():
        raise ValueError("missing reference page")
    data = {}
    for key, boxes in PANELS.items():
        image = samples[key]
        if image.shape[:2] != (1080, 1920) or image.dtype != np.uint8:
            raise ValueError("reference plane required")
        marks = scan(*key, image)
        for i, box in enumerate(boxes):
            tile = _crop(image, box)
            label = f"{_prefix(key)}_{i}"
            mask = _mask(box, marks)
            if mask.mean() < 0.72 or tile[mask != 0].std() < 9:
                raise ValueError(f"unusable reference: {label}")
            data[label] = np.dstack((tile, mask))
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix=".npz", delete=False) as f:
        name = Path(f.name)
    try:
        np.savez_compressed(name, **data)
        name.replace(destination)
    finally:
        name.unlink(missing_ok=True)
    _read.cache_clear()


def bank(path):
    if not Path(path).is_file():
        return {}
    return _read(path)


@lru_cache(maxsize=2)
def _read(path):
    try:
        with Path(path).open("rb") as src, np.load(src, allow_pickle=False) as data:
            return {
                key: tuple(data[f"{_prefix(key)}_{i}"] for i in range(len(boxes)))
                for key, boxes in PANELS.items()
            }
    except (BadZipFile, TypeError, KeyError, ValueError, OSError, EOFError):
        return {}


@dataclass(frozen=True)
class Match:
    marks: tuple
    original: float
    filtered: float
    coverage: float
    changed: bool
    visible: bool

    @property
    def valid(self):
        return self.visible and self.filtered >= MINIMUM

    @property
    def baseline(self):
        return self.visible and self.original >= MINIMUM

    @property
    def restored(self):
        return self.valid and self.changed and self.original < MINIMUM <= self.filtered


MINIMUM = 0.92


def _appearance(game, tile):
    if game not in ("nte", "silverpalace"):
        return tile
    # NTE's phone is translucent. Silver's gold foil shimmers under white ink.
    lum = tile.min(axis=2)
    floor = 130 if game == "nte" else 95
    ink = np.maximum(lum, floor) - floor
    if game == "silverpalace":
        ink = cv2.GaussianBlur(ink, (7, 7), 1.35)
    return ink[:, :, None]


def compare(game, page, image, *, path=MODEL):
    """Additive evidence for static navigation only. Reject fade, shape mismatch and low variance."""
    key = (game, page)
    if (
        key not in PANELS
        or not isinstance(image, np.ndarray)
        or image.ndim != 3
        or image.shape[2] < 3
        or image.dtype != np.uint8
    ):
        return None
    if image.shape[:2] == (2160, 3840):
        image = cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)
    if image.shape[:2] != (1080, 1920):
        return None
    refs = bank(path).get(key)
    if not refs:
        return None
    marks = scan(game, page, image)
    original = filtered = coverage = 1.0
    changed = False
    valid = True
    for rect, ref in zip(PANELS[key], refs, strict=True):
        tile = _crop(image, rect)
        if ref.dtype != np.uint8 or ref.shape != (*tile.shape[:2], 4) or ref[:, :, 3].max() > 1:
            return None
        source = _appearance(game, ref[:, :, :3])
        tile = _appearance(game, tile)
        own = _mask(rect, marks)
        mask = (ref[:, :, 3] & own).astype(bool)
        changed |= bool(np.any(own != ref[:, :, 3]))
        coverage = min(coverage, float(mask.mean()))
        if coverage < 0.72:
            return None
        raw = float(cv2.matchTemplate(tile, source, cv2.TM_CCOEFF_NORMED)[0, 0])
        original = min(original, raw)
        # Evaluate exactly the same pixels in each image. A mask cannot turn a
        # dim reward overlay into a fully visible menu by contrast normalization.
        a = tile[mask].reshape(1, -1, tile.shape[2])
        b = source[mask].reshape(1, -1, tile.shape[2])
        if (
            a.std() < 9
            or b.std() < 9
            or float(cv2.absdiff(a, b).mean()) > 24
            or not 0.78 <= float(a.std() / b.std()) <= 1.27
        ):
            valid = False
        score = float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0])
        filtered = min(filtered, score)
    return Match(marks, original, filtered, coverage, changed, valid)


def support(game, page, image, *, path=MODEL):
    """Secondary evidence *only* when a decoration is present or disappeared.

    The caller owns routing, independent labels, focus, temporal stability
    and receipt checks. An absent bank or an unrecognised panel abstains.
    """
    match = compare(game, page, image, path=path)
    if match and match.valid and (match.changed or match.marks):
        return match
    return None
