"""Genshin L3 menu evidence. Match purposes and actors, never destinations by city."""

import re
from dataclasses import dataclass

import cv2
import numpy as np

from .menu_ocr import for_image


@dataclass(frozen=True)
class Cue:
    kind: str
    box: tuple | None = None
    value: int | str | tuple | None = None


def agree(a, b):
    """Small glyph jitter is fine, different actions or balances are not."""
    if not a or not b or (a.kind, a.value) != (b.kind, b.value):
        return None
    if a.box == b.box or (a.box and b.box and max(abs(x - y) for x, y in zip(a.box, b.box)) <= 12):
        return b


def receptionist(lines):
    """Find the cyan job title, then read the name above it, anywhere in the play area."""
    image = lines.image
    b, g, r = cv2.split(image[100:720, 160:1640, :3].astype(np.int16))
    cyan = ((g - r > 56) & (b - r > 45) & (g > 140) & (abs(g - b) < 56)).astype(np.uint8)
    shapes = cv2.connectedComponentsWithStats(cv2.dilate(cyan, np.ones((5, 17), np.uint8)))[2]
    found = []
    for i, (x, y, w, h, _) in enumerate(shapes[1:].tolist()):
        if 116 < w < 280 and 16 <= h < 38:
            x, y = x + 160, y + 100
            mid = x + w // 2
            if (
                "冒险家协会接待员" in lines.read(f"job{i}", (x, y, x + w, y + h))
                and lines.read(f"name{i}", (mid - 45, y - 34, mid + 45, y - 3)) == "凯瑟琳"
            ):
                found.append(mid)
    return found[0] if len(found) == 1 else None


def interaction(lines):
    if lines.line("key", (1098, 508, 1140, 567), ("dark", 100)) == "F":
        return lines.line("interact", (1213, 512, 1400, 570), ("light", 192))
    return ""


def guild_map(lines):
    # The frame-rate overlay can overlap the edge of the panel title.
    if lines.read("guild", (1491, 12, 1631, 58)) != "冒险家协会":
        return None
    for ink in (("dark", 162), ("light", 190)):
        text = lines.line("travel", (1503, 974, 1828, 1044), ink)
        if re.fullmatch(r"传送(?:至[\u4e00-\u9fff·]{1,16})?", text):
            return Cue("GUILD_MAP", lines.box("travel"), text)


def exchange(lines):
    first = lines.line("exchange", (565, 439, 1370, 486), ("dark", 129))
    match = re.fullmatch(r"当前可通过历练点兑换([1-4])次委托奖励[,，]以完成全部的每日委托", first)
    if not match:
        return None
    second = lines.line("extra", (558, 481, 1302, 532), ("dark", 125))
    if (
        second.strip("。?？") == "是否确认领取委托奖励以及「每日委托」的额外奖励"
        and lines.line("confirm", (1108, 723, 1250, 796)) == "确认"
    ):
        return Cue("EXCHANGE", lines.box("confirm"), int(match[1]))


def receipt(lines):
    if (
        lines.line("got", (860, 253, 1076, 329), ("light", 166)).strip("、") != "获得"
        or lines.line("blank", (840, 718, 1090, 782), ("light", 158)) != "点击空白区域继续"
    ):
        return None
    # Reward counts and locations vary. Find the currency, then read the number above.
    for text in lines.candidates("currency", (432, 579, 1488, 642), ("light", 180)):
        if text != "原石":
            continue
        x, y, r, _ = next(reversed(lines.lines.values()))["box"]
        mid = (x + r) // 2
        count = lines.line("amount", (mid - 41, y - 42, mid + 41, y - 3), ("dark", 145))
        if count in ("30", "40", "50", "60"):
            return Cue("COMMISSION_RECEIPT", lines.box("blank"), int(count))


def reward_dialogue(lines):
    """With autoplay off the receptionist waits for one dialogue advance."""
    if lines.line("speaker", (906, 844, 1024, 897), ("light", 176)) != "凯瑟琳":
        return None
    caption = lines.line("payout", (597, 902, 1323, 960), ("light", 176))
    if re.fullmatch(r"感谢你完成了今天的委托[,，]这是给你的奖励[。！!]?", caption):
        return Cue("REWARD_DIALOGUE", lines.box("payout"))


