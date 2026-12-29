"""Star Rail 1920×1080 zh-CN observations. Labels describe pixels, not click permissions."""

from __future__ import annotations

import re

from ext_intf.launch import LaunchError
from ext_intf.reference import is_scaled
from ..observation import Reader, compact
from ..visual import Region, TextLine
from .menu_ocr import menu as menu_lines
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


async def _login_line(reader, key, rect, search, expected):
    prompt = await reader.lines(key, rect)
    lines = menu_lines(reader)
    if (
        lines
        and lines.line(key, search, ("light", 190), score=0.94) == expected
        and (len(prompt) != 1 or compact(prompt[0].text) != expected)
    ):
        return [TextLine(expected, lines.box(key))]
    return prompt


async def _resumed_entry(reader):
    prompt = await _login_line(
        reader, "entry_resumed", (800, 790, 1130, 875), (837, 786, 1097, 872), "开始游戏"
    )
    if (
        len(prompt) == 1
        and compact(prompt[0].text) == "开始游戏"
        and await reader.text("resumed_settings", (1760, 175, 1900, 230)) == "设置"
        and "星穹列车" in await reader.text("resumed_server", (780, 875, 1140, 946))
    ):
        return prompt
    return []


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
    missing = set(MENU) - found.keys()
    if (
        result.facts.get("menu_layout") == "feedback"
        and missing == {"无名勋礼"}
        and all(
            abs(sum(found[name][::2]) / 2 - (1341 + i * 129.5)) < 48
            and abs(found[name][1] - 645) < 32
            for i, name in enumerate(("短信", "跃迁", "角色", "指南"))
        )
    ):
        result.facts["honor_entry"] = "not_listed"
    elif missing:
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


def party_world_hud(pixels):
    """Bright scenery can wash out the shadows behind the top menu icons.

    The numbered party hotkeys, status, technique and chat keys have their
    own dark backing. Require evidence from all three corners of the HUD.
    """
    import numpy as np

    if (
        not isinstance(pixels, np.ndarray)
        or pixels.ndim != 3
        or pixels.shape[:2] != (1080, 1920)
        or pixels.shape[2] < 3
    ):
        return False

    def key(x, y, dark, low, high):
        tile = pixels[y - 12 : y + 12, x - 12 : x + 12, :3]
        if (tile.max(2) < 60).sum() < dark:
            return False
        b, g, r = tile.transpose(2, 0, 1)
        return low <= ((r > 188) & (g > 157) & (b < 180)).sum() <= high

    return (
        key(90, 976, 295, 78, 165)
        and key(1802, 828, 155, 20, 65)
        and key(1873, 243, 285, 31, 93)
        and sum(key(1873, y, 300, 23, 84) for y in (334, 428, 521, 614)) >= 3
    )


def field_icons(pixels):
    """Independent HUD regions, in the same normalized client space as OCR."""

    def icon(x, y, w, h, light, shadow=0.08):
        rgb = pixels[y : y + h, x : x + w, :3]
        return (rgb.min(axis=2) > 204).mean() >= light and (rgb.max(axis=2) < 90).mean() >= shadow

    return {
        "phone": icon(27, 50, 32, 46, 0.32),
        "guide": icon(1482, 25, 60, 57, 0.21),
        "menu": icon(1580, 29, 39, 39, 0.29),
        "chat": icon(28, 948, 43, 43, 0.24, 0.05),
    }


async def field_scene(reader, brief):
    """Non-combat areas can hide the party/status panel. Map text is optional."""
    out = reader.result
    icons = field_icons(out.frame.pixels)
    if not (icons["chat"] and icons["phone"] and (icons["guide"] or icons["menu"])):
        return False
    text = await reader.text("chat_key", (68, 949, 172, 1004), scale=3, invert=True)
    reader.note("field_icons", method="multi_region_contrast", **icons)
    if text != "Enter":
        # A separate signal for a scoped external re-location, never sufficient alone.
        if all(icons.values()) and not brief:
            out.facts["world_hint"] = "four_hud_icons"
        return False
    out.scene = "WORLD"
    out.facts["world_hud"] = True
    area = await reader.text("field_area", (55, 6, 190, 43), scale=3, invert=True)
    if re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9·]{2,12}", area):
        out.facts["area"] = area
    if not brief:
        await _world(reader)
    return True


