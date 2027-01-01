"""Read visible daily facts on Chinese 1080p frames. Never infer account state.

The caller validates the game instance, frame identities and ordering. Coordinates
in the annotated boxes below are in the same 960x540 space as the field models.
A completed daily page is not evidence about events or the paid pass.
"""

import asyncio
import re
from types import SimpleNamespace

from ext_intf.launch import LaunchError
from visual_processing.visual import WindowsOCR

from .field import patch

# The denominators are part of the evidence, not just decoration. The resin
# counter is cumulative progress, never a payment balance.
COUNTERS = {
    ("genshin", "7.2.0"): {
        "commission_rewards": ((333, 171, 361, 191), r"([0-4])/4"),
        "resin_progress": ((302, 198, 360, 217), r"(0|[1-9]\d?|1[01]\d|120)/120"),
        "long_term_points": ((465, 411, 532, 430), r"((?:0|[1-9]\d{0,4})\.\d)"),
    },
    ("wuthering", "3.8.0"): {
        "activity": ((180, 447, 264, 477), r"(0|[1-9]\d{0,2})"),
    },
    ("wuthering", "4.0.0"): {
        "activity": ((180, 447, 264, 477), r"(0|[1-9]\d{0,2})"),
    },
}


class _ConflictingReadings(Exception):
    """OCR output contains at least two different, plausible values."""


def _consensus(texts, pattern):
    values = [m[1] for t in texts if (m := re.fullmatch(pattern, t, re.ASCII))]
    if len(set(values)) > 1:
        raise _ConflictingReadings
    if len(values) < 2:
        return None
    value = values[0]
    return float(value) if "." in value else int(value)


def _activity_score(lines, texts, pattern):
    """The WuWa activity bar sometimes appends a speck to the gold zero."""
    readings = list(texts)
    for key, box in (
        ("value", (360, 894, 528, 954)),
        ("context", (360, 880, 528, 966)),
        ("inset", (375, 894, 509, 960)),
    ):
        value = lines.read("activity." + key, box)
        readings.append("0" if value == "0." else (value or ""))
    score = _consensus(readings, pattern)
    if score is not None and score <= 160:
        return score


def _points_tiebreak(lines, texts, pattern):
    if not lines or not lines.model:
        return None
    reads = [
        lines.line(f"daily.points.{t}", (930, 822, 1058, 858), ("dark", t), score=0.92)
        for t in (155, 167)
    ]
    if (
        reads[0] == reads[1]
        and re.fullmatch(pattern, reads[0], re.ASCII)
        and texts.count(reads[0]) >= 2
    ):
        return float(reads[0])
    return None


class FieldTasks:
    """Wrap a Genshin or Wuthering model. Use scene() during navigation."""

    def __init__(self, model, *, ocr_factory=WindowsOCR):
        self.model = model
        self.counters = COUNTERS[model.game, model.version]
        self._factory = ocr_factory
        self._ocr = None

    def scene(self, im):
        if getattr(im, "shape", None) not in ((1080, 1920, 3), (1080, 1920, 4)):
            return "unknown"
        # PAGE tests stable headings. DAILY also tests the final checkmarks
        # and cannot serve as a gate for newly reset pages.
        daily = self.model.match(im, "PAGE")
        world = self.model.match(im, "WORLD", 0.82)
        if not daily and not world and self.model.game == "genshin":
            # Book navigation only. Completion still requires all original ticks.
            from ..navigation_badges import support

            daily = support("genshin", "DAILY", im) is not None
        if daily == world:
            return "unknown"
        return "daily" if daily else "world"

    async def _numbers(self, im):
        import cv2

        if self._ocr is None:
            self._ocr = self._factory("en-US")
        result = {}
        for field, (box, pattern) in self.counters.items():
            pixels = patch(im, box)
            texts = []
            gold = field == "activity"
            if gold:
                variants = ((2, 185), (3, 210), (3, 195))
            elif field == "long_term_points":
                # Purple points have lower contrast than the two dark labels,
                # especially on the first frame after opening the page.
                variants = ((2, None), (2, 200), (3, 206))
            else:
                variants = ((2, None), (3, 160), (3, 135))
            for scale, threshold in variants:
                crop = pixels
                if gold:
                    # Remove the white bar crossing the gold number.
                    mask = cv2.inRange(pixels, (0, threshold, threshold + 10), (216, 255, 255))
                    crop = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
                    threshold = None
                roi = SimpleNamespace(pixels=crop, rect=tuple(v * 2 for v in box))
                lines = await self._ocr.read(roi, scale=scale, threshold=threshold)
                texts.append("".join("".join(line.text.split()) for line in lines))
            try:
                result[field] = _consensus(texts, pattern)
            except _ConflictingReadings:
                if self.model.game != "genshin" or field != "long_term_points":
                    raise
                # The purple points glyph is next to the value. A thin 7
                # sometimes becomes 1 in one Windows OCR pass. Require two
                # tight L3 crops to confirm the same repeated decimal.
                from .menu_ocr import for_image

                value = _points_tiebreak(for_image(im), texts, pattern)
                if value is None:
                    raise
                result[field] = value
            if gold and self.model.game == "wuthering" and result[field] is None:
                # Windows OCR often loses a single gold 0 over the progress bar.
                from .menu_ocr import for_image

                result[field] = _activity_score(for_image(im), texts, pattern)
        return result

    def _empty(self, scene):
        # Never convert a missing button or unseen tab to a negative answer.
        return {
            "game": self.model.game,
            "scene": scene,
            "complete": None,
            "balance": None,
            "task_ready": None,
            "claimable": None,
            "signin": None,
            "battle_pass": None,
            "pass_rewards": None,
            "free_task_ready": None,
            "commission_rewards": None,
            "resin_progress": None,
            "bonus_claimed": None,
            "long_term_points": None,
            "claimed_tiers": None,
            "activity": None,
            "waveplate_task_remaining": None,
            "echo_obtained": None,
        }

    def read(self, im):
        return asyncio.run(self.read_async(im))

    async def read_async(self, im):
        result = self._empty(self.scene(im))
        if result["scene"] != "daily":
            return result
        known = self.model.daily(im)
        try:
            numbers = await self._numbers(im)
        except _ConflictingReadings:
            return self._empty("unknown")
        except LaunchError as exc:
            if exc.code not in ("OCR_UNAVAILABLE", "OCR_FAILED"):
                raise
            numbers = {}
        for field, value in numbers.items():
            if value is None:
                continue
            if known.get(field) is not None and known[field] != value:
                return self._empty("unknown")
            known[field] = value
        if known.get("complete") is True:
            if known.get("activity") is not None and known["activity"] < 100:
                return self._empty("unknown")
            result["claimable"] = False
        result.update(known)
        return result

    def pair(self, im1, im2):
        """Require the same page and facts on both frames, never merge them."""
        first = self.read(im1)
        return first if first == self.read(im2) else self._empty("unknown")
