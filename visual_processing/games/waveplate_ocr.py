"""Read the crystal counter and monthly UI only after the page has been identified."""

import re

import cv2
import numpy as np

from ..l3_ocr import LocalLines, bounds

PROMPTS = {
    "monthly_card": "点击领取今日月相观测卡奖励",
    "monthly_received": "点击空白处继续",
}


def prompt_box(im, label):
    # The call to action is the bottommost centered white line, below the day counter.
    bright = im[921:996, 713:1207, :3].min(axis=2)
    mask = bright > (230 if label == "monthly_card" else 185)
    components = cv2.connectedComponentsWithStats(mask.astype("uint8"))[2][1:]
    valid = [
        (x, y, w, h)
        for x, y, w, h, area in components
        if 2 <= w <= 50 and 3 <= h <= 35 and area >= 8
    ]
    cleaned = np.zeros_like(mask)
    for x, y, w, h in valid:
        cleaned[y : y + h, x : x + w] = mask[y : y + h, x : x + w]
    box = bounds(cleaned, (713, 921), min_height=15, max_height=37)
    if box and abs(box[0] + box[2] - 1920) < 38:
        return box
    return None


def prompt(reader, label):
    lines = LocalLines(reader)
    if not lines.model:
        return None
    text = lines.read("monthly_prompt", prompt_box(lines.image, label), pad=9)
    if text == PROMPTS[label]:
        return text
    return ""


def monthly_receipt(im):
    """Only at A2.gift after a sent card action. Ignore moving splash particles."""
    from visual_processing.l3_ocr import recognizer

    if im.shape[:2] != (1080, 1920):
        return False
    model = recognizer()
    if model is None:
        return False

    def read(box):
        x, y, r, b = box
        line = model.recognize(im[y:b, x:r, :3], compact=True)
        return "".join(line.text.split()) if (line.score or 0) > 0.86 else ""

    return (
        read((900, 242, 1020, 310)) == "获得"
        and read((825, 918, 1100, 995)) == PROMPTS["monthly_received"]
        and read((967, 540, 1029, 575)).lower() in {"x90", "×90"}
    )


def crystal_anchor(im):
    """Find the add button paired with the *cyan* crystal, not the green reserve."""
    band = im[27:103, 1360:1810, :3]
    white = (band.min(axis=2) > 208).astype("uint8")
    matches = []
    for x, y, w, h, area in cv2.connectedComponentsWithStats(white)[2][1:]:
        if not (20 <= w <= 28 and 20 <= h <= 28 and 65 <= area <= 190):
            continue
        col, row = int(1360 + x + w // 2), int(27 + y + h // 2)
        icon = im[row - 21 : row + 22, col - 270 : col - 228, :3].astype(np.int16)
        b, g, r = icon.transpose(2, 0, 1)
        if ((g > 115) & (b > 110) & (g - r > 30) & (b - r > 30)).sum() >= 70:
            matches.append((col, row))
    return matches[0] if len(matches) == 1 else None


def parse_balance(text):
    match = re.fullmatch(r"(0|[1-9][0-9]{0,2})(?:/240)?", text)
    if not match or int(match[1]) > 240:
        return None
    return int(match[1])


def read_currency(reader):
    lines = LocalLines(reader)
    if not lines.model:
        return None
    im = lines.image
    point = crystal_anchor(im)
    if not point:
        return None
    x, y = point

    def amount(key, left, right):
        ink = im[y - 15 : y + 17, left:right, :3].min(axis=2) > 158
        box = bounds(ink, (left, y - 15), min_height=15, max_height=28)
        return lines.read(key, box, pad=7, min_score=0.9)

    current = amount("waveplate", x - 188, x - 40)
    reserve = amount("reserve", x - 435, x - 332)
    value = parse_balance(current)
    if value is None:
        return None
    saved = int(reserve) if re.fullmatch(r"0|[1-9][0-9]{0,3}", reserve) else None
    return {"current": value, "maximum": 240, "reserve": saved}
