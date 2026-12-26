"""NTE settlement and cassette-detail readers in the 1920 x 1080 reference view."""

import re

import cv2
import numpy as np

from .nte_city import field, for_image

Y, X = np.ogrid[-54:55, -54:55]
R2 = X * X + Y * Y
RING = (R2 > 28**2) & (R2 < 36**2)
CENTER = R2 < 28**2


def gallery_slots(im):
    """Identify fully visible gold cassette rims. Gold currency lacks the white emblem."""
    if im.shape[:2] != (1080, 1920):
        return []
    result = []
    for x in range(306, 1624, 172):
        tile = im[470:579, x - 54 : x + 55, :3]
        h, s, v = cv2.split(cv2.cvtColor(tile, cv2.COLOR_BGR2HSV))
        # The hunter XP overlay briefly dims the whole reward strip.
        peak = int(v.max())
        orange = (h > 3) & (h < 20) & (s > 88) & (v > max(144, 0.64 * peak))
        emblem = (s < 75) & (v > max(165, 0.77 * peak))
        if orange[RING].mean() > 0.80 and emblem[CENTER].mean() > 0.12:
            # The center icon alone is not a set name. Require the detail panel.
            result.append((x // 2, None))
    return result


def substat(text):
    flat = re.fullmatch(r"(生命值|攻击力|防御力|环合强度|倾陷强度)增加\d+", text)
    if flat:
        return flat[1]
    percent = re.fullmatch(r"(攻击力|防御力|生命值|暴击率|暴击伤害)提升\d+(?:\.\d+)?%", text)
    if percent:
        name = percent[1]
        return name if name.startswith("暴击") else name + "%"
    if re.fullmatch(r"伤害增加\d+(?:\.\d+)?%", text):
        return "伤害增加"


def detail(im):
    """Called only after the +0, S badge and detail template passed."""
    m = for_image(im)
    if not m.model:
        return None
    if (
        field(m, (410, 90, 463, 115)) != "「卡带」"
        or field(m, (458, 153, 487, 174)) != "+0"
        or field(m, (358, 270, 415, 287)) != "副属性"
    ):
        return None
    head = field(m, (458, 126, 566, 150)).replace(":", "：")
    name = head[1:-1] if head.startswith("「") and head.endswith("」") else None
    main = field(m, (378, 248, 512, 268))
    value = field(m, (519, 248, 596, 267))
    if re.fullmatch(r"[光暗灵咒魂相]属性异能伤害增强", main):
        main = main[0]
    if main in ("攻击力", "生命值", "防御力"):
        if re.fullmatch(r"\d+(?:\.\d+)?%", value):
            main += "%"
        elif not value.isdecimal():
            main = None
    subs = [substat(field(m, (377, y - 9, 531, y + 10))) for y in (295, 318, 341, 364)]
    return name, main, subs
