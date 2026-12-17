"""Star Rail 1920×1080 zh-CN observations. Labels describe pixels, not click permissions."""

from __future__ import annotations

import re

from ext_intf.launch import LaunchError
from ext_intf.reference import is_scaled
from ..observation import Reader, compact
from ..visual import Region
from .starrail_daily import daily_training, has_spinner, loading_guide
from .starrail_panels import drop, party_panel
from .starrail_battle import battle_panel
from .starrail_progress import progress_panel
from .starrail_guide import additional_panel, navigation, interruption

GAME_SCHEMA = "starrail.observation.v1"


def check_layout(frame):
    if (
        (frame.window.client_size != (1920, 1080) and not is_scaled(frame))
        or frame.window.window_mode != "fullscreen_like"
        or frame.pixels.shape[:2] != (1080, 1920)
    ):
        raise LaunchError("UNSUPPORTED_LAYOUT", "当前仅适配崩铁 1920×1080 全屏简体中文界面。")


AREA = (45, 5, 235, 46)
HUD = (1730, 208, 1910, 278)
ROW = (1270, 905, 1790, 951)
ASSIGNMENTS = (1660, 383, 1790, 428)
LEVEL = (1275, 242, 1422, 278)
ENTRY = (849, 990, 1071, 1040)
UPDATE_CHECK = (223, 908, 440, 966)
GUIDE = (94, 25, 255, 67)
DAILY = (94, 64, 225, 99)

# Only these visible label strings can become identified menu entries.
MENU = {
    "商店": "shop",
    "好友": "friends",
    "委托": "assignments",
    "旅情事记": "events",
    "合成": "synthesis",
    "成就": "achievements",
    "短信": "messages",
    "无名勋礼": "nameless_honor",
    "跃迁": "warp",
    "角色": "characters",
    "指南": "guide",
    "联机玩法": "multiplayer",
    "导航": "navigation",
    "教学目录": "tutorials",
    "编队": "team",
    "背包": "inventory",
    "任务": "missions",
    "游戏工具": "tools",
}


def _loading(frame):
    """Three illustrated panels on a very dark backdrop with a text band below."""

    def stats(rect):
        return Region(frame, rect).summary()

    for x in (100, 1450):
        side = stats((x, 260, x + 340, 712))
        if side["mean_gray"] > 32 or side["std_gray"] > 7:
            return False
    cards = [stats((x, 480, x + 220, 605)) for x in (580, 850, 1120)]
    return (
        all(c["mean_gray"] > 32 and c["std_gray"] > 14 for c in cards)
        and stats((720, 848, 1200, 934))["std_gray"] > 12
    )


def _badge(frame, x, y):
    """Require a red marker with a white interior near the tile's corner."""
    import cv2
    import numpy as np

    left, top = x - 16, y - 16
    roi = Region(frame, (left, top, x + 16, y + 16)).pixels
    b, g, r, _ = cv2.split(roi)
    red = (r > 165) & (g < 100) & (b < 100)
    white = (b > 195) & (g > 195) & (r > 195)
    if np.count_nonzero(red) < 300 or np.count_nonzero(white[6:26, 12:20]) < 16:
        return None
    return (left, top, x + 16, y + 16)


