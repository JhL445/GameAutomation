"""Read stage and result panels. A balance or cost is not a payment authorization."""

from __future__ import annotations

import re

from ext_intf.launch import LaunchError


async def _power(reader):
    p = await reader.text("power", (1635, 36, 1749, 96), threshold=140, invert=True)
    r = await reader.text("reserve", (1460, 37, 1583, 94))
    if not r.isdecimal():
        r = await reader.text("reserve_large", (1460, 37, 1583, 94), scale=3, invert=True)
    if not r.isdecimal():
        r = await _english(reader, "reserve_en", (1460, 37, 1583, 94))
    match = re.fullmatch(r"(\d{1,4})/(\d{1,4})", p)
    if not match:
        p = await _english(reader, "power_en", (1635, 36, 1749, 96))
        match = re.fullmatch(r"(\d{1,4})/(\d{1,4})", p)
    if not match:
        box = (1638, 45, 1750, 88)
        first = await _english(reader, "power_tight", box)
        second = await reader.text(
            "power_tight_bw", box, language="en-US", scale=3, threshold=157, invert=True
        )
        if first == second:
            match = re.fullmatch(r"(\d{1,4})/(\d{1,4})", first)
    if reader.result.frame.pixels.shape[:2] == (1080, 1920):
        from .menu_ocr import for_image

        lines = for_image(reader.result.frame.pixels)
        if lines.model:
            box = (1638, 45, 1750, 88)
            numeral = lines.read("power_fraction", box, pad=4, min_score=0.90)
            if re.fullmatch(r"\d{1,4}/\d{1,4}", numeral) and (not match or numeral != match[0]):
                # A 4 can look like a 6 at this size. Require a second reader
                # with the icon and the plus button excluded from the crop.
                confirm = await reader.text(
                    "power_confirmation", box, language="en-US", scale=3, threshold=157, invert=True
                )
                match = (
                    re.fullmatch(r"(\d{1,4})/(\d{1,4})", numeral) if confirm == numeral else None
                )
    if match and r.isdecimal():
        return dict(current=int(match[1]), cap=int(match[2]), reserve=int(r))
    reader.result.issues.append("power_unreadable")


async def _english(reader, name, rect, scale=3):
    try:
        return await reader.text(name, rect, language="en-US", scale=scale, invert=True)
    except LaunchError as err:
        if err.code != "OCR_UNAVAILABLE":
            raise
        reader.note(name, method="Windows.Media.Ocr", unavailable="en-US")
        return ""


def _double(facts, text):
    match = re.search(r"双倍奖励.*?(\d{1,3})/(\d{1,3})$", text)
    if match and int(match[1]) <= int(match[2]):
        facts.update(double_remaining=int(match[1]), double_total=int(match[2]))


def payment_strip(reader):
    matches = [_strip_at(reader, t) for t in (150, 125, 105)]
    readings = [m for m in matches if m]
    if readings and all(m == readings[0] for m in readings):
        return readings[0]


def _strip_at(reader, threshold):
    """Require exactly the visible power/reserve icons and all their numeric labels."""
    from .guide_model import glyphs
    from .relic_model import _runs

    p = reader.result.frame.pixels[901:932, 1220:1870, :3].astype("int16")
    mask = p[:, :, 1] > threshold
    result = {}
    groups = list(_runs(mask))
    while groups:
        a, b = groups.pop(0)
        if not 27 <= b - a <= 32:
            return
        blue, green, red = p[:, a:b].transpose(2, 0, 1)
        cyan = ((blue - red > 40) & (green > 135)).mean()
        purple = ((blue - green > 30) & (red > 120)).mean()
        if cyan > 0.43 and purple < 0.06:
            source = "后备开拓力"
        elif 0.18 < cyan < 0.34 and purple > 0.25:
            source = "开拓力"
        else:
            return
        end = b
        while groups and groups[0][1] - groups[0][0] < 13:
            x, end = groups.pop(0)
        if source in result or end == b or end - b > 50:
            return
        digits = mask[:, b:end]
        guesses = {reader.model.read_digits(digits)}
        for key in ("digit", "panel"):
            value = reader.guide.number(key, glyphs(digits))
            if value and value.isdecimal():
                guesses.add(int(value))
        guesses.discard(None)
        if len(guesses) != 1:
            return
        result[source] = guesses.pop()
    return result or None


