"""Second-pass evidence for WuWa CN 3.8 menus, independent of the order of tasks.

Only full, normalized frames from the same validated observation pair reach
these readers. An unknown task/marker remains unknown. No commands live here.
"""

import asyncio
import re
from types import SimpleNamespace

from .field import patch
from .menu_ocr import for_image
from .wuthering_menu import daily_rows, radio, receipt, wave_remaining
from ..visual import WindowsOCR


TICKS = (
    (363, 470, 390, 492),
    (490, 470, 516, 491),
    (616, 470, 644, 491),
    (743, 470, 770, 491),
    (874, 470, 901, 491),
)
CENTERS = (755, 1009, 1264, 1518, 1773)
TASKS = {
    "击败1次海啸级敌人": ("calamity", "1/1"),
    "累计触发3次变奏技能": ("intro", "3/3"),
    "获得任意1个声骸": ("echo", "1/1"),
    "使用任意1个补给品": ("supply", "1/1"),
    "累计释放3次共鸣解放": ("liberation", "3/3"),
    "累计消耗180点结晶波片": ("waveplate", "180/180"),
}
VISIBLE_TASKS = {
    **TASKS,
    "登录游戏": ("login", "1/1"),
    "累计击败15个敌人": ("kills15", "15/15"),
    "成功闪避或逆势回击1次": ("dodge", "1/1"),
}


