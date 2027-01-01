"""Offline-calibrated entry, result buttons and power readings for the Lv.60 patrol."""

import asyncio
import re
from types import SimpleNamespace

from visual_processing import Region, WindowsOCR

from .field import SampleTemplates as Templates

# 960 x 540 template coordinates. Confirm separate controls, not the backdrop.
SCREENS = {
    "DAILY": ("b35", (457, 73, 527, 105), (563, 76, 608, 103), (331, 125, 812, 162)),
    "TRAINING": (
        "b36",
        (562, 82, 612, 102),  # The NEW badge overlaps only the top of the active tab.
        (115, 170, 189, 195),
        (113, 288, 193, 313),
    ),
    "LIST": ("b37", (115, 287, 190, 315), (245, 124, 296, 144)),
    "TRANSFER": (
        "b38",
        (423, 249, 535, 274),
        (337, 296, 474, 331),
        (488, 296, 624, 331),
    ),
    "STAGE": (
        "b42",
        (414, 92, 538, 124),
        (786, 14, 869, 35),
        (489, 265, 590, 325),
        (818, 505, 879, 524),
    ),
    "TEAM": (
        "b43",
        (117, 445, 184, 468),
        (351, 445, 410, 468),
        (590, 445, 646, 468),
        (848, 503, 883, 524),
    ),
    "RESULT": (
        "b48",
        (367, 81, 595, 134),
        (42, 336, 301, 413),
        (657, 507, 719, 528),
        (833, 507, 870, 528),
    ),
}

# Apertures at original resolution. Read the full numerator AND denominator,
# including the reserve-sensitive red digits. Refuse clipped and faded counters.
METERS = {
    "STAGE": (1448, 1011, 1545, 1047),
    "TEAM": (1498, 1011, 1598, 1047),
    "RESULT": (1098, 1011, 1197, 1047),
}

# Stage name, first two disc icons, 60-energy price and the row's own Go button.
ROW = (
    (266, 218, 354, 243),
    (267, 255, 335, 292),
    (713, 218, 761, 246),
    (715, 260, 758, 284),
)


def parse_power(text):
    """Two adjacent copies of the same narrow ROI must yield identical text."""
    match = re.fullmatch(r"((0|[1-9][0-9]{0,2})/60)\1", text)
    return int(match[2]) if match else None


def power(image, page, ocr, *, readback=None):
    import cv2
    import numpy as np

    if image.shape[:2] != (1080, 1920) or page not in METERS:
        return None
    x, y, r, b = METERS[page]
    # A single red digit centres the counter and shifts the blue battery
    # into the left edge. Trim only across a dark gutter, never a digit.
    edge = image[y:b, x - 36 : x + 38, :3].astype("int16")
    low = (
        page in ("RESULT", "STAGE")
        and (edge[:, :36, 0] - edge[:, :36, 2] > 65).sum() >= 40
        and edge[:, 44:51, 2].max() < 110
        and ((edge[:, 51:, 2] > 160) & (edge[:, 51:, 1] < 85)).sum() >= 40
        and not ((edge[:, 36:44, 2] > 160) & (edge[:, 36:44, 1] < 85)).any()
    )
    if low:
        x += 12
    # The energy icon shifts right when the balance is only two digits.
    # Narrow the aperture only on the blue icon plus a clear gap, never
    # truncate a third digit. A shifted reading cannot authorize payment.
    icon = image[y:b, x : x + 12, :3].astype("int16")
    short = (
        page == "STAGE"
        and (icon[:, :, 0] - icon[:, :, 2] > 65).sum() >= 40
        and image[y:b, x + 14 : x + 20, 2].max() < 110
    )
    if short:
        x += 14
    digits = image[y:b, x:r, 2]
    if digits.max() < 215 or max(digits[:, :2].max(), digits[:, -2:].max()) > 140:
        return None
    # WinRT drops short lines. Tile only the observed pixels, never add digits.
    strip = cv2.copyMakeBorder(digits, 2, 2, 6, 6, cv2.BORDER_CONSTANT, value=0)
    pixels = cv2.cvtColor(np.tile(strip, (1, 2)), cv2.COLOR_GRAY2BGRA)
    area = Region(SimpleNamespace(pixels=pixels), (0, 0, pixels.shape[1], pixels.shape[0]))
    # A red numerator means the current balance cannot buy another run.
    # Keep the price and the two literal slash characters in the OCR check.
    green = image[y:b, x:r, 1]
    red = np.count_nonzero((digits > 120) & (green < 85)) >= 40

    def read_meter(scale, threshold):
        lines = asyncio.run(ocr.read(area, scale=scale, threshold=threshold, invert=True))
        return parse_power("".join("".join(line.text.split()) for line in lines))

    readings = [read_meter(3, 160), read_meter(4, 155)]
    if not red and None in readings and not short:
        # WinRT can merge the slash with a preceding 1. Never turn that
        # digit into a slash. Re-read both literal copies at another threshold.
        for i, scale in enumerate((3, 4)):
            if readings[i] is None:
                readings[i] = read_meter(scale, 135)
                if readings[i] is None:
                    readings[i] = read_meter(scale, 115)
    if red and None in readings:
        for scale, threshold in ((3, 130), (4, 140)):
            value = read_meter(scale, threshold)
            if value is None or value >= 60:
                return None
            readings.append(value)
        readings = [v for v in readings if v is not None]
    if readings[0] is None or len(set(readings)) != 1:
        return None
    if low and readings[0] >= 10:
        # The icon also shifts for a red two-digit balance. Require two
        # separate digit bodies, two literal /60 reads and a sub-price value.
        ink = ((digits > 160) & (green < 85)).astype("uint8")
        bodies = [
            (x0, y0, w, h)
            for x0, y0, w, h, area in cv2.connectedComponentsWithStats(ink)[2][1:]
            if 4 <= w <= 16 and 12 <= h <= 22 and area >= 30
        ]
        if len(bodies) != 2 or readings[0] >= 60 or not red:
            return None
        first, second = sorted(bodies)
        if not (
            0 < first[0] < 12 and 7 <= second[0] - first[0] <= 17 and abs(first[1] - second[1]) <= 2
        ):
            return None
    if red and readings[0] >= 60:
        return None
    if short and readings[0] >= 60:
        # A shifted white two-digit counter may confirm a finished patrol.
        # The legacy menu reader and the entry path cannot spend from it.
        if readback is None or readings[0] > 99:
            return None
        readback["power_readback_only"] = True
    return readings[0]