def _run_buttons(reader, runs, y):
    """Cross-check the count with the slider thumb and the enabled +/- glyphs."""
    image = reader.result.frame.pixels
    # The 1..6 track has two vertical positions depending on the payment row.
    x = 1345 + round((runs - 1) * 412 / 5)
    ring = image[y - 14 : y + 14, x - 15 : x + 15, :3]
    b, g, r = (ring[:, :, i] for i in range(3))
    orange = (r > 205) & (g > 100) & (g < 200) & (b < 110)
    if orange.sum() < 100 or (ring[10:18, 11:19].min(axis=2) > 207).mean() < 0.8:
        return
    reader.note("runs_track", method="count_and_thumb", roi_client=(1329, y - 15, 1773, y + 15))
    for key, label, mid in (("runs_more", "增加次数", 1840), ("runs_less", "减少次数", 1250)):
        if (key == "runs_more" and runs == 6) or (key == "runs_less" and runs == 1):
            continue
        patch = image[y - 10 : y + 10, mid - 15 : mid + 15, :3]
        light = patch.min(axis=2) > 185
        dark = patch.max(axis=2) < 100
        # An inactive control has a hollow background, even when the text is visible.
        horizontal = dark[8:12, 9:21].mean()
        vertical = dark[4:16, 13:17].mean()
        if light.mean() < 0.63 or horizontal < 0.35:
            continue
        if (key == "runs_more" and vertical < 0.35) or (key == "runs_less" and vertical > 0.32):
            continue
        reader.result.elements.append(
            {
                "id": key,
                "label": label,
                "box_client": (mid - 21, y - 10, mid + 21, y + 10),
            }
        )


