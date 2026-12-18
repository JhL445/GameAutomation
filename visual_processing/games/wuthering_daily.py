"""Second-pass evidence for WuWa CN 3.8 menus, independent of the order of tasks.

Only full, normalized frames from the same validated observation pair reach
these readers. An unknown task/marker remains unknown. No commands live here.
"""

import asyncio
import re
from types import SimpleNamespace

from .field import patch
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
    "累计释放3次共鸣解放": ("liberation", "3/3"),
    "累计消耗180点结晶波片": ("waveplate", "180/180"),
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
        button = await self._text(im, (1570, 240, 1810, 292), scale=3)
        for offset in (0, 140, 280):
            title = await self._text(im, (435, 220 + offset, 930, 270 + offset))
            if title not in TASKS:
                continue
            value = await self._text(
                im, (440, 270 + offset, 565, 310 + offset), digits=True, scale=3
            )
            kind, target = TASKS[title]
            if not offset and button == "领取" and value == target:
                facts.update(task_ready=True, ready_task=kind)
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
            title = await self._text(im, (67, 30, 249, 104))
            if (
                title.endswith(("先约电台", "电台任务"))
                and await self._text(im, (1575, 168, 1900, 275)) == "已满级"
                and await self._text(im, (454, 158, 682, 250)) == "1000/1000"
            ):
                return dict(scene="pass", label="radio_max", pass_max=True)
        if scope == "tier_popup":
            refs = self.pages.get("tier20_received", (None, None, {}))[2]
            if all(_match(im, refs, r) for r in ((456, 126, 503, 151), (441, 471, 518, 484))):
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
