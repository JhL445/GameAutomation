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
    "获得任意1个声骸": ("echo", "1/1"),
    "使用任意1个补给品": ("supply", "1/1"),
    "累计释放3次共鸣解放": ("liberation", "3/3"),
    "累计消耗180点结晶波片": ("waveplate", "180/180"),
}
VISIBLE_TASKS = {
    **TASKS,
    "登录游戏": ("login", "1/1"),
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
    if (
        lines.line("success", (799, 271, 1118, 362), ("light", 150)) != "挑战成功"
        or lines.line("exit", (612, 894, 824, 946), ("dark", 120)) != "退出副本"
        or lines.line("again", (1121, 895, 1322, 946), ("dark", 120)) != "重新挑战"
    ):
        return None
    text = lines.line("left", (1110, 971, 1226, 1014), ("light", 157))
    match = re.fullmatch(r"剩余(0|[1-9]\d{0,2})", text or "")
    if match and int(match[1]) <= 240:
        return int(match[1])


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
        # A single press can redeem both finished rows. This is evidence
        # for the score delta only, never a second click target.
        if kind == "waveplate" and bundled_dodge(lines):
            facts["bundled_task"] = "dodge"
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


class MenuEvidence:
    def __init__(self, steps):
        self.pages = steps.pages
        self.zh, self.en = WindowsOCR(), WindowsOCR("en-US")

    async def _text(self, im, box, *, digits=False, scale=2):
        x, y, x2, y2 = box
        roi = SimpleNamespace(rect=box, pixels=im[y:y2, x:x2, :3])
        lines = await (self.en if digits else self.zh).read(roi, scale=scale)
        return "".join("".join(line.text.split()) for line in lines)

    async def _daily(self, im, score):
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
        lines = for_image(im)
        if lines.model:
            extra = daily_details(im, self.pages, score, lines)
            if extra.get("ready_task") == "echo":
                return {**facts, "task_ready": True, "ready_task": "echo", "echo_obtained": True}
            # Login and dodge already have calibrated routes. Do not expand the
            # dynamic controller's allowlist on the strength of a text read.
            if (
                extra.get("ready_task") not in ("login", "dodge")
                and "task_ready" in extra
                and "waveplate_task_remaining" in extra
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
            if (
                await self._text(im, (70, 35, 260, 105)) == "推荐活动"
                and await self._text(im, (1720, 780, 1900, 860)) == "奖励预览"
            ):
                return dict(scene="menu", label="events_unknown")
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
            async def read(im):
                return (
                    await self._daily(im, score)
                    if scope == "daily"
                    else await self._page(im, scope)
                )

            a = await read(first)
            return a if a and a == await read(second) else None

        return asyncio.run(compare())