async def _stage(reader, brief, origin="侵蚀隧洞"):
    title = await reader.text("stage", (1198, 100, 1773, 174), threshold=140, invert=True)
    if not title.endswith(origin):
        return False
    result = reader.result
    result.scene = "STAGE"
    facts = result.facts
    if origin == "历战余响":
        title = re.sub(r"[!！.·](?=历战余响$)", "·", title)
    facts.update(stage=title.replace(".", "·"), origin=origin)
    if brief:
        return True
    facts["power"] = await _power(reader)
    if origin == "历战余响":
        from .starrail_weekly import remaining

        facts["remaining"] = remaining(await reader.text("echo_remaining", (1190, 640, 1815, 892)))
    if await reader.text("challenge", (1551, 941, 1735, 1016)) == "挑战":
        result.elements.append(
            dict(id="challenge", label="挑战", box_client=(1551, 941, 1735, 1016))
        )
    level = await reader.text("difficulty", (1200, 155, 1347, 224))
    if re.fullmatch("难度[IVX]+", level):
        facts["difficulty"] = level[2:]
    times = await reader.text("runs", (1440, 844, 1630, 883))
    if not re.fullmatch("挑战次数[1-6]", times):
        times = await reader.text("runs_retry", (1390, 839, 1620, 883))
    shifted = not re.fullmatch("挑战次数[1-6]", times) and origin == "侵蚀隧洞"
    if shifted:
        times = await reader.text("runs_shifted", (1440, 801, 1630, 840))
        if not re.fullmatch("挑战次数[1-6]", times):
            times = await reader.text("runs_shifted_retry", (1450, 789, 1640, 839))
    if re.fullmatch("挑战次数[1-6]", times):
        facts["runs"] = int(times[-1])
        if origin == "侵蚀隧洞":
            _run_buttons(reader, facts["runs"], 845 if shifted else 888)
    else:
        result.issues.append("runs_unreadable")
    rect = (1332, 696, 1800, 749) if shifted else (1350, 736, 1800, 793)
    _double(facts, await reader.text("double", rect))
    rect = (1360, 941, 1440, 1017)
    cost = await reader.text("cost", rect)
    if not re.fullmatch(r"[x×]\d{1,3}", cost):
        cost = await _english(reader, "cost_en", rect)
    if not re.fullmatch(r"[x×]\d{1,3}", cost):
        cost = await reader.text("cost_wide", (1359, 954, 1460, 1009), scale=3)
    if re.fullmatch(r"[x×]\d{1,3}", cost):
        facts["cost"] = int(cost[1:])
        if (
            origin == "历战余响"
            and facts.get("remaining") == 1
            and facts["cost"] == 30
            and "runs_unreadable" in result.issues
            and any(e["id"] == "challenge" for e in result.elements)
        ):
            # With the final weekly claim the count selector disappears.
            facts["runs"] = 1
            result.issues.remove("runs_unreadable")
    else:
        result.issues.append("cost_unreadable")
    if (
        shifted or origin == "历战余响" and facts["power"] and facts["power"]["current"] < 30
    ) and facts["power"]:
        facts["quick_refill"] = (
            await reader.text("quick_refill", (1617, 749, 1813, 799)) == "快捷补充开拓力"
        )
        if reader.guide is not None and reader.model is not None:
            facts["payment"] = payment_strip(reader)
            if facts["payment"] and "后备开拓力" in facts["payment"]:
                facts["reserve_cost"] = facts["payment"]["后备开拓力"]
            else:
                # A fuel allowance requires an explicit, complete item-only breakdown.
                strip = await reader.text("fuel_strip", (1214, 867, 1818, 937))
                m = re.fullmatch(
                    r"开拓力[x×](\d{1,3})后备开拓力[x×](\d{1,3})燃料[x×]1\(持有(\d{1,4})\)", strip
                )
                if m and facts["quick_refill"] and int(m[3]) > 0:
                    facts["power"]["fuel"] = int(m[3])
                    facts.update(fuel_verified=True, payment={"燃料": 1})
                    for k, value in zip(("开拓力", "后备开拓力"), m.groups()[:2]):
                        if int(value):
                            facts["payment"][k] = int(value)
                    facts["reserve_cost"] = facts["payment"].get("后备开拓力")
                else:
                    result.issues.append("unknown_refill_source")
            return True
        # An amount is only labelled reserve when the cyan reserve icon is visible.
        both = bool(facts["power"]["current"])
        # The game centers the pair of icons together with both numbers.
        short = both and facts["power"]["current"] < 10
        x = (1564 if short else 1571) if both else 1533
        icon = result.frame.pixels[902:931, x - 14 : x + 15, :3].astype("int16")
        cyan = (icon[:, :, 0] - icon[:, :, 2] > 40) & (icon[:, :, 1] > 135)
        rect = (1587, 898, 1652, 936) if both else (1482, 884, 1642, 946)
        if short:
            rect = (1583, 895, 1645, 939)
        amount = await _english(reader, "reserve_cost", rect, 4)
        if cyan.mean() > 0.15 and re.fullmatch(r"\d{1,3}", amount):
            facts["reserve_cost"] = int(amount)
        else:
            result.issues.append("unknown_refill_source")
    return True


