"""Read the selected build and Nameless Honor counters. No game policy here."""

import re

from .menu_ocr import menu


def _ratio(raw, limit="target"):
    match = re.fullmatch(r"(\d{1,5})/([1-9]\d{0,4})", raw)
    if match:
        return {"current": int(match[1]), limit: int(match[2])}


async def _build(reader, brief):
    if await reader.text("recommendation", (777, 459, 1116, 514)) != "隧洞遗器推荐":
        return False
    result = reader.result
    result.scene = "BUILD_PLAN"
    f = result.facts
    name = await reader.text("target", (292, 338, 584, 398))
    f["target"] = name.replace("*", "★") if name else None
    if brief:
        return True
    if await reader.text("level_traces", (708, 335, 1154, 418)) == "已完成等级、行迹的提升":
        f["level_traces_complete"] = True
    grade = await reader.text("relic_grade", (710, 407, 1146, 462))
    match = re.search(r"遗器评级\W*([SABCD])\W*有效副属性数", grade)
    if match:
        f["relic_grade"] = match[1]
    effective = await reader.text("effective", (1087, 404, 1165, 468), scale=3, invert=True)
    count = re.fullmatch(r"\(?([0-9]{1,2})", effective)
    if count:
        f["effective_substats"] = int(count[1])
    lines = menu(reader)
    if lines:
        # Cross-check the guide's badge against the entire labelled row.
        row = lines.read("build.effective_row", (914, 418, 1144, 456), pad=0, min_score=0.93)
        badge = lines.read("build.badge", (1100, 421, 1136, 451), pad=0, min_score=0.96)
        if re.fullmatch(r"[0-9]{1,2}", badge) and row == "有效副属性数" + badge:
            if count and int(count[1]) != int(badge):
                result.issues.append("conflicting_effective_count")
                f.pop("effective_substats", None)
            else:
                f["effective_substats"] = int(badge)
        if f["target"] == "星神女阿哈":
            clean = lines.read("build.target", (289, 334, 586, 397), pad=0, min_score=0.95)
            if clean.replace("*", "★") == "星神★阿哈":
                f["target"] = "星神★阿哈"
    reserve = await reader.text("reserve", (1328, 33, 1429, 97))
    if not reserve.isdecimal():
        reserve = await reader.text("reserve_large", (1332, 40, 1422, 93), scale=3, invert=True)
    if not reserve.isdecimal():
        from .starrail_battle import _english

        reserve = await _english(reader, "reserve_en", (1332, 40, 1422, 93))
    power = _ratio(await reader.text("power", (1460, 37, 1583, 94)), "cap")
    if not power:
        from .starrail_battle import _english

        power = _ratio(await _english(reader, "power_en", (1460, 37, 1583, 94)), "cap")
    if power and reserve.isdecimal():
        f["power"] = dict(power, reserve=int(reserve))
    f["immersifiers"] = _ratio(await reader.text("immersifiers", (1665, 35, 1752, 97)), "cap")
    if await reader.text("double", (1593, 493, 1672, 556), threshold=140, invert=True) == "双倍":
        f["cavern_double"] = True
    if not all(
        f.get(k) is not None
        for k in ("target", "power", "immersifiers", "relic_grade", "effective_substats")
    ):
        result.issues.append("incomplete_build_plan")
    return True


async def _honor(reader, tab, brief):
    result = reader.result
    result.scene = "NAMELESS_HONOR"
    f = result.facts
    f["tab"] = tab
    if brief:
        return True
    if reader.model is not None:
        mask = result.frame.pixels[218:286, 201:294, 1] > 180
        f["level"] = reader.model.read_digits(mask)
        reader.note("honor_level", method="digit_centroids", roi_client=(201, 218, 294, 286))
    if not f.get("level"):
        level = await reader.text("level", (179, 174, 316, 312), scale=3, invert=True)
        f["level"] = int(level) if re.fullmatch(r"\d{1,3}", level) else None
    xp_label = await reader.text("xp", (1420, 200, 1587, 260))
    lines = menu(reader)
    if lines:
        rank = lines.line("honor.level", (200, 213, 296, 291), score=0.95)
        if not f.get("level") and re.fullmatch(r"[1-9]\d{0,2}", rank):
            f["level"] = int(rank)
        xp = lines.line("honor.xp", (1431, 212, 1580, 258), score=0.94)
        if not _ratio(xp_label) and (_ratio(xp) or xp == "已满级"):
            xp_label = xp
    f["xp"] = _ratio(xp_label)
    # A weekly cap and a full XP bar are not proof of the seasonal level cap.
    if xp_label == "已满级" and f.get("level"):
        if await reader.text("xp_cap", (1418, 195, 1594, 264), scale=3) == xp_label:
            f["pass_max"] = True
    if not f["xp"] and not f.get("pass_max"):
        from .starrail_battle import _english

        f["xp"] = _ratio(await _english(reader, "xp_en", (1450, 211, 1592, 259), 3))
    week = await reader.text("week", (1262, 260, 1590, 312))
    f["weekly_xp"] = _ratio(week.removeprefix("本周经验上限"))
    if lines:
        value = lines.line("honor.week", (1302, 263, 1580, 303), ("light", 108), score=0.94)
        if value.startswith("本周经验上限"):
            f["weekly_xp"] = f["weekly_xp"] or _ratio(value.removeprefix("本周经验上限"))
    if not f["weekly_xp"]:
        week = await reader.text(
            "week_bright", (1262, 260, 1590, 312), scale=3, invert=True, threshold=95
        )
        f["weekly_xp"] = _ratio(week.removeprefix("本周经验上限"))
    if not f.get("pass_max") and not all(f.get(k) for k in ("level", "xp", "weekly_xp")):
        result.issues.append("incomplete_honor")
    if tab == "任务":
        task = await reader.text("week_task", (451, 366, 865, 420))
        if re.match(r"累计消耗\d+点开拓力", task):
            value = await reader.text("spent_week", (455, 416, 685, 467), scale=3, invert=True)
            f["spent_week"] = _ratio(value)
    box = (1554, 881, 1742, 950) if tab == "任务" else (1331, 882, 1525, 946)
    button = await reader.text("claim", box)
    if lines:
        region = (1631, 890, 1731, 940) if tab == "任务" else (1376, 887, 1496, 939)
        label = lines.line("honor.claim", region, ("dark", 131), score=0.95)
        if not button and label == "一键领取":
            button = label
    # Only report the visible label. An empty area cannot prove previous receipt.
    f["claim_all"] = button.endswith("一键领取")
    if f["claim_all"]:
        result.elements.append(dict(id="claim_all", label="一键领取", box_client=box))
    return True


async def progress_panel(reader, brief):
    title = await reader.text("guide_header", (94, 22, 291, 107))
    if title != "星际和平指南生存索引" and title not in ("无名勋礼奖励", "无名勋礼任务"):
        # A streaming page may split the title differently. Require both lines.
        if (
            await reader.text("index_tab", (94, 64, 225, 99), scale=3, invert=True) == "生存索引"
            and await reader.text("index_header", (94, 25, 255, 67), scale=3, invert=True)
            == "星际和平指南"
        ):
            title = "星际和平指南生存索引"
    if title == "星际和平指南生存索引":
        built = await _build(reader, brief)
        if brief or reader.guide is None:
            return built
        from .starrail_weekly import guide_categories

        return await guide_categories(reader)
    if title in ("无名勋礼奖励", "无名勋礼任务"):
        return await _honor(reader, title[-2:], brief)
    return False
