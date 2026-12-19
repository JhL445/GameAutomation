"""Small supervised glyph and icon classifiers for the Star Rail drop panel.

Train with annotated frames, one per drop. No action, item id, avatar or account
information is a feature. Each label is a normalized mean of local shape vectors.
"""

from __future__ import annotations

import re
from collections import defaultdict

import cv2
import numpy as np

SCHEMA = "starrail.relic-glyphs.v1"
ROWS = (422, 464, 500, 536, 572)
TEXT = re.compile(r"([^0-9]+)([0-9]+(?:\.[0-9]+)?%?)")
GROUPS = ("set", "slot", "level", "stat", "digit")


def _gold(p):
    return p[:, :, 2].astype(np.int16) - p[:, :, 0]


def _vector(mask, *, trim=True):
    y, x = np.where(mask)
    if len(x) < 5:
        return None
    if trim:
        mask = mask[y.min() : y.max() + 1, x.min() : x.max() + 1]
    v = cv2.resize(mask.astype(np.float32), (24, 24), interpolation=cv2.INTER_AREA).ravel()
    return v / max(float(np.linalg.norm(v)), 1e-6)


def _runs(mask):
    columns = mask.sum(axis=0) > 1
    return np.flatnonzero(np.diff(np.r_[0, columns, 0])).reshape(-1, 2)


def layout(p):
    """The five gold stars, orange level and main-value baseline must agree."""
    stripe = p[631:657, 530:657]
    stars = _runs(_gold(stripe) > 100)
    if len(stars) != 5 or not all(6 <= b - a <= 16 for a, b in stars):
        return None
    if not 90 <= (_gold(p[718:750, 598:640]) > 100).sum() <= 200:
        return None
    # A recommendation banner shifts the entire property table down.
    offsets = [d for d in (0, 68) if (_gold(p[406 + d : 439 + d, 1360:1484]) > 90).sum() >= 90]
    return offsets[0] if len(offsets) == 1 else None


def _row(p, y, main):
    roi = p[y - 16 : y + 17]
    icon = roi[:, 795:826]
    digits = roi[:, 1360:1484]
    if main:
        im, dm = _gold(icon) > 100, _gold(digits) > 90
    else:
        # Relative contrast keeps inactive +3 rows legible.
        gray = cv2.cvtColor(icon, cv2.COLOR_BGRA2GRAY)
        im = gray < (int(gray.min()) + int(np.median(gray))) / 2
        gray = cv2.cvtColor(digits, cv2.COLOR_BGRA2GRAY)
        dm = gray < (int(gray.min()) + int(np.median(gray))) / 2
    return _vector(im), [_vector(dm[:, a:b]) for a, b in _runs(dm)]


def _tiles(p, shift):
    return {
        "set": _vector(_gold(p[595 + shift : 631 + shift, 780:1040]) > 28),
        "slot": _vector(p[716:754, 537:599, 0] < 110),
        "level": _vector(_gold(p[716:754, 598:640]) > 100, trim=False),
    }


class Classifier:
    def __init__(self, groups):
        self.groups = groups

    @classmethod
    def fit(cls, samples):
        groups = {k: defaultdict(list) for k in GROUPS}
        for frame, facts in samples:
            p = frame.pixels
            shift = layout(p)
            if shift is None or facts["level"] != 0 or facts["stars"] != 5:
                raise ValueError("训练图不符合五星新遗器布局。")
            for group, vector in _tiles(p, shift).items():
                groups[group][str(facts[group])].append(vector)
            values = [facts["main"], *facts["substats"]]
            for i, (y, value) in enumerate(zip(ROWS, values, strict=True)):
                key, number = TEXT.fullmatch(value).groups()
                stat, digits = _row(p, y + shift, i == 0)
                if len(digits) != len(number):
                    raise ValueError(f"数字分割与标注冲突 {frame.session_id}/{i} {value}")
                groups["stat"][key].append(stat)
                for digit, tile in zip(number, digits):
                    groups["digit"][digit].append(tile)
        trained = {}
        for group, entries in groups.items():
            if not entries:
                raise ValueError("缺少可用的训练样本。")
            labels = sorted(entries)
            centers = np.stack([np.mean(entries[k], axis=0) for k in labels])
            centers /= np.maximum(np.linalg.norm(centers, axis=1, keepdims=True), 1e-6)
            trained[group] = (labels, centers)
        return cls(trained)

    def save(self, path, *, runs, hashes):
        data = {"schema": SCHEMA, "runs": sorted(runs), "hashes": sorted(hashes)}
        for key, (labels, centers) in self.groups.items():
            data[key + "_labels"], data[key + "_centers"] = labels, centers
        with open(path, "xb") as stream:
            np.savez_compressed(stream, **data)

    @classmethod
    def load(cls, path):
        groups = {}
        with np.load(path, allow_pickle=False) as data:
            if str(data["schema"]) != SCHEMA:
                raise ValueError("遗器模型版本不匹配。")
            for key in GROUPS:
                labels, centers = data[key + "_labels"].tolist(), data[key + "_centers"]
                if (
                    not labels
                    or centers.shape != (len(labels), 576)
                    or not np.isfinite(centers).all()
                ):
                    raise ValueError("遗器模型参数无效。")
                groups[key] = (labels, centers)
        return cls(groups)

    def read_digits(self, mask):
        """Reuse the learned typeface on isolated numeric labels."""
        labels, centers = self.groups["digit"]
        value = ""
        for a, b in _runs(mask):
            v = _vector(mask[:, a:b])
            if v is None:
                return None
            scores = centers @ v
            best = int(scores.argmax())
            if (
                not labels[best].isdecimal()
                or scores[best] < 0.90
                or len(labels) < 2
                or scores[best] - np.partition(scores, -2)[-2] < 0.035
            ):
                return None
            value += labels[best]
        return int(value) if value else None

    def predict(self, p, shift, *, support=None):
        scores = {}

        def classify(group, key, v):
            if v is None:
                return None
            labels, centers = self.groups[group]
            s = centers @ v
            best = int(s.argmax())
            margin = float(s[best] - np.partition(s, -2)[-2]) if len(s) > 1 else 1.0
            scores[key] = [round(float(s[best]), 4), round(margin, 4)]
            # A second recognizer may corroborate the nearest glyph, never
            # replace it or rescue an ambiguous nearest-neighbour decision.
            if support and support.get(key) == labels[best] and s[best] >= 0.75 and margin >= 0.065:
                return labels[best]
            if s[best] < 0.90 or margin < 0.035:
                return None
            return labels[best]

        facts = {key: classify(key, key, v) for key, v in _tiles(p, shift).items()}
        facts["level"] = 0 if facts["level"] == "0" else None
        facts["stars"] = 5
        values = []
        for i, y in enumerate(ROWS):
            icon, digits = _row(p, y + shift, i == 0)
            label = classify("stat", f"stat{i}", icon)
            chars = [classify("digit", f"value{i}.{j}", v) for j, v in enumerate(digits)]
            value = label + "".join(chars) if label and chars and all(chars) else ""
            values.append(value if TEXT.fullmatch(value) else None)
        # Label strokes (not the background) are muted for a preview.
        bottom = p[554 + shift : 589 + shift, 830:999, :3]
        low = np.percentile(bottom, 2)
        active = 4 if low < 65 else 3 if 105 <= low <= 160 else None
        facts.update(main=values[0], substats=values[1:], active_lines=active)
        return facts, scores