def guild(image, *, world=False, route=False, submitted=False):
    lines = for_image(image)
    if submitted:
        return receipt(lines) or (None if world else reward_dialogue(lines))
    if world:
        if interaction(lines) == "凯瑟琳":
            return Cue("RECEPTIONIST")
        if route:
            x = receptionist(lines)
            if x is not None:
                return Cue("APPROACH", value="left" if x < 814 else "right" if x > 1106 else "walk")
        return None
    modal = exchange(lines) or guild_map(lines)
    if modal:
        return modal
    if lines.line("speaker", (906, 844, 1024, 897), ("light", 176)) == "凯瑟琳":
        # Options above or below the daily one include unrelated expeditions and ranks.
        for y in range(198, 816, 8):
            strip = image[y : y + 34, 1310:1628, :3]
            if (strip[:, :, 2] > 181).sum() < 850:
                continue
            box = (1309, y, 1627, y + 34)
            if lines.read(f"choice{y}", box, min_score=0.91) == "领取「每日委托」奖励":
                return Cue("DAILY_OPTION", box)


def handbook_link(image, facts):
    n = facts.get("commission_rewards")
    if (
        facts.get("issues")
        or type(n) is not int
        or not 0 <= n <= 4
        or (n < 4 and facts.get("resin_progress") != 120)
        or facts.get("bonus_claimed")
    ):
        return None
    lines = for_image(image)
    if lines.line("link", (495, 816, 650, 879), ("dark", 146)) == "领取奖励":
        return Cue("GUILD_LINK", lines.box("link"), n)


def pass_page(image):
    lines = for_image(image)
    title = lines.line("pass", (125, 0, 380, 100))
    if not title:
        title = lines.read("pass.title", (143, 26, 337, 68))
    if title not in ("纪行/任务", "纪行/珍珠纪行"):
        return None
    action = lines.line("claim", (1673, 943, 1854, 1010), ("dark", 140))
    if title == "纪行/任务":
        if lines.line("today", (197, 334, 409, 391), ("dark", 134)) != "今日任务":
            return None
        if action == "一键领取":
            return Cue("TASK_CLAIM", lines.box("claim"))
        if (
            not action
            and lines.line("in_progress", (1579, 355, 1722, 419), ("dark", 187)) == "进行中"
            and (image[941:1012, 1620:1860, :3].min(axis=2) > 183).mean() < 0.08
        ):
            return Cue("TASK_CHECKED")
    elif action == "一键领取":
        return Cue("LEVEL_CLAIM", lines.box("claim"))
    elif action == "解锁珍珠纪行":
        return Cue("LOCKED_ONLY")
    elif not action:
        return Cue("LEVEL_TAB")


def checked_pass_column(image):
    """Only the first visible column at the current level, with three paid/free checks."""
    lines = for_image(image)
    level = lines.line("level", (307, 207, 401, 282), ("dark", 148))
    if (
        not re.fullmatch(r"[1-9]\d?", level)
        or lines.line("current", (316, 300, 424, 367), ("light", 180)) != level + "级"
        or lines.line("next", (424, 300, 622, 367), ("light", 180)) != str(int(level) + 1) + "级"
    ):
        return False
    for y in (433, 607, 731):
        h, s, v = cv2.split(cv2.cvtColor(image[y - 36 : y + 36, 335:419, :3], cv2.COLOR_BGR2HSV))
        green = ((h > 30) & (h < 54) & (s > 94) & (v > 186)).astype("uint8")
        stats = cv2.connectedComponentsWithStats(green)[2][1:]
        if not any(
            30 <= w <= 40 and 23 <= height <= 34 and 210 <= area <= 390
            for _, _, w, height, area in stats.tolist()
        ):
            return False
    return True


def pass_commissions(image):
    """An independent count, never evidence of the guild bonus on its own."""
    lines = for_image(image)
    for i in range(4):
        y = 343 + 127 * i
        if (
            lines.line(f"task{i}", (449, y, 735, y + 46), ("dark", 137)) == "领取4次每日委托奖励"
            and lines.line("count", (439, y + 44, 544, y + 90), ("dark", 136)) == "4/4"
        ):
            return True
    return False
