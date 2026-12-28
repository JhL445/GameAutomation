"""Read only reviewed new S-rank disc layouts. No inventory or control access."""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

from visual_processing.demonstration import events, load_image
from visual_processing.observation import compact
from visual_processing.visual import Region, WindowsOCR

# Two columns of fixed labels and right-aligned values. A numeric match alone
# cannot distinguish e.g. ATK% from HP% or CRIT DMG from DEF%.
CELLS = ((645, 572), (986, 572), (645, 626), (986, 626))
MAIN = {
    "生命值": "hp",
    "攻击力": "atk",
    "防御力": "def",
    "暴击率": "cr",
    "暴击伤害": "cd",
    "异常精通": "ap",
    "穿透率": "pen%",
    "冲击力": "impact",
    "能量自动回复": "regen",
    "异常掌控": "mastery",
    "火属性伤害加成": "fire",
    "冰属性伤害加成": "ice",
    "物理伤害加成": "physical",
    "电属性伤害加成": "electric",
    "以太伤害加成": "ether",
}


def read_text(ocr, image, rect, *, scale=2, threshold=None):
    view = Region(SimpleNamespace(pixels=image), rect)
    lines = asyncio.run(ocr.read(view, scale=scale, threshold=threshold, invert=True))
    return compact("".join(line.text for line in lines))


def parse_main(text):
    match = re.fullmatch(r"([一-龥]+)\d+(?:[.,·]\d+)?(%)?", text)
    if not match:
        return None
    key = MAIN.get(match[1])
    if key in ("hp", "atk", "def"):
        return key + (match[2] or "")
    if key == "ap" or match[2]:
        return key


def recover_title(lines, partial, main):
    """Only recover a damaged slot when the set and main stat also agree."""
    known = re.fullmatch(r"(星之碑|赤翼夜曲)\[.*", partial)
    if not known or not main:
        return None
    votes = []
    for ink in (150, 180):
        title = lines.line(f"disc.title.{ink}", (624, 227, 1000, 290), ("light", ink), score=0.94)
        value = lines.line(f"disc.main.{ink}", (620, 450, 962, 505), ("light", ink), score=0.94)
        if not re.fullmatch(known[1] + r"\[[1-6]\]", title) or parse_main(value) != main:
            return None
        votes.append((title, value))
    return int(votes[0][0][-2]) if votes[0] == votes[1] else None


def recover_header(lines, series, title, main):
    """Require set template + exact title and main across two OCR thresholds."""
    expected = {"star": "星之碑", "wing": "赤翼夜曲"}.get(series)
    if not expected:
        return None
    votes = []
    for ink in (145, 180):
        label = lines.line(f"disc.header.{ink}", (624, 227, 1000, 290), ("light", ink), score=0.94)
        value = lines.line(f"disc.stat.{ink}", (620, 450, 962, 505), ("light", ink), score=0.94)
        parsed = parse_main(value)
        if (
            not re.fullmatch(expected + r"\[[1-6]\]", label)
            or not parsed
            or (main and parsed != main)
        ):
            return None
        if re.fullmatch(r"[一-龥]{3,4}\[[1-6]\]", title) and label != title:
            return None
        votes.append((label, value))
    if votes[0] == votes[1]:
        return int(label[-2]), parsed


def _templates(im, i, pad=0):
    """Return name and numeric regions, leaving a margin for JPEG/rounding."""
    x, y = CELLS[i]
    channel = im[y - 14 - pad : y + 14 + pad, :, :3].min(axis=2)
    return (
        channel[:, x - 4 - pad : x + 110 + pad],
        channel[:, x + 205 - pad : x + 298 + pad],
    )


def _match(samples, cell):
    import cv2

    scores = {}
    for key, pair in samples:
        similarity = min(
            float(cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED).max())
            for roi, template in zip(cell, pair)
        )
        scores[key] = max(similarity, scores.get(key, -1))
    ranked = sorted(scores, key=scores.get, reverse=True)
    if (
        ranked
        and scores[ranked[0]] >= 0.93
        and (len(ranked) == 1 or scores[ranked[0]] - scores[ranked[1]] >= 0.06)
    ):
        return ranked[0]


class DiscStats:
    """Templates are learned from verified item labels, never the intended action."""

    def __init__(self, root):
        self.ocr = WindowsOCR()
        self.examples = []
        base = Path(root)
        for row in json.loads((base / "discs.json").read_text(encoding="utf8")):
            if not row.get("verified") or row.get("series") not in ("star", "wing"):
                continue
            folder = (base.parent / row["before"]).resolve()
            if not folder.is_relative_to(base.parent.resolve()):
                raise ValueError("盘子样本路径越界")
            log = events(folder)
            if log[0].get("game") != "zzz" or log[0].get("version") != "3.4.0":
                raise ValueError("盘子样本版本不符")
            frames = [entry for entry in log if entry["event"] == "frame"]
            im = load_image(folder, frames[1] if folder.parent == base.resolve() else frames[-1])
            for i, key in enumerate(row["subs"]):
                self.examples.append((key, tuple(x.copy() for x in _templates(im, i))))

    def subs(self, im, count=4):
        return [_match(self.examples, _templates(im, i, 3)) for i in range(count)]

    def read(self, im, series=None, count=4):
        title = read_text(self.ocr, im, (624, 227, 1000, 290), threshold=170)
        slot = re.fullmatch(r"[一-龥]{3,4}\[([1-6])\]", title)
        rect = (620, 450, 962, 505)
        main = parse_main(read_text(self.ocr, im, rect))
        # Fixed-slot values such as DEF 46 sometimes disappear at 2x.
        # Require the numeric suffix on a second pass, never infer it from the slot.
        if not main:
            main = parse_main(read_text(self.ocr, im, rect, scale=3))
        if series and (not main or not slot):
            from .menu_ocr import for_image

            header = recover_header(for_image(im), series, title, main)
            if not header:
                return {}
            position, main = header
        elif not main:
            return {}
        elif slot:
            if series and title.split("[")[0] != {"star": "星之碑", "wing": "赤翼夜曲"}.get(series):
                return {}
            position = int(slot[1])
        else:
            from .menu_ocr import for_image

            position = recover_title(for_image(im), title, main)
            if position is None:
                return {}
        facts = {"slot": position, "main": main}
        stats = self.subs(im, count)
        if all(stats):
            facts["subs"] = stats
        return facts

    def locked(self, im):
        # Never infer a lock from a missing discard icon. Require the inverse action.
        label = read_text(self.ocr, im, (832, 930, 1118, 991))
        return label in {"R弃置T解除锁定", "R弃置T解锁"}
