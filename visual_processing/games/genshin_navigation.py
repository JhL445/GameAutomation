"""Stationary domain navigation and read-only transition evidence, reference 1080p."""

import re

import cv2
import numpy as np

from .genshin_domain import DOMAIN_LABELS
from .genshin_rewards import Cue, interaction
from .menu_ocr import for_image

# The overworld name differs from the challenge name. Unknown gates need guidance.
GATES = {("artifact", "冬隙"): "影蚀的遗伤"}


def loading(image):
    """Only buys a short, bounded wait. Never authorizes an input."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return False
    sample = image[30:1020:12, 60:1860:12, :3]
    return bool(
        (sample.max(axis=2) < 9).mean() > 0.99
        or (np.abs(sample.astype(np.int16) - 30).max(axis=2) < 7).mean() > 0.95
    )


def route(image, kind, stage, world):
    gate = GATES.get((kind, stage))
    if not gate:
        return
    lines = for_image(image)
    if world:
        if interaction(lines) == gate:
            return Cue("GATE_F")
        return

    def text(key, box):
        return lines.read(key, box, min_score=0.90)

    if text("teleport", (1638, 963, 1808, 1039)) == "传送":
        level = text("level", (1451, 639, 1820, 698))
        if text("gate", (1481, 5, 1807, 53)) == gate and re.fullmatch(
            DOMAIN_LABELS[kind] + "秘境[:：]" + re.escape(stage) + "IV", level
        ):
            return Cue("TELEPORT", (1640, 984, 1755, 1026))
        return
    if (
        text("domains", (242, 395, 354, 475)) != "秘境"
        or text("commissions", (247, 301, 349, 365)) != "委托"
    ):
        return
    if text("category", (442, 285, 674, 375)) == "秘境·圣遗物":
        if (
            text("row", (753, 286, 1068, 342)) == gate
            and text("drop", (1086, 242, 1231, 305)) == "概率掉落"
        ):
            return Cue("DOMAIN_PIN", (1524, 301, 1577, 350))
        if text("header", (747, 245, 927, 324)) == "秘境":
            return Cue("ARTIFACT_TAB", (484, 314, 603, 362))
        return
    if text("daily", (435, 505, 739, 560)) == "每日委托奖励":
        return Cue("DOMAIN_TAB", (266, 414, 326, 458))


def key_passed(image):
    """A close red start key fills part of the lens, unlike the avatar's red hair."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return False
    h, s, v = cv2.split(cv2.cvtColor(image[105:904, 540:1490, :3], cv2.COLOR_BGR2HSV))
    color = ((h >= 168) | (h < 3)) & (s > 131) & (v > 134)
    return any(
        height > 310 and area > 30000 and w > 90
        for x, y, w, height, area in cv2.connectedComponentsWithStats(color.astype("uint8"))[2][
            1:
        ].tolist()
    )


def leave_for_healing(image, model):
    if not model.match(image, "ABORT", 0.85):
        return
    lines = for_image(image)
    if (
        lines.read("title", (868, 256, 1059, 337)) == "提示"
        and lines.read("message", (790, 462, 1120, 552)).rstrip("。") == "退出秘境"
        and lines.read("cancel", (630, 702, 811, 796)) == "取消"
        and lines.read("ok", (1100, 708, 1273, 797)) == "确认"
    ):
        return Cue("LEAVE_FOR_HP", (1135, 733, 1220, 774))


def guild_greeting(image):
    lines = for_image(image)
    if (
        lines.read("speaker", (871, 830, 1054, 892)) == "凯瑟琳"
        and lines.line("hello", (754, 935, 1250, 980), ("light", 190)).rstrip("!！")
        == "向着星辰与深渊"
    ):
        return Cue("GREETING", (855, 941, 1069, 971))


def clear_banner(image):
    return for_image(image).read("clear", (787, 212, 1131, 298), min_score=0.90) == "挑战达成"