class PatrolMenus:
    def __init__(self, root, version):
        self.pages = Templates(root, "zzz", version, {**SCREENS, "ROW": ("b37", *ROW)})
        self.ocr = WindowsOCR("en-US")

    def score(self, image, name, threshold=0.90):
        score = self.pages.accepted_score(image, name, threshold)
        if name in ("TRAINING", "DAILY") and score < threshold <= 0.90:
            from ..navigation_badges import support

            match = support("zzz", name, image)
            if match:
                return match.filtered
        if name != "TEAM" or score >= threshold:
            return score
        # After 4K capture the three nameplates can land one 1080p row
        # higher or lower. The submit button does not move. Require all
        # three approved names at the same offset, never just the button.
        import cv2

        def shifted(dy):
            scores = []
            for i, ((x, y, r, b), template) in enumerate(self.pages.templates["TEAM"]):
                off = dy if i < 3 else 0
                patch = image[2 * y + off : 2 * b + off, 2 * x : 2 * r, :3]
                scores.append(float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)[0, 0]))
            return min(scores)

        aligned = max(shifted(-1), shifted(1))
        return aligned if aligned >= max(threshold, 0.94) else score

    def row(self, image):
        """Locate the exact name, then require every cue on that same row."""
        import cv2
        import numpy as np

        (_, name), *others = self.pages.templates["ROW"]
        left, top, right, _ = ROW[0]
        start = 312
        strip = image[start:970, left * 2 : right * 2, :3]
        positions = cv2.matchTemplate(strip, name, cv2.TM_CCOEFF_NORMED)[:, 0]
        matches = np.flatnonzero(positions > 0.91)
        if not len(matches) or int(matches[-1] - matches[0]) > 6:
            return None
        dy = start + int(positions.argmax()) - top * 2
        for (x, y, r, b), template in others:
            patch = image[2 * y + dy : 2 * b + dy, 2 * x : 2 * r, :3]
            if (
                patch.shape != template.shape
                or cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)[0, 0] < 0.9
            ):
                return None
        return 540 + dy

    def read(self, image, allowed):
        names = [name for name in allowed if self.score(image, name) >= 0.90]
        if len(names) != 1:
            return None
        name = names[0]
        if name == "LIST":
            y = self.row(image)
            return (name, y) if y else None
        if name in METERS:
            value = power(image, name, self.ocr)
            return (name, value) if value is not None else None
        return name, None