async def _phone(reader: Reader, brief: bool):
    result = reader.result
    raw = await reader.text("level", LEVEL, scale=3, threshold=190, invert=True)
    match = re.fullmatch(r"开拓等级([0-9]{1,2})", raw)
    result.facts["level"] = int(match[1]) if match else None
    if not match:
        result.issues.append("level_unreadable")
    if brief:
        return
    found = {}
    for row, y in enumerate((386, 516, 645, 775, 905)):
        rect = ROW if row == 4 else (1270, y, 1795, y + 44)
        for line in await reader.lines(f"menu.row{row}", rect):
            label = compact(line.text)
            if label in MENU:
                found[label] = line.box_client
    # Some light strokes disappear in the illustrated header. Retry just that label.
    if "合成" not in found:
        lines = await reader.lines(
            "menu.synthesis", (1550, 514, 1650, 563), scale=3, invert=True, dilate=True
        )
        for line in lines:
            if compact(line.text) == "合成":
                found["合成"] = line.box_client

    for label, box in sorted(found.items(), key=lambda pair: (pair[1][1] // 100, pair[1][0])):
        l, t, r, b = box
        col = round(((l + r) / 2 - 1341) / 129.5)
        row = round(((t + b) / 2 - 407) / 129.5)
        if not (0 <= col <= 3 and 0 <= row <= 4):
            result.issues.append("menu_layout_mismatch")
            continue
        if row < 2 and col == 0:
            col = 1  # Two-column shop and event tiles.
        x, y = round(1395 + 129.5 * col), round(318 + 129.5 * row)
        if label == "联机玩法":
            x, y = 1423, 701  # Update banner uses a separate marker.
        badge = _badge(result.frame, x, y)
        item = dict(id=MENU[label], label=label, box_client=box, red_badge=badge is not None)
        if badge:
            item["badge_box_client"] = badge
        result.elements.append(item)
    if len(found) < len(MENU):
        result.issues.append("menu_labels_incomplete")


async def _world(reader: Reader):
    result = reader.result
    lines = await reader.lines("latency_ms", (1810, 73, 1908, 115), scale=3, invert=True)
    latency = compact(lines[0].text) if len(lines) == 1 and lines[0].box_client[0] >= 1825 else ""
    match = re.fullmatch(r"([0-9]{1,4})ms", latency, flags=re.IGNORECASE)
    if not match:
        # Exclude the signal bars. They can be recognized as a leading digit.
        latency = await reader.text("latency_retry", (1825, 70, 1908, 119))
        match = re.fullmatch(r"([0-9]{1,4})ms", latency, flags=re.IGNORECASE)
    if not match:
        # Optional local English OCR can disambiguate numerals from Chinese radicals.
        try:
            latency = await reader.text(
                "latency_en", (1825, 70, 1908, 119), scale=3, invert=True, language="en-US"
            )
            match = re.fullmatch(r"([0-9]{1,4})ms", latency, flags=re.IGNORECASE)
        except LaunchError as exc:
            if exc.code != "OCR_UNAVAILABLE":
                raise
            reader.note("latency_en", method="Windows.Media.Ocr", unavailable="en-US")
    result.facts["latency_ms"] = int(match[1]) if match else None
    if not match:
        result.issues.append("latency_unreadable")
    prompt = await reader.lines(
        "interaction_prompt", (1140, 583, 1488, 642), scale=3, threshold=110, invert=True
    )
    if len(prompt) == 1:
        label = compact(prompt[0].text)
        if re.fullmatch(r"[\u4e00-\u9fff]{2,12}", label):
            result.elements.append(
                dict(id="interaction_prompt", label=label, box_client=prompt[0].box_client)
            )


async def extract(reader: Reader, *, brief=False):
    result = reader.result
    if not brief and await interruption(reader):
        return
    if await drop(reader, brief):
        return
    hud = await reader.text("hud", HUD)
    area = (
        await reader.text("area", AREA, scale=3, invert=True) if hud.startswith("状态效果") else ""
    )
    if area and not re.search(r"[\w」』】)]$", area):
        retry = await reader.text("area_retry", AREA, scale=4, invert=True)
        if re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9·]+", retry):
            area = retry
    row = await reader.text("menu_bottom", ROW)
    assignments = await reader.text("assignments", ASSIGNMENTS)
    world = bool(area)
    menu = row == "编队背包任务游戏工具" and assignments == "委托"
    guide = await reader.text("guide", GUIDE) == "星际和平指南"
    daily = guide and await reader.text("guide_tab", DAILY) == "每日实训"
    prompt = await reader.lines("entry", ENTRY)
    entry = len(prompt) == 1 and compact(prompt[0].text) == "点击进入"
    if sum((world, menu, guide, entry)) > 1 or (world and ("背包" in row or assignments == "委托")):
        result.issues.append("conflicting_anchors")
    elif menu:
        result.scene = "PHONE"
        await _phone(reader, brief)
    elif world:
        result.scene = "WORLD"
        result.facts["area"] = area
        if not brief:
            await _world(reader)
    elif daily:
        await daily_training(reader, brief)
    elif entry and (
        await reader.text("settings", (1780, 265, 1880, 317)) == "设置"
        or await reader.text("settings_retry", (1780, 265, 1880, 317), scale=3, invert=True)
        == "设置"
    ):
        result.scene = "ENTRY"
        result.elements.append(dict(id="enter", label="点击进入", box_client=prompt[0].box_client))
    elif (
        not (entry or guide)
        and await reader.text("update_check", UPDATE_CHECK) == "正在检查数据更新"
    ):
        result.scene = "LOADING"
        result.facts["loading_text"] = "正在检查数据更新"
    elif _loading(result.frame):
        result.scene = "LOADING"
        reader.note("layout", method="dark_sides_three_panels_text_band")
    elif (
        has_spinner(result.frame)
        and await reader.text("dim_guide", GUIDE, threshold=40) == "星际和平指南"
        and await reader.text("dim_tab", DAILY, threshold=40) == "每日实训"
    ):
        loading_guide(reader)
    elif not (
        await party_panel(reader, brief)
        or await battle_panel(reader, brief)
        or await progress_panel(reader, brief)
        or await additional_panel(reader, brief)
    ):
        result.issues.append("unsupported_guide_tab" if guide else "insufficient_anchors")
    if not brief and reader.guide is not None:
        await navigation(reader)
