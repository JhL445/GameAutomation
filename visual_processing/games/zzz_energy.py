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
    if digits.max() < 215 or max(digits[:, 0].max(), digits[:, -1].max()) > 140:
        return None
    strip = cv2.copyMakeBorder(digits, 4, 4, 10, 10, cv2.BORDER_CONSTANT, value=0)
    pixels = cv2.cvtColor(np.tile(strip, (1, 2)), cv2.COLOR_GRAY2BGRA)
    area = Region(SimpleNamespace(pixels=pixels), (0, 0, pixels.shape[1], pixels.shape[0]))
    result = set()
    for scale, threshold in settings:
        lines = asyncio.run(ocr.read(area, scale=scale, threshold=threshold, invert=True))
        result.add(parse("".join("".join(line.text.split()) for line in lines), price))
    if len(result) != 1 or None in result:
        return None
    value = result.pop()
    if scene != "DONE" and (scene == "CHECK_POWER") != (value < price):
        return None
    return value


def pair_energy(first, second):
    """Call only after the IA has verified page, freshness and a stable pair."""
    if first.scene != second.scene or first.frame.frame_id >= second.frame.frame_id:
        return None
    ocr = WindowsOCR("en-US")
    a, b = (energy(o.frame.pixels, o.scene, ocr) for o in (first, second))
    return a if a == b else None
