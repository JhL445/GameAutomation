"""Optional training-based guide navigation and read-only equipment pages."""

import re

from .starrail_panels import _element
from .menu_ocr import menu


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
    lines = menu(reader)
    if lines:
        # The download retry dialog is taller than the login-code notice.
        # Require both labelled buttons and the retry question, never a generic OK.
        if (
            lines.line("download.title", (820, 320, 1100, 378), ("dark", 110), score=0.94)
            == "错误提示"
            and lines.line(
                "download.body", (550, 459, 1370, 553), ("dark", 110), score=0.94
            ).rstrip("。?？")
            in ("资源下载失败,是否重新尝试", "资源下载失败,是否重试")
            and lines.line("download.detail", (716, 711, 852, 755), ("dark", 110), score=0.94)
            == "查看详情"
            and lines.line("download.confirm", (1158, 710, 1227, 755), ("dark", 110), score=0.94)
            == "确认"
        ):
            result.scene = "LOGIN_NETWORK_ERROR"
            result.facts.update(network_verified=True, resource_retry=True)
            _element(result, "network_ack", "确认", lines.box("download.confirm"))
            return True
        header = lines.line("notice", (870, 384, 1040, 452), ("dark", 110), score=0.94)
        if header in ("提示", "网络异常", "背包已满"):
            title = header
    if title in ("提示", "网络异常", "背包已满"):
        message = await reader.text("login_network", (526, 465, 1398, 527))
        code = await reader.text("login_code", (806, 515, 1106, 579))
        confirm = (946, 643, 1040, 699)

        async def confirmed(name):
            ack = await reader.text(name, confirm)
            if not lines:
                return ack == "确认"
            choice = lines.line("notice.confirm", (940, 644, 1040, 699), ("dark", 114))
            return (ack or choice) == "确认" and choice in ("", "确认")

        if lines:
            body_text = lines.line("notice.message", (526, 457, 1398, 547), ("dark", 110))
            if "登录异常" in body_text or "断开连接" in body_text or not message:
                message = body_text or message
            if "登录异常" in message:
                number = lines.line("notice.code", (797, 523, 1112, 572), ("dark", 110))
                if number.startswith("错误代码"):
                    code = number
        network_code = re.search(r"错误代码[:：]?([0-9]+(?:[_一][0-9]+)?)", code)
        if (
            re.search(r"登录异常|登录失败|网络异常|网络连接失败", message)
            and re.search(r"检查网络|重新连接|重试|重新登录", message)
            and not re.search(r"购买|消耗|删除|支付|注销|充值|扣除", message)
            and await confirmed("login_ack")
        ):
            result.scene = "LOGIN_NETWORK_ERROR"
            if network_code:
                result.facts["error_code"] = network_code[1].replace("一", "_")
            result.facts["login_transport"] = True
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
                and await confirmed("disconnect_ack")
            ):
                result.facts["reauth_prompt"] = True
                _element(result, "network_ack", "确认", confirm)
            return True
        result.issues.append("unhandled_modal")
        return True
    return False


async def additional_panel(reader, brief):
    result = reader.result
    close = (853, 752, 1075, 828)
    lines = menu(reader)
    hint = lines.line("reward.hint", (849, 766, 1070, 819)) if lines else ""
    if hint not in ("点击空白处关闭", "确认", "确定"):
        hint = await reader.text("reward_hint", close)
    title = ""
    if hint in ("点击空白处关闭", "确认", "确定"):
        title = lines.line("reward.title", (878, 154, 1045, 195), ("light", 155)) if lines else ""
        if title != "获得物品":
            title = await reader.text("reward_title", (875, 138, 1057, 204), scale=3, invert=True)
    if title == "获得物品":
        result.scene = "REWARDS"
        _element(result, "dismiss", hint, close)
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
    if not second and lines:
        second = lines.read("guide.isolated_name", (191, 58, 418, 107), min_score=0.92)
    target = character_name(match[2], second)
    # A thresholded isolated read can include the slash and lose the end of
    # the name. Retry without binarization. Require agreement with the full
    # header, never fuzzy matching a partial string against the user's target.
    if not target:
        retry = await reader.text("character_name_plain", (199, 58, 430, 103), scale=2, invert=True)
        target = character_name(match[2], retry)
        reader.note(
            "recognized_name",
            method="plain_name_retry",
            raw=[match[2], second, retry],
            resolved=target,
        )
    else:
        reader.note(
            "recognized_name", method="two_name_crops", raw=[match[2], second], resolved=target
        )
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
    lines = menu(reader)
    if lines and len(f["stats"]) != len(STATS):
        # Anchor each value to the right-aligned column and its own baseline.
        # Percentages must include the decimal and percent sign.
        for i, key in enumerate(STATS):
            y = 562 + i * 41
            name = "character." + key
            value = lines.line(name, (1410, y - 17, 1565, y + 17), ("dark", 154), score=0.97)
            percent = key.endswith("_pct")
            if not re.fullmatch(r"[0-9]{1,4}\.[0-9]%" if percent else r"[1-9][0-9]{0,4}", value):
                continue
            left, top, right, bottom = lines.box(name)
            if abs(right - 1551) > 5 or abs((top + bottom) / 2 - y) > 5 or right <= left:
                continue
            number = float(value[:-1]) if percent else int(value)
            if key in f["stats"] and f["stats"][key] != number:
                result.issues.append("character_stat_conflict")
            else:
                f["stats"][key] = number
    if len(f["stats"]) != len(STATS) or not total:
        result.issues.append("incomplete_character")
    _element(result, "first_equipped", "头部", (800, 316, 908, 419))
    return True