async def train_supply(reader):
    """Recognize an already active login benefit, never a store or renewal page."""
    title = await reader.text("supply.title", (849, 43, 1071, 163))
    match = re.fullmatch(r"列车补给剩余:([1-9][0-9]{0,2})天", title)
    if not match:
        return False
    out = reader.result
    out.scene = "TRAIN_SUPPLY"
    out.facts["supply_days"] = int(match[1])
    box = (824, 894, 1104, 969)
    text = await reader.text("supply.today", box)
    verify = await reader.text("supply.verify", (854, 901, 1076, 958), scale=3, invert=True)
    if text == verify == "点击领取今日补给":
        out.elements.append({"id": "supply_today", "box_client": box, "label": text})
    else:
        out.issues.append("supply_prompt_unverified")
    return True


def _signin_grid(lines, result):
    """Read all seven cards in the 3+3+1 layout, not a substring of 已领取."""
    # Geometry only locates candidate text in the normalized image. The live
    # button must have both the complete verb and its light pill background.
    cards = [(x, y, y - 182) for y in (599, 840) for x in (1052, 1217, 1382)]
    cards.append((1585, 840, 442))
    states = []
    for day, (x, y, label_y) in enumerate(cards, 1):
        label = lines.read(
            f"travel.day.{day}", (x - 31, label_y - 11, x + 31, label_y + 11), pad=2, min_score=0.90
        )
        if label != f"第{day}天":
            return
        box = (x - 34, y - 12, x + 34, y + 12)
        state = lines.read(f"travel.status.{day}", box, pad=3, min_score=0.92)
        if state not in ("领取", "已领取", "待签到"):
            return
        bright = (lines.image[y - 12 : y + 12, x - 53 : x + 53, :3].min(axis=2) > 168).mean()
        if (state == "领取" and bright < 0.55) or (state != "领取" and bright > 0.35):
            return
        states.append(state)
    count = states.count("已领取")
    active = states.count("领取")
    if (
        active > 1
        or states != ["已领取"] * count + ["领取"] * active + ["待签到"] * (7 - count - active)
        or not (count or active)
    ):
        return
    if not result.facts.get("activity"):
        # A readable calendar can outlast its title during a transition. Keep
        # evidence for review but never expose an unbound button to control.
        result.facts["unidentified_calendar"] = states
        return
    result.facts.update(signin_cards=states, signin_claimed=count)
    if active:
        x, y, _ = cards[count]
        result.facts.update(signin="claimable", signin_day=count + 1)
        result.elements.append(
            dict(id="signin_today", label="领取", box_client=(x - 34, y - 12, x + 34, y + 12))
        )
    else:
        result.facts.update(signin="claimed", signin_day=count)


def _event_actions(lines, result):
    """Read whole button faces. The caller still has to match the event name."""
    import cv2

    # Locate the light action pills independently of the number of reward days.
    image = lines.image
    mask = cv2.inRange(image[270:1000, 330:1890, :3], (161,) * 3, (255,) * 3)
    candidates = []
    for left, top, width, height, area in cv2.connectedComponentsWithStats(mask)[2][1:]:
        x, y, w, h = int(left) + 330, int(top) + 270, int(width), int(height)
        if not (
            84 <= w <= 440 and 26 <= h <= 78 and 2.4 * h <= w <= 10 * h and area >= w * h * 0.5
        ):
            continue
        box = (x + 4, y + 3, x + w - 4, y + h - 3)
        label = lines.read(f"travel.button.{x}.{y}", box, pad=1, min_score=0.93)
        if label in ("领取", "点击领取", "领取奖励", "一键领取", "签到", "立即签到"):
            candidates.append(dict(id="signin_today", label=label, box_client=box))
    if not candidates:
        return
    if result.facts.get("signin_cards"):
        # The grid and the moving pill can describe the same CTA. Do not
        # accept a second action elsewhere on the page or on a claimed card.
        grid = [e for e in result.elements if e["id"] == "signin_today"]
        if len(grid) == len(candidates) == 1:
            l, t, r, b = grid[0]["box_client"]
            x, y, u, v = candidates[0]["box_client"]
            if x <= (l + r) // 2 <= u and y <= (t + b) // 2 <= v:
                return
        result.facts["signin"] = "unverified"
        result.issues.append("conflicting_signin_buttons")
        return
    result.elements.extend(candidates)
    result.facts["signin"] = "claimable" if len(candidates) == 1 else "unverified"