def _match(im, refs, rect):
    import cv2

    if rect not in refs:
        return False
    current, ref = patch(im, rect), refs[rect]
    return (
        cv2.matchTemplate(current, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.965
        and cv2.absdiff(current, ref).mean() <= 8
    )


def tiers(im, refs, score):
    """Require a contiguous checked prefix and a red AND gold box for each due tier."""
    import cv2

    if type(score) is not int or not 0 <= score <= 160 or not all(r in refs for r in TICKS):
        return None
    claimed, due = 0, []
    for i, (x, rect) in enumerate(zip(CENTERS, TICKS), 1):
        red = cv2.countNonZero(
            cv2.inRange(im[900:942, x + 18 : x + 50, :3], (0, 0, 170), (150, 145, 255))
        )
        gold = cv2.countNonZero(
            cv2.inRange(im[934:988, x - 25 : x + 25, :3], (0, 160, 180), (199, 255, 255))
        )
        checked = _match(im, refs, rect)
        if checked and not due and red < 20 and gold < 100 and i * 20 <= score:
            claimed += 1
        elif not checked and i * 20 <= score and red >= 130 and gold >= 650:
            due.append(i)
        elif checked or i * 20 <= score or red >= 20 or gold >= 100:
            return None
    return claimed, due


def repeat_balance(model, im, multiplier):
    """Ordinary waveplates under 重新挑战, only on a verified successful settlement."""
    if (
        type(multiplier) is not int
        or multiplier not in (1, 2)
        or not model.settlement(im, multiplier)
    ):
        return None
    lines = for_image(im)
    from .human_cues import matches

    if not matches("wuthering", "again", im) and (
        lines.line("success", (799, 271, 1118, 362), ("light", 150)) != "挑战成功"
        or lines.line("exit", (612, 894, 824, 946), ("dark", 120)) != "退出副本"
        or lines.line("again", (1121, 895, 1322, 946), ("dark", 120)) != "重新挑战"
    ):
        return None
    return remaining_plates(im)


def remaining_plates(im):
    """Read red insufficient balances too. A zero reading is meaningful."""
    lines = for_image(im)
    text = lines.line("left", (1110, 971, 1226, 1014), ("light", 157))
    if not re.fullmatch(r"剩余\d{1,3}", text or ""):
        text = lines.read("left_color", (1131, 976, 1222, 1010))
    match = re.fullmatch(r"剩余(0|[1-9]\d{0,2})", text or "")
    if match and int(match[1]) <= 240:
        return int(match[1])


def challenge_screen(im):
    """Read-only end-of-round classification, independent of multiplier badges."""
    from .human_cues import matches

    if matches("wuthering", "offer", im):
        return "OFFER", None
    if matches("wuthering", "leave_dialog", im):
        return "LEAVE_PROMPT", None
    if matches("wuthering", "again", im):
        return "RESULT", remaining_plates(im)
    lines = for_image(im)
    message = lines.line("insufficient", (524, 465, 1400, 520), ("dark", 130))
    shortage = re.fullmatch(
        r"领取奖励需要消耗60点结晶波片[,，]当前拥有(0|[1-9]\d?)点[,，]是否继续[?？]", message or ""
    )
    if (
        shortage
        and int(shortage[1]) < 60
        and lines.line("continue", (1178, 650, 1340, 705), ("light", 160)) == "确认"
    ):
        return "LOW_PLATES", int(shortage[1])


def echo_objective(im, lines):
    """Find a complete task card after scrolling. All three cues must share a row."""
    import numpy as np

    if im.shape[:2] != (1080, 1920):
        return None
    # Use the empty middle strip of the white cards, excluding the selection
    # outline, icons, task titles, buttons and partially visible bottom row.
    strip = im[194:863, 850:1500, :3]
    mask = (strip.min(axis=2) > 155).mean(axis=1) > 0.65
    edges = np.flatnonzero(np.diff(np.r_[0, mask, 0])) + 194
    for i, (y, end) in enumerate(edges.reshape(-1, 2).tolist()):
        if not 112 <= end - y <= 126:
            continue
        if all(
            lines.line(f"echo.{i}.{key}", (x, y + top, r, y + bottom), ("dark", 142)) == goal
            for key, x, top, r, bottom, goal in (
                ("task", 442, 12, 761, 67, "获得任意1个声骸"),
                ("count", 438, 63, 555, 107, "0/1"),
                ("points", 311, 26, 407, 94, "+20"),
            )
        ):
            return y
    return None


def daily_details(im, pages, score, lines):
    """Cross-check the current score against this frame's ticks and red badges."""
    refs = pages.get("tier100_done", (None, None, {}))[2]
    if not _match(im, refs, (138, 61, 202, 78)):
        return {}
    status = tiers(im, refs, score)
    if status is None:
        return {}
    claimed, due = status
    facts = {"claimed_tiers": claimed, "claimable": bool(due), "due": due}
    rows = daily_rows(lines)
    first = rows[0]
    facts["daily_task"] = first
    if score >= 100:
        return facts
    left = wave_remaining(rows)
    if left is not None:
        facts["waveplate_task_remaining"] = left
    kind, target = VISIBLE_TASKS.get(first["title"], (None, None))
    if kind and first["ratio"] == target and first["button"] == "领取":
        facts.update(task_ready=True, ready_task=kind)
        if hasattr(lines, "read") and kind in (
            "calamity",
            "intro",
            "login",
            "kills15",
            "echo",
            "waveplate",
            "liberation",
            "supply",
        ):
            # Some rotations collect several completed objectives in one press.
            # Only count a contiguous prefix with four independent row cues.
            totals = []
            for i in range(4):
                y = 140 * i

                def read(field, x, a, r, b):
                    return lines.read(f"bundle.{i}.{field}", (x, y + a, r, y + b))

                row, ratio = VISIBLE_TASKS.get(read("name", 435, 220, 935, 270), (None, None))
                value = {
                    "calamity": 20,
                    "intro": 10,
                    "liberation": 10,
                    "login": 20,
                    "kills15": 10,
                    "echo": 20,
                    "waveplate": 60,
                    "supply": 20,
                }.get(row)
                if (
                    not value
                    or (not i and row != kind)
                    or read("count", 439, 264, 605, 310) != ratio
                    or (
                        read("points", 315, 232, 407, 304) != f"+{value}"
                        and read("inner", 322, 237, 402, 298) != f"+{value}"
                    )
                    or read("button", 1570, 240, 1810, 292) != "领取"
                ):
                    break
                totals.append((totals[-1] if totals else 0) + value)
            if totals and (len(totals) > 1 or kind in ("calamity", "intro", "login", "kills15")):
                facts["ready_points"] = totals
        # A single press can redeem both finished rows. This is evidence
        # for the score delta only, never a second click target.
        if kind == "waveplate" and bundled_dodge(lines):
            facts["bundled_task"] = "dodge"
        elif (
            kind == "waveplate"
            and hasattr(lines, "read")
            and lines.read("echo.1", (435, 360, 935, 410)) == "获得任意1个声骸"
            and lines.read("echo.2", (439, 404, 605, 450)) == "1/1"
            and lines.read("echo.3", (315, 372, 407, 444)) == "+20"
            and lines.read("echo.4", (1570, 380, 1810, 432)) == "领取"
        ):
            facts["bundled_task"] = "echo"
    elif left and first["button"] == "前往" and rows[-1]["button"] == "前往":
        facts["task_ready"] = False
    return facts


def bundled_dodge(lines):
    return all(
        lines.line("daily.bundle." + key, box, ("dark", 130)) == expected
        for key, box, expected in (
            ("title", (439, 362, 935, 407), "成功闪避或逆势回击1次"),
            ("ratio", (439, 411, 567, 448), "1/1"),
            ("button", (1636, 379, 1736, 433), "领取"),
            ("points", (322, 376, 402, 439), "+10"),
        )
    )


def event_entries(image):
    """Keep other readable titles too: a new calendar may have no familiar suffix."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return []
    found = []
    for name in for_image(image).candidates("events.name", (157, 119, 390, 996), ("light", 186)):
        if re.fullmatch(r"[\u4e00-\u9fff·]{2,12}", name) and name not in found:
            found.append(name)
    return found


def calendar_names(entries):
    """Research leads only. Neither the title nor a badge proves a claim."""
    return [
        s
        for s in entries
        if any(k in s for k in ("签到", "登录", "赠礼", "之礼", "七日", "累登", "登入", "累签"))
    ]


def signin_candidates(image):
    return calendar_names(event_entries(image))


CARD_CENTERS = (
    (1142, 590),
    (1352, 590),
    (1562, 590),
    (1772, 590),
    (1142, 885),
    (1352, 885),
    (1666, 885),
)


def event_calendar(im):
    """The seven-day tab replaces the preview caption with reward cards."""
    lines = for_image(im)
    if lines.read("events.header", (96, 46, 222, 92)) != "推荐活动":
        return None
    labels = []
    for i, (x, y) in enumerate(CARD_CENTERS):
        status = lines.read(f"events.card.{i}", (x - 70, y - 22, x + 70, y + 22))
        labels.append(status if status in {"已领取", "可领取", "待签到"} else None)
    if labels.count(None) <= 2 and labels.count("可领取") <= 1:
        return dict(
            scene="menu",
            label="events_unknown",
            calendar=labels,
            event_name=lines.read("events.title", (1655, 132, 1894, 210)),
        )


class MenuEvidence:
    def __init__(self, steps, *, parallel=True):
        self.pages = steps.pages
        self.parallel = parallel
        self.zh, self.en = WindowsOCR(), WindowsOCR("en-US")

    async def _text(self, im, box, *, digits=False, scale=2):
        x, y, x2, y2 = box
        roi = SimpleNamespace(rect=box, pixels=im[y:y2, x:x2, :3])
        lines = await (self.en if digits else self.zh).read(roi, scale=scale)
        return "".join("".join(line.text.split()) for line in lines)

    async def _daily(self, im, score, details=None):
        refs = self.pages.get("tier100_done", (None, None, {}))[2]
        if not _match(im, refs, (138, 61, 202, 78)):
            return None
        status = tiers(im, refs, score)
        if status is None:
            return None
        claimed, due = status
        facts = dict(label="wu_tasks", claimed_tiers=claimed, claimable=bool(due), due=due)
        if claimed == 5:
            # The ordinary complete-page detector must corroborate the five marks.
            return None
        if score >= 100:
            return facts
        # Only the first row may be acted on. Do not click based on a score or
        # an assumed ordering. The waveplate counter may move down after a clear.
        if details is None:
            lines = for_image(im)
            if lines.model:
                details = daily_details(im, self.pages, score, lines)
        if details:
            extra = details
            if "waveplate_task_remaining" in extra:
                facts["waveplate_task_remaining"] = extra["waveplate_task_remaining"]
            if extra.get("ready_task") == "echo":
                extra["echo_obtained"] = True
            # Points only predict the receipt. Never drop the independently
            # verified title, complete ratio, claim button or wave count.
            if (
                extra.get("ready_task") != "dodge"
                and "task_ready" in extra
                and ("waveplate_task_remaining" in extra or extra["task_ready"])
            ):
                extra.pop("daily_task")
                return {**facts, **extra}
        button = await self._text(im, (1570, 240, 1810, 292), scale=3)
        for offset in (0, 140, 280):
            title = await self._text(im, (435, 220 + offset, 930, 270 + offset))
            if title not in TASKS:
                continue
            value = await self._text(
                im, (440, 270 + offset, 565, 310 + offset), digits=True, scale=3
            )
            kind, target = TASKS[title]
            if not offset and kind == "supply" and button == "领取" and not value:
                # Narrow 1/1 is regularly blank in en-US OCR on the scaled HUD.
                # Verify the +20 reward and the yellow claim control independently.
                import cv2

                tile = im[249:283, 1598:1640, :3]
                yellow = cv2.countNonZero(cv2.inRange(tile, (110, 190, 210), (202, 255, 255)))
                if yellow > 840 and await self._text(im, (317, 239, 414, 303)) == "+20":
                    facts.update(task_ready=True, ready_task=kind)
            if not offset and button == "领取" and value == target:
                facts.update(task_ready=True, ready_task=kind)
                if kind == "echo":
                    facts["echo_obtained"] = True
            if kind == "waveplate" and re.fullmatch(r"(0|[1-9][0-9]{0,2})/180", value):
                used = int(value.split("/")[0])
                if used <= 180:
                    if facts.get("waveplate_task_remaining", 180 - used) != 180 - used:
                        return None
                    facts["waveplate_task_remaining"] = 180 - used
                if used < 180 and button == "前往" and offset and not facts.get("task_ready"):
                    # The first row and the waveplate row must both be navigation.
                    other = await self._text(im, (1570, 240 + offset, 1810, 292 + offset), scale=3)
                    if other == "前往":
                        facts["task_ready"] = False
                break
        return facts

    async def _page(self, im, scope):
        if scope == "events":
            if receipt(for_image(im)):
                return dict(scene="menu", label="events_reward")
            if (
                await self._text(im, (96, 46, 222, 92)) == "推荐活动"
                or for_image(im).read("event_header", (70, 35, 260, 105)) == "推荐活动"
            ) and await self._text(im, (1720, 780, 1900, 860)) == "奖励预览":
                return dict(scene="menu", label="events_unknown")
            return event_calendar(im)
        if scope == "radio":
            # The season break is a modal, not a max-level reward tab.
            if (
                await self._text(im, (425, 311, 565, 395), scale=2) == "提示"
                and re.fullmatch(
                    r"当前先约电台各频道暂未开播[，,]?请于下期先约电台频道开启时间段内进入[。.]?",
                    await self._text(im, (440, 475, 1480, 564), scale=1),
                )
                and await self._text(im, (1200, 642, 1340, 723)) == "确认"
            ):
                return dict(
                    scene="pass",
                    label="radio_off_air",
                    pass_off_air=True,
                    battle_pass="unavailable",
                    pass_rewards="unavailable",
                )
            panel = radio(for_image(im))
            if panel and panel.get("pass_max"):
                return {"scene": "pass", "label": "radio_max", "pass_max": True}
            active = active_radio(for_image(im), panel)
            if active:
                if active["label"] == "radio_tasks" and not active["collect_all"]:
                    proof = radio_result(im)
                    if not proof or not proof.get("ticks"):
                        return None
                    return dict(active, battle_pass="claimed", pass_rewards="check_track")
                return active
            title = await self._text(im, (67, 30, 249, 104))
            if (
                title.endswith(("先约电台", "电台任务"))
                and await self._text(im, (1575, 168, 1900, 275)) == "已满级"
                and await self._text(im, (454, 158, 682, 250)) == "1000/1000"
            ):
                return dict(scene="pass", label="radio_max", pass_max=True)
        if scope == "tier_popup":
            monthly = self.pages.get("monthly_received", (None, None, {}))[2]
            if monthly and all(_match(im, monthly, r) for r in monthly):
                return None
            refs = self.pages.get("tier20_received", (None, None, {}))[2]
            if all(_match(im, refs, r) for r in ((456, 126, 503, 151), (441, 471, 518, 484))):
                lines = for_image(im)
                if lines.model and not receipt(lines):
                    return None
                return dict(scene="menu", label="tier_popup")
        return None

    def pair(self, first, second, scope, score=None):
        async def compare():
            # Only the CPU model is shared. Each exposure owns its crops.
            # Keep the Windows fallback on this thread, in the original order.
            details = [None, None]
            if scope == "daily" and self.parallel and type(score) is int and 0 <= score < 100:
                lines = for_image(first)
                if lines.model:
                    from concurrent.futures import ThreadPoolExecutor

                    with ThreadPoolExecutor(max_workers=1) as worker:
                        other = worker.submit(
                            daily_details, second, self.pages, score, for_image(second)
                        )
                        details = [daily_details(first, self.pages, score, lines), other.result()]

            async def read(im, index):
                return (
                    await self._daily(im, score, details[index])
                    if scope == "daily"
                    else await self._page(im, scope)
                )

            a = await read(first, 0)
            if not a:
                return None
            b = await read(second, 1)
            if (
                scope == "events"
                and a == b
                and a.get("label") == "events_unknown"
                and not a.get("calendar")
            ):
                # Carry only a confirmed list. Never scroll from a single frame,
                # from a reward overlay or from a seven-day grid.
                left, right = event_entries(first), event_entries(second)
                if left and left == right:
                    return dict(a, event_entries=left)
            if scope == "daily" and b and a != b:
                # Lower rows can shimmer. They are used only to explain the
                # score after a press, never to authorize a click.
                points = sorted(set(a.pop("ready_points", ())) & set(b.pop("ready_points", ())))
                if points and a == b:
                    return dict(a, ready_points=points)
            return a if a == b else None

        return asyncio.run(compare())


def active_radio(lines, panel=None):
    """Distinguish a running season from the capped and off-air panels."""
    panel = panel or radio(lines)
    if not panel and hasattr(lines, "read"):
        title = lines.read("pass.heading", (100, 37, 227, 96))
        if title not in ("电台任务", "先约电台"):
            return None
        level = lines.read("pass.rank", (256, 200, 350, 266))
        value = lines.read("pass.exp", (450, 180, 636, 230))
        if not re.fullmatch(r"[1-9]\d?", level or "") or not re.fullmatch(
            r"\d{1,3}/1000", value or ""
        ):
            return None
        panel = dict(pass_tab=title, pass_level=int(level), pass_xp=value)
    if (
        not panel
        or panel.get("pass_max")
        or not panel["pass_xp"].endswith("/1000")
        or not hasattr(lines, "read")
    ):
        return None
    tasks = panel["pass_tab"] == "电台任务"
    if lines.read("radio.purchase", (1590, 188, 1851, 262)) != "等级购买":
        return None
    section = lines.read("radio.section", (230, 336, 420, 396) if tasks else (233, 537, 392, 586))
    claim = lines.read("radio.collect", (1200, 949, 1425, 994)) == "一键领取"
    if (tasks and not claim and section not in ("晨间放送", "晨问放送")) or (
        not tasks and section != "大众频道"
    ):
        return None
    return dict(
        panel,
        scene="pass",
        label="radio_tasks" if tasks else "radio_track",
        collect_all=claim,
        battle_pass="claimable" if tasks and claim else None,
        pass_rewards=None,
    )


def radio_result(image):
    """Evidence for the active free track only, including the paid upsell popup."""
    lines = for_image(image)
    if lines.read("pass.popup", (890, 245, 1034, 310)) == "获得":
        if (
            lines.read("pass.dismiss", (1194, 944, 1416, 999)) == "确定"
            and lines.read("pass.upsell", (501, 932, 853, 1012)) == "立即解锁"
        ):
            return {"label": "free_receipt"}
        return None
    panel = active_radio(lines)
    if not panel:
        return None
    if panel["label"] == "radio_tasks":
        if lines.read("pass.up", (800, 286, 1118, 350)) == "先约电台等级":
            return dict(panel, label="radio_level_up")

        # A check has dark strokes on a light task card. Reject the dim
        # level-up overlay and any remaining 领取 buttons.
        def checked(y):
            pixels = image[y : y + 47, 1692:1750, :3]
            return (
                pixels.mean() > 178
                and 250 < (pixels.max(axis=2) < 170).sum() < 640
                and lines.read(f"pass.task.{y}", (1635, y, 1816, y + 58)) != "领取"
            )

        return dict(panel, ticks=all(checked(y) for y in (370, 497, 625, 753)))
    if not panel["collect_all"]:
        # Only the familiar layout with the current level first. A scrolled
        # track or a missing button by itself cannot prove collection.
        first = lines.read("pass.first", (456, 334, 530, 393))
        tile = image[439:480, 471:512, :3]
        panel["current_checked"] = bool(
            first == str(panel["pass_level"]) and 205 < (tile.min(axis=2) > 183).sum() < 470
        )
    return panel