def _drops(reader, dy=0):
    result = reader.result
    # The scrollable payout grid starts 9px higher than the short one.
    # Require the thumb at the top and the first card's bottom gold border.
    px = result.frame.pixels
    y0 = 358 + dy
    thumb = px[y0 - 14 : y0 + 1, 1382:1387, :3]
    first = px[y0 - 9 : y0 - 9 + 108, 547:652, :3].astype("int16")
    warmth = first[:, :, 2] - first[:, :, 0]
    top_thumb = (thumb.min(axis=2) > 165).mean()
    # A short or antialiased thumb may not fill the probe. Accept that layout
    # only when the independently sampled first gold card agrees as well.
    if top_thumb > 0.85 or (
        top_thumb > 0.70 and warmth[73:81, 3:9].mean() >= 58 and warmth[103:106].mean() >= 22
    ):
        dy -= 9
    marks = []
    for i in range(14):
        x, y = 547 + 120 * (i % 7), 358 + dy + 120 * (i // 7)
        tile = result.frame.pixels[y : y + 108, x : x + 105, :3].astype("int16")
        warmth = tile[:, :, 2] - tile[:, :, 0]
        if warmth[73:81, 3:9].mean() < 58 or warmth[103:106].mean() < 22:
            break
        stamp = tile[44:73, 70:99]
        red = (stamp[:, :, 2] - stamp[:, :, 0] > 110).sum()
        white = (stamp.min(axis=2) > 228).sum()
        dark = (stamp.max(axis=2) < 90).sum()
        if white > 240 and red > 110:
            marks.append("discard")
        elif white > 280 and dark > 180:
            marks.append("lock")
        elif white < 100:
            marks.append("none")
        else:
            result.issues.append("unknown_mark")
            return
    if not marks or len(marks) == 14:
        result.issues.append("incomplete_drop_grid")
        return
    result.facts.update(
        gold_drops=len(marks),
        marks=marks,
        discard_count=marks.count("discard"),
        lock_count=marks.count("lock"),
    )
    result.elements.append(
        dict(id="first_drop", label="首件五星掉落", box_client=(548, 358 + dy, 650, 450 + dy))
    )
    reader.note(
        "drop_grid", method="gold_borders_and_markers", roi_client=(547, 358 + dy, 1372, 586 + dy)
    )


async def battle_panel(reader, brief):
    header = await reader.text("stage_header", (94, 22, 291, 107))
    if header in ("侵蚀隧洞", "历战余响"):
        return await _stage(reader, brief, header)
    # With no double-drop banner the entire reward block is 47 px lower.
    # Both labels must agree on the same layout before computing any hit boxes.
    for dy in (0, 47):
        if (
            await reader.text(f"result_{dy}", (771, 145 + dy, 1166, 253 + dy)) == "挑战成功"
            and await reader.text(f"rewards_title_{dy}", (858, 293 + dy, 1106, 354 + dy))
            == "成功奖励"
        ):
            break
    else:
        return False
    result = reader.result
    result.scene = "BATTLE_RESULT"
    result.facts["success"] = True
    if brief:
        return True
    result.facts["power"] = await _power(reader)
    time = await reader.text("elapsed", (819, 246 + dy, 1111, 297 + dy))
    match = re.fullmatch(r"战斗耗时(\d+)分钟([0-5]\d)秒", time)
    if match:
        result.facts["battle_seconds"] = 60 * int(match[1]) + int(match[2])
    for y in (893, 850):
        raw = await reader.text(f"last_runs{y}", (1105, y, 1320, y + 58))
        runs = re.fullmatch(r"上轮挑战波次:([1-6])", raw)
        if runs:
            result.facts["runs"] = int(runs[1])
            break
    text = await reader.text("double", (610, 696, 1355, 756))
    _double(result.facts, text)
    consumed = re.match(r"已消耗(\d+)次", text)
    if consumed:
        result.facts["double_used"] = int(consumed[1])
    # The weekly result has no wave label. Its account-wide reward counter
    # is paired with a 30 power price. A mixed material grid is not a cavern.
    if "runs" not in result.facts:
        weekly = await reader.text("echo_result", (1026, 894, 1385, 940), invert=True)
        m = re.fullmatch(r"本周[「『r]?历战余响[」』]?剩余次数[:：·]([0-2])/3", weekly)
        # At 0/3 the unpriced practice button must never spend a planned run.
        if m:
            left = int(m[1])
            priced = left and await reader.text("echo_price", (1060, 952, 1144, 1002)) in (
                "×30",
                "x30",
            )
            if priced or (
                not left
                and await reader.text("echo_finished", (1111, 953, 1301, 1005)) == "再来一次"
            ):
                result.facts.update(runs=1, echo_after=left)
            if priced and await reader.text("echo_retry", (1170, 950, 1344, 1003)) == "再来一次":
                result.facts["echo_price"] = 30
                result.elements.append(
                    dict(id="repeat_echo", label="再来一次", box_client=(1170, 950, 1344, 1003))
                )
    if "echo_after" in result.facts:
        result.facts["reward_layout"] = "weekly_mixed"
        result.issues.append("incomplete_drop_grid")
    else:
        _drops(reader, dy)
    if await reader.text("exit_stage", (622, 943, 816, 1005)) == "退出关卡":
        result.elements.append(
            dict(id="exit_stage", label="退出关卡", box_client=(622, 943, 816, 1005))
        )
    return True
