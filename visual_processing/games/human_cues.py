"""Local UI anchors trained on reviewed L1 events, never on a full screen.

Each name has one or more required visual parts. All parts must match at the
same translation, so a nearby F belonging to another interaction cannot pass.
"""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from dataset_paths import DATASET

ROOT = DATASET / "models" / "l1-actions-v1"
# Canonical 1080p client pixels. Threshold, permitted vertical offsets, boxes.
SPECS = {
    "wuthering": {
        "tacet": (0.58, (0,), ((54, 271, 289, 298),)),
        "boss": (0.65, (0,), ((821, 14, 1111, 43), (54, 270, 150, 297))),
        "won": (0.66, (0,), ((846, 263, 1074, 324),)),
        "reward": (0.72, (0, -66), ((1217, 608, 1247, 639), (1334, 610, 1428, 637))),
        "offer": (0.85, (0,), ((443, 330, 602, 376), (810, 492, 1084, 542))),
        "again": (
            0.84,
            (0,),
            ((843, 287, 1076, 344), (1143, 898, 1290, 942), (640, 898, 773, 944)),
        ),
        "leave_dialog": (0.86, (0, 4), ((865, 493, 1047, 550), (569, 651, 727, 704))),
    },
    "nte": {
        "souvenir": (
            0.68,
            (0,),
            ((1162, 574, 1195, 605), (1199, 576, 1314, 603), (1112, 578, 1133, 599)),
        ),
        "cassette_offer": (0.87, (0,), ((882, 361, 1038, 406), (1190, 682, 1350, 717))),
        "again": (0.82, (0,), ((871, 255, 1044, 302), (1126, 911, 1261, 952))),
        "pass_confirm": (
            0.85,
            (0,),
            ((918, 262, 1005, 308), (798, 522, 1122, 558), (1133, 772, 1212, 828)),
        ),
        "boss_loot": (0.66, (0,), ((1162, 574, 1195, 605), (1199, 576, 1314, 603))),
        "boss_offer": (0.88, (0,), ((882, 361, 1038, 406), (993, 680, 1090, 721))),
    },
    "genshin": {
        "ley": (0.80, (0,), ((850, 414, 996, 453), (870, 663, 1053, 703))),
        "again": (
            0.80,
            (0,),
            ((893, 331, 1025, 401), (1110, 972, 1280, 1019), (677, 972, 828, 1019)),
        ),
        "tree": (0.77, (0,), ((1093, 517, 1136, 557), (1210, 518, 1342, 554))),
    },
}


def feature(image, box):
    x, y, r, b = box
    return cv2.cvtColor(image[y:b, x:r, :3], cv2.COLOR_BGR2GRAY)


def fit(game, examples, directory=ROOT):
    """Store just gray glyphs/icons, excluding account and variable counters."""
    out = Path(directory) / game / "anchors.npz"
    out.parent.mkdir(exist_ok=True, parents=True)
    parts = {}
    for name, (_, _, boxes) in SPECS[game].items():
        for j, box in enumerate(boxes):
            stack = np.stack([feature(im, box) for im in examples[name]])
            if any(p.std() < 5 for p in stack):
                raise ValueError(f"empty anchor {game}/{name}/{j}")
            parts[f"{name}_{j}"] = stack
    np.savez_compressed(out, **parts)
    _read.cache_clear()


@lru_cache(maxsize=8)
def _read(game, directory):
    from zipfile import BadZipFile

    try:
        with np.load(Path(directory) / game / "anchors.npz", allow_pickle=False) as archive:
            parts = {}
            for name, (_, _, boxes) in SPECS[game].items():
                for j, (x, y, r, b) in enumerate(boxes):
                    a = archive[f"{name}_{j}"]
                    if (
                        a.dtype != np.uint8
                        or a.ndim != 3
                        or not 1 <= len(a) <= 5
                        or a.shape[1:] != (b - y, r - x)
                        or any(p.std() < 5 for p in a)
                    ):
                        return {}
                    parts[name, j] = a
            return parts
    except (OSError, ValueError, KeyError, BadZipFile, EOFError):
        return {}


def available(game, directory=ROOT):
    """Advertise a camera-dependent route only with all local anchors present."""
    return game in SPECS and bool(_read(game, directory))


def souvenir_label(image):
    """The label and icon fade in before the keycap. Stop walking on this cue."""
    return matches("nte", "souvenir", image, label_only=True)


def matches(game, name, image, directory=ROOT, *, label_only=False, upper_key_only=False):
    if getattr(image, "shape", ())[:2] != (1080, 1920) or image.dtype != np.uint8:
        return False
    parts = _read(game, directory)
    if not parts or image.ndim != 3 or image.shape[2] < 3:
        return False
    cutoff, shifts, boxes = SPECS[game][name]
    if upper_key_only:
        if (game, name) != ("wuthering", "reward") or label_only:
            return False
        shifts, boxes = (-66,), boxes[:1]
    if label_only:
        if (game, name) != ("nte", "souvenir"):
            return False
        cutoff, boxes = 0.86, boxes[:2]
    for dy in shifts:
        for j, (x, y, r, b) in enumerate(boxes):
            region = feature(image, (x - 2, y + dy - 2, r + 2, b + dy + 2))
            # Hover inverts just the label on WuWa's result button.
            invert = game == "wuthering" and name == "again" and j == 1
            if not any(
                (abs(c) if invert else c).max() >= cutoff
                for c in (
                    cv2.matchTemplate(region, p, cv2.TM_CCOEFF_NORMED) for p in parts[name, j]
                )
            ):
                break
        else:
            return True
    return False
