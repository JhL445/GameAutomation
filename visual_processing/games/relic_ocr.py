"""Find text in the two zh-CN five-star drop layouts. Never infer a mark here."""

import re

from ..l3_ocr import LocalLines, bounds
from .relic_model import ROWS, TEXT, _gold


def header_boxes(im, offset):
    # The level/slot does not follow the recommendation banner. Keep the
    # trailing orange zero even when the glyph is too light in grayscale.
    slot = im[711:763, 527:671, :3]
    legend = im[592 + offset : 631 + offset, 775:1150, :3]
    return {
        "slot_level": bounds((slot.max(axis=2) < 150) | (_gold(slot) > 85), (527, 711)),
        "set": bounds(_gold(legend) > 32, (775, 592 + offset)),
    }


def row_boxes(im, offset):
    """Use the text itself for x positions, row height, and actual baseline."""
    for i, y in enumerate(ROWS):
        top = y + offset - 16
        mask = im[top : top + 33, 831:1484, :3]
        ink = _gold(mask) > 95 if i == 0 else mask.max(axis=2) < 173
        # The central gap and independent amount column prevent row wrapping
        # or a nearby activation hint from becoming another numeric stat.
        yield (
            bounds(ink[:, :280], (831, top), gap=10),
            bounds(ink[:, -144:], (1340, top)),
        )


# Some result layouts omit the gold set label. Never infer the set from
# a shared two-piece bonus, dungeon, icon, title prefix, or the expected build.
_PIECES = {
    "伶人的斑斓折扇": ("手部", "戏梦点星的伶人", "速度提高6%"),
    "伶人的悲泣假面": ("头部", "戏梦点星的伶人", "速度提高6%"),
    "伶人的滑稽戏服": ("躯干", "戏梦点星的伶人", "速度提高6%"),
    "伶人的弯月舞靴": ("脚部", "戏梦点星的伶人", "速度提高6%"),
    "异端的颅脑仪器": ("头部", "贪噬禁果的异端", "暴击伤害提高16%"),
    "异端的注射手套": ("手部", "贪噬禁果的异端", "暴击伤害提高16%"),
    "异端的饥饿短靴": ("脚部", "贪噬禁果的异端", "暴击伤害提高16%"),
    "异端的理性束衣": ("躯干", "贪噬禁果的异端", "暴击伤害提高16%"),
}


def piece_set(words, slot):
    piece = _PIECES.get(words.get("piece"))
    if not piece or piece[0] != slot or words.get("set"):
        return None
    scores = words["scores"]
    bonus = words.get("bonus", "").replace(":", "：").rstrip("。.")
    if (
        scores.get("piece", 0) >= 0.93
        and scores.get("bonus", 0) >= 0.95
        and bonus == "二件套：" + piece[2]
    ):
        return piece[1]


def read_drop(reader, offset):
    lines = LocalLines(reader)
    if not lines.model:
        return None
    result = {}
    for key, box in header_boxes(lines.image, offset).items():
        result[key] = lines.read(key, box, pad=8)
    if not result["set"]:
        result["piece"] = lines.read("piece", (785, 330, 1220, 378), pad=0)
        result["bonus"] = lines.read("bonus", (785, 584 + offset, 1220, 632 + offset), pad=0)
    # The orange +0 can lower confidence when it touches the slot name.
    # A tighter crop is supporting evidence only if both strings agree.
    if result["slot_level"] and (lines.lines.get("slot_level", {}).get("score") or 0) < 0.90:
        result["slot_check"] = lines.read("slot_check", (540, 718, 638, 752), pad=0, min_score=0.92)
    stats = []
    for i, (label, amount) in enumerate(row_boxes(lines.image, offset)):
        name = lines.read(f"label{i}", label, pad=6)
        value = lines.read(f"value{i}", amount, pad=7, min_score=0.90)
        match = re.fullmatch(r"([\u4e00-\u9fff]{2,8})(?:\(\+3可激活\))?", name)
        if match and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9])?%?", value):
            stats.append(match[1] + value)
        else:
            stats.append(None)
    result["stats"] = stats
    result["scores"] = {k: v["score"] or 0 for k, v in lines.lines.items()}
    return result


def reconcile(facts, words, model, image, offset):
    """Rescue a missing field only if a complete independent read agrees."""
    if words is None:
        return []
    from .relic_model import Classifier

    conflicts = []
    slot = re.fullmatch(r"(头部|手部|躯干|脚部|位面球|连结绳)\+([0-9]{1,2})", words["slot_level"])
    if slot and (
        facts["slot"]
        and slot[1] != facts["slot"]
        or facts["level"] is not None
        and int(slot[2]) != facts["level"]
    ):
        conflicts.append("slot_level")
    values = [facts["main"], *facts["substats"]]
    support = {}
    if words.get("slot_check") and words["slot_check"] != words["slot_level"]:
        conflicts.append("slot_level")
    if (
        slot
        and slot[2] == "0"
        and (
            words["scores"].get("slot_level", 0) >= 0.90
            or (
                words.get("slot_check") == words["slot_level"]
                and words["scores"].get("slot_check", 0) >= 0.92
            )
        )
    ):
        support.update(slot=slot[1], level="0")
    # A missing set can be restored only by the *same* trained class winning
    # with a clear margin. The OCR string never creates a new set.
    if not facts.get("set") and words.get("set") and words["scores"].get("set", 0) >= 0.97:
        support["set"] = words["set"]
    for i, text in enumerate(words["stats"]):
        if not text:
            continue
        if values[i] is not None and text != values[i]:
            conflicts.append(f"stat{i}")
        elif values[i] is None and words["scores"].get(f"label{i}", 0) >= 0.9:
            label, amount = TEXT.fullmatch(text).groups()
            support[f"stat{i}"] = label
            support.update({f"value{i}.{j}": c for j, c in enumerate(amount)})
    if (
        not conflicts
        and isinstance(model, Classifier)
        and support
        and ("set" in support or facts["slot"] is None or facts["level"] is None or None in values)
    ):
        second, scores = model.predict(image, offset, support=support)
        score, margin = scores.get("set", (0, 0))
        if (
            "set" in support
            and second.get("set") == support["set"]
            and score >= 0.85
            and margin >= 0.10
        ):
            facts["set"] = second["set"]
        if slot and second["slot"] == slot[1] and second["level"] == 0 and slot[2] == "0":
            facts.update(slot=second["slot"], level=second["level"])
        for i, value in enumerate([second["main"], *second["substats"]]):
            if value and values[i] is None and value == words["stats"][i]:
                values[i] = value
    facts["main"], facts["substats"] = values[0], values[1:]
    return conflicts
