"""Small, local nearest-neighbour model for the guide and equipped relic pages."""

from __future__ import annotations

from collections import defaultdict
import re

import numpy as np

from .relic_model import TEXT, _gold, _runs, _vector

SCHEMA = "starrail.guide.v1"
SLOTS = ("头部", "手部", "躯干", "脚部", "位面球", "连结绳")
STATS = ("hp", "atk", "def", "speed", "crit_rate_pct", "crit_dmg_pct", "break_effect_pct")
ROWS = (568, 612, 650, 688, 727)
TABS = {
    "DAILY_TRAINING": ("build_tab", "生存索引", (455, 186, 511, 240)),
    "BUILD_PLAN": ("daily_tab", "每日实训", (337, 186, 390, 240)),
    "奖励": ("missions_tab", "任务", (943, 42, 978, 87)),
    "任务": ("rewards_tab", "奖励", (841, 42, 886, 87)),
}


def tab_icon(p, box):
    x, y, r, b = box
    return _vector(p[y:b, x:r, 1] > 127, trim=False)


def glyphs(mask):
    return [_vector(mask[:, a:b]) for a, b in _runs(mask)]


def rows(p):
    for i, y in enumerate(ROWS):
        band = p[y - 16 : y + 16]
        symbol = band[:, 762:790]
        digits = band[:, 1009:1125]
        count = p[y - 11 : y + 11, 1133:1148, 1] > 135
        yield (
            _vector(symbol[:, :, 1] > 155 if i else _gold(symbol) > 88),
            glyphs(digits[:, :, 1] > 155 if i else _gold(digits) > 88),
            _vector(count) if i and count.sum() > 8 else None,
        )


def panel_rows(p):
    for i, key in enumerate(STATS):
        y = 562 + i * 41
        roi = p[y - 16 : y + 16, 1380:1565, 1]
        yield key, glyphs(roi < (188 if i == 6 else 154))


def level(p):
    return _vector(p[475:512, 762:848, 1] > 210, trim=False)


class GuideModel:
    """Fit on cropped labels. No scene coordinates from the demonstration become actions."""

    def __init__(self, groups):
        self.groups = groups

    @classmethod
    def fit(cls, samples):
        data = defaultdict(list)

        def add(group, label, vec):
            if vec is None:
                raise ValueError(f"空白训练特征 {group} {label}")
            data[group].append((str(label), vec))

        for p, scene, facts in samples:
            key = facts.get("tab") if scene == "NAMELESS_HONOR" else scene
            if key in TABS:
                name, _, box = TABS[key]
                add("tab", name, tab_icon(p, box))
            if scene == "CHARACTER" and facts.get("stats"):
                for name, vectors in panel_rows(p):
                    value = facts["stats"][name]
                    text = f"{value:.1f}%" if name.endswith("_pct") else str(value)
                    for char, v in zip(text, vectors, strict=True):
                        add("panel", char, v)
            if (
                scene not in ("RELIC", "EQUIPPED_RELIC")
                or "hits" not in facts
                or "name" not in facts
            ):
                continue
            add("level", facts["level"], level(p))
            for (symbol, digits, count), stat, hits in zip(
                rows(p), [facts["main"], *facts["substats"]], [0, *facts["hits"]], strict=True
            ):
                label, value = TEXT.fullmatch(stat).groups()
                add("stat", label, symbol)
                for char, v in zip(value, digits, strict=True):
                    add("digit", char, v)
                if hits:
                    add("hits", hits, count)
                elif count is not None:
                    raise ValueError("副词条次数标注不一致")
        if set(data) != {"stat", "hits", "level", "panel", "digit", "tab"}:
            raise ValueError("缺少遗器、面板或页签标注")
        return cls(
            {
                k: (np.array([label for label, v in pairs]), np.stack([v for _, v in pairs]))
                for k, pairs in data.items()
            }
        )

    def save(self, path, hashes, runs):
        with open(path, "xb") as stream:
            np.savez_compressed(
                stream,
                schema=SCHEMA,
                hashes=sorted(hashes),
                runs=sorted(runs),
                **{k + str(i): a for k, pair in self.groups.items() for i, a in enumerate(pair)},
            )

    @classmethod
    def load(cls, path):
        groups = {}
        with np.load(path, allow_pickle=False) as data:
            if str(data["schema"]) != SCHEMA:
                raise ValueError("指南模型版本不符")
            for k in ("stat", "hits", "level", "panel", "digit", "tab"):
                labels, vectors = data[k + "0"], data[k + "1"]
                if (
                    vectors.shape != (len(labels), 576)
                    or not len(labels)
                    or not np.isfinite(vectors).all()
                ):
                    raise ValueError("指南模型数据无效")
                groups[k] = (labels, vectors)
        return cls(groups)

    def match(self, kind, vector, minimum=0.92):
        if vector is None:
            return None
        labels, vectors = self.groups[kind]
        scores = vectors @ vector
        best = scores.argmax()
        if (
            scores[best] < minimum
            or scores[best] - scores[labels != labels[best]].max(initial=0) < 0.03
        ):
            return None
        return str(labels[best])

    def number(self, group, vectors):
        value = "".join(self.match(group, v) or "?" for v in vectors)
        if re.fullmatch(r"\d{1,6}(?:\.\d%)?", value):
            return value

    def equipped(self, p):
        values, hits = [], []
        for i, (symbol, digits, count) in enumerate(rows(p)):
            label = self.match("stat", symbol)
            number = self.number("digit", digits)
            values.append(label + number if label and number else None)
            if i:
                n = self.match("hits", count) if count is not None else "0"
                hits.append(int(n) if n else None)
        lvl = self.match("level", level(p), 0.98)
        return dict(level=int(lvl) if lvl else None, main=values[0], substats=values[1:], hits=hits)

    def panel(self, p):
        stats = {}
        for key, vectors in panel_rows(p):
            text = self.number("panel", vectors)
            if text and text.endswith("%") == key.endswith("_pct"):
                stats[key] = float(text[:-1]) if text.endswith("%") else int(text)
        return stats
