"""Read spendable energy only. The reserve and batteries next to the F2 counter are excluded."""

import asyncio
import re
from types import SimpleNamespace

from visual_processing import Region, WindowsOCR

METERS = {
    "DONE": ((1287, 50, 1426, 99), 240, ((2, 145), (3, 115))),
    "EXP_4": ((1501, 1009, 1605, 1049), 100, ((3, 160), (4, 155))),
    "YIXUAN_TEAM": ((1482, 1009, 1598, 1049), 100, ((3, 160), (4, 155))),
    "CHECK_POWER": ((1501, 1009, 1605, 1049), 100, ((3, 90), (4, 90))),
}


def parse(text, denominator):
    match = re.fullmatch(r"((0|[1-9][0-9]{0,2})/" + str(denominator) + r")\1", text)
    return int(match[2]) if match else None


def energy(image, scene, ocr):
    import cv2
    import numpy as np

    if image.shape[:2] != (1080, 1920) or scene not in METERS:
        return None
    (x, y, r, b), price, settings = METERS[scene]
    digits = image[y:b, x:r, 2]
    peak = int(digits.max())
    if peak < 215:
        # HIA fades in from black. Use the price digits as the white point
        # only in known HIA views. Never infer a balance from the last debit.
        if scene == "YIXUAN_TEAM" and peak >= 160:
            settings = ((3, 175), (4, 185))
        elif scene == "CHECK_POWER" and peak >= 64:
            # The low balance is red, the /100 price is white.
            green = image[y:b, x:r, 1].astype(float)
            if np.count_nonzero((digits > peak * 0.45) & (green < digits * 0.25)) < 25:
                return None
            settings = ((3, 120), (4, 125))
        else:
            return None
        digits = cv2.convertScaleAbs(digits, alpha=255 / peak)
    if max(digits[:, 0].max(), digits[:, -1].max()) > 140:
        return None
    strip = cv2.copyMakeBorder(digits, 4, 4, 10, 10, cv2.BORDER_CONSTANT, value=0)
    pixels = cv2.cvtColor(np.tile(strip, (1, 2)), cv2.COLOR_GRAY2BGRA)
    area = Region(SimpleNamespace(pixels=pixels), (0, 0, pixels.shape[1], pixels.shape[0]))

    def read(scale, threshold):
        lines = asyncio.run(ocr.read(area, scale=scale, threshold=threshold, invert=True))
        return parse("".join("".join(line.text.split()) for line in lines), price)

    values = [read(*setting) for setting in settings]
    if scene == "DONE" and values[0] is not None and values[1] is None:
        # At 4K the dark outline of the slash can join the digits at 115.
        # Recover only a missing parse. Never override a conflicting balance.
        values[1] = read(3, 165)
    if scene == "DONE" and None in values:
        # Windows can drop the slash or read it as 1. Require two full-ratio
        # L3 reads in the spendable counter. Keep conflicts as unknown.
        value = daily_ratio(image)
        if value is not None and all(x is None or x == value for x in values):
            return value
    if values[0] is None or values[0] != values[1]:
        return None
    value = values[0]
    if scene != "DONE" and (scene == "CHECK_POWER") != (value < price):
        return None
    return value


def daily_ratio(image):
    from visual_processing.l3_ocr import recognizer

    model = recognizer()
    if model is None:
        return None
    readings = []
    for x, y, r, b in ((1287, 50, 1426, 99), (1294, 52, 1423, 96)):
        line = model.recognize(image[y:b, x:r, :3], compact=True)
        value = "".join(line.text.split())
        if (line.score or 0) < 0.95 or not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})/240", value):
            return None
        readings.append(int(value.split("/")[0]))
    return readings[0] if readings[0] == readings[1] else None


def pair_energy(first, second):
    """Call only after the IA has verified page, freshness and a stable pair."""
    if first.scene != second.scene or first.frame.frame_id >= second.frame.frame_id:
        return None
    ocr = WindowsOCR("en-US")
    a, b = (energy(o.frame.pixels, o.scene, ocr) for o in (first, second))
    return a if a == b else None
