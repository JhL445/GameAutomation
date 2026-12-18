"""Optional training-based guide navigation and read-only equipment pages."""

import re

from .starrail_panels import _element


def character_name(header, isolated):
    """Reconcile a known star/glyph confusion only when a second read agrees."""
    a, b = (raw.lstrip("/").replace("*", "★") for raw in (header, isolated))
    if a and a == b:
        return a
    if {a, b} == {"星神女阿哈", "星神★阿哈"}:
        return "星神★阿哈"
    return None


async def navigation(reader):
    from .guide_model import TABS, tab_icon

    result = reader.result
    p, f = result.frame.pixels, result.facts
    key = f.get("tab") if result.scene == "NAMELESS_HONOR" else result.scene
    if key in ("GUIDE_CATEGORIES", "ECHO_LIST"):
        key = "BUILD_PLAN"  # Shared daily tab on all Survival Index pages.
    if key not in TABS:
        return
    name, label, box = TABS[key]
    match = reader.guide.match("tab", tab_icon(p, box))
    if match == name:
        _element(result, name, label, box)
    reader.note("tab_icon", method="guide_knn", roi_client=box, match=match)
    if result.scene == "BUILD_PLAN":
        for control, text, rect in (
            ("inspect", "查看", (1463, 406, 1614, 468)),
            ("cavern", "进入", (1492, 553, 1625, 619)),
        ):
            if (await reader.text(control, rect)).strip("》>") == text:
                _element(result, control, text, rect)
    elif key == "DAILY_TRAINING":
        for i, t in enumerate(f.get("tasks", [])):
            if t.get("button") == "领取" and t.get("status_box_client"):
                _element(result, f"claim_task_{i}", "领取", t["status_box_client"])
        for value in f.get("milestones_claimable", []):
            x = (637, 881, 1125, 1369, 1612)[value // 100 - 1]
            _element(result, f"milestone_{value}", "活跃度奖励", (x - 16, 295, x + 16, 329))
    elif key in ("任务", "奖励"):
        for x, k in ((871, "rewards_badge"), (965, "missions_badge")):
            roi = p[24:59, x : x + 38, :3].astype("int16")
            f[k] = bool((roi[:, :, 2] - roi[:, :, 1] > 100).sum() > 130)
        x = 1346 if key == "奖励" else 1560
        roi = p[893:933, x : x + 145, :3].astype("int16")
        f["claim_active"] = bool(f["claim_all"] and (roi[:, :, 2] - roi[:, :, 0] > 90).mean() > 0.6)


async def interruption(reader):
    result = reader.result
    title = await reader.text("notice", (876, 377, 1045, 457))
    if title in ("提示", "网络异常", "背包已满"):
        message = await reader.text("login_network", (526, 465, 1398, 527))
        code = await reader.text("login_code", (806, 515, 1106, 579))
        confirm = (946, 643, 1040, 699)
        if (
            message == "登录异常:请检查网络状态,关闭网络代理,在良好网络下重新连接。"
            and re.fullmatch(r"错误代码:1001[_一]0", code)
            and await reader.text("login_ack", confirm) == "确认"
        ):
            result.scene = "LOGIN_NETWORK_ERROR"
            result.facts["error_code"] = "1001_0"
            result.facts["network_verified"] = True
            _element(result, "network_ack", "确认", confirm)
            return True
        body = message + code + await reader.text("notice_detail", (510, 442, 1410, 604))
        if re.search(
            r"遗器(?:背包|数量|持有数量|空间)?(?:已满|已达(?:到)?(?:持有)?上限|空间不足)", body
        ):
            result.scene = "RELIC_BAG_FULL"
            return True
        if re.search(
            r"网络(?:连接)?(?:已断开|中断|异常|超时)|与服务器的连接已断开|与服务器断开连接", body
        ):
            result.scene = "NETWORK_ERROR"
            result.facts["network_verified"] = True
            if (
                "与服务器断开连接" in body
                and "请重新登录" in body
                and await reader.text("disconnect_ack", confirm) == "确认"
            ):
                _element(result, "network_ack", "确认", confirm)
            return True
        result.issues.append("unhandled_modal")
        return True
    return False


async def additional_panel(reader, brief):
    result = reader.result
    close = (853, 752, 1075, 828)
    if (
        await reader.text("reward_hint", close) == "点击空白处关闭"
        and await reader.text("reward_title", (875, 138, 1057, 204), scale=3, invert=True)
        == "获得物品"
    ):
        result.scene = "REWARDS"
        _element(result, "dismiss", "点击空白处关闭", close)
        return True
    if reader.guide is None or brief:
        return False
    from .guide_model import SLOTS, STATS

    p, f = result.frame.pixels, result.facts
    title = await reader.text("equipped_header", (94, 28, 301, 105))
    if title == "遗器信息":
        # Only the six-piece carousel. Never expose mark/lock controls here.
        selected = [
            i
            for i, x in enumerate((909, 929, 949, 970, 990, 1010))
            if (p[990:1006, x - 6 : x + 7, 1] > 216).sum() > 100
        ]
        if len(selected) != 1:
            return False
        index = selected[0]
        slot = await reader.text("slot", (759, 437, 862, 477))
        if slot != SLOTS[index]:
            slot = await reader.text("slot_bright", (759, 437, 862, 477), scale=3, invert=True)
        if slot != SLOTS[index]:
            return False
        result.scene = "EQUIPPED_RELIC"
        f.update(reader.guide.equipped(p))
        f.update(
            name=await reader.text("name", (745, 288, 1063, 360)), slot=slot, position=index + 1
        )
        if not f["name"] or None in [f["level"], f["main"], *f["substats"], *f["hits"]]:
            result.issues.append("incomplete_equipped_relic")
        if index < 5 and (p[490:589, 1567:1635, 1] > 217).sum() > 100:
            _element(result, "next_equipped", "下一件已装备遗器", (1567, 490, 1635, 589))
        return True
    title = await reader.text("character_header", (90, 23, 457, 112), scale=3, invert=True)
    match = re.fullmatch(r"智能装配([\u4e00-\u9fff]{2,6})/(.+)", title)
    if (
        not match
        or await reader.text("my_relics", (431, 230, 660, 312)) != "我的遗器"
        or await reader.text("current_relics", (785, 223, 1204, 298)) != "当前搭配遗器"
    ):
        return False
    result.scene = "CHARACTER"
    raw = await reader.text("effective_count", (1000, 450, 1397, 502))
    total = re.match(r"总有效副属性(\d{1,2})", raw)
    # Cross-check two crops before matching against the separate guide page.
    second = await reader.text(
        "character_name", (191, 58, 418, 107), scale=3, invert=True, threshold=160
    )
    target = character_name(match[2], second)
    reader.note("recognized_name", method="two_name_crops", raw=[match[2], second], resolved=target)
    if match[2].replace("*", "★") != second.lstrip("/").replace("*", "★"):
        f["target_candidates"] = [match[2], second]
    if not target:
        result.issues.append("inconsistent_character_name")
        target = match[2].replace("*", "★")
    f.update(
        target=target,
        path=match[1],
        stats=reader.guide.panel(p),
        effective_substats=int(total[1]) if total else None,
    )
    if len(f["stats"]) != len(STATS) or not total:
        result.issues.append("incomplete_character")
    _element(result, "first_equipped", "头部", (800, 316, 908, 419))
    return True