async def travel_log(reader):
    """A title or notification dot alone never identifies a claimable day."""
    lines = menu_lines(reader)
    if not lines:
        return False
    heading = lines.line("travel.heading", (87, 23, 282, 67), ("light", 172), score=0.93)
    if heading != "旅情事记":
        return False
    result = reader.result
    names = list(lines.candidates("travel.entry", (40, 128, 505, 941), ("light", 184)))
    matches = [
        row
        for key, row in lines.lines.items()
        if key.startswith("travel.entry.") and row.get("accepted") and row.get("text") == "巡星之礼"
    ]
    detail = "巡星之礼" in lines.candidates("travel.gift", (535, 98, 1820, 416), ("light", 178))
    result.scene = "TRAVEL_LOG"
    result.facts.update(
        activity="巡星之礼" if detail else None,
        gift_listed=names.count("巡星之礼") == 1,
        signin="unverified",
    )
    # The right-aligned heading can extend beyond the original search area.
    # Retain complete tab labels, including events unknown to this release.
    for index, y in enumerate(range(252, 960, 96)):
        box = (64, y - 12, 240, y + 12)
        label = lines.read(f"travel.tab.{index}", box, pad=1, min_score=0.90)
        if isinstance(label, str) and label:
            result.elements.append(dict(id="travel_entry", label=label, box_client=box))
    title = lines.read("travel.title", (1340, 164, 1845, 227), pad=3, min_score=0.91)
    if isinstance(title, str) and title:
        result.facts["activity"] = title
        detail = True
    _signin_grid(lines, result)
    if result.facts.get("activity"):
        _event_actions(lines, result)
    if not detail and result.facts["gift_listed"] and len(matches) == 1:
        result.elements.append(
            dict(id="gift_event", label="巡星之礼", box_client=tuple(matches[0]["box"]))
        )
    return True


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
    feedback = row == "背包任务游戏工具问题反馈"
    row_known = row == "编队背包任务游戏工具" or feedback
    menu = row_known and assignments == "委托"
    if not world and not menu and row_known and not assignments:
        from ..navigation_badges import support

        menu = support("starrail", "PHONE", result.frame.pixels) is not None
        if menu:
            reader.note("phone_anchor", method="badge_filtered")
        # _phone still checks the full set of menu labels before any action.
    guide = await reader.text("guide", GUIDE) == "星际和平指南"
    daily = guide and await reader.text("guide_tab", DAILY) == "每日实训"
    prompt = await _login_line(reader, "entry", ENTRY, (879, 994, 1040, 1034), "点击进入")
    entry = len(prompt) == 1 and compact(prompt[0].text) == "点击进入"
    resumed_prompt = await _resumed_entry(reader) if not entry else []
    resumed_entry = bool(resumed_prompt)
    if (
        sum((world, menu, guide, entry)) > 1
        or (resumed_entry and (world or menu or guide or entry))
        or (world and ("背包" in row or assignments == "委托"))
    ):
        result.issues.append("conflicting_anchors")
    elif menu:
        result.scene = "PHONE"
        if feedback:
            result.facts["menu_layout"] = "feedback"
        await _phone(reader, brief)
    elif world or (
        not (guide or entry or resumed_entry or result.issues)
        and party_world_hud(result.frame.pixels)
    ):
        result.scene = "WORLD"
        if area:
            result.facts["area"] = area
        else:
            result.facts["world_hud"] = True
            reader.note("field_icons", method="party_status_chat_technique")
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
    elif resumed_entry:
        result.scene = "ENTRY"
        result.elements.append(
            dict(id="enter", label="开始游戏", box_client=resumed_prompt[0].box_client)
        )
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
        if not guide and not brief and await train_supply(reader):
            return
        if not (brief or guide or entry or result.issues) and await travel_log(reader):
            return
        if not (brief or guide or entry or menu or result.issues) and await field_scene(
            reader, brief
        ):
            return
        result.issues.append("unsupported_guide_tab" if guide else "insufficient_anchors")
    if not brief and reader.guide is not None:
        await navigation(reader)
