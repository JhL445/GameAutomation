"""Read the live Star Rail assignment board. The four slots run continuously."""

import re
from dataclasses import dataclass

import cv2
import numpy as np

from .menu_ocr import for_image


@dataclass(frozen=True)
class Board:
    scene: str
    hours: int | None = None
    slots: int | None = None


UNKNOWN = Board("unknown")
SLOTS = (270, 422, 575, 728)


def icons(im):
    """Fingerprints of the running assignments, in display order, without counters."""
    return tuple(im[898:989, x - 44 : x + 44, :3].copy() for x in SLOTS)


def same_work(before, after):
    if not before or not after or len(before) != len(after) or len(before) != 4:
        return False
    offsets = []
    for a, b in zip(before, after):
        if a.std() < 12 or b.std() < 12 or a.shape != b.shape:
            return False
        # A page transition moves the entire row a few pixels. Do not
        # independently search for four different items in unrelated slots.
        score = cv2.matchTemplate(b, a[4:-4, 4:-4], cv2.TM_CCOEFF_NORMED)
        _, best, _, offset = cv2.minMaxLoc(score)
        if best < 0.92:
            return False
        offsets.append(offset)
    return all(max(axis) - min(axis) <= 1 for axis in zip(*offsets))


def read(im):
    """All inputs are VP reference pixels. A red dot is never a claim cue."""
    if im.shape[:2] != (1080, 1920) or im.ndim != 3 or im.shape[2] < 3:
        return UNKNOWN
    m = for_image(im)

    def line(tag, box, ink=("light", 165), pad=6):
        return m.line("assign." + tag, box, ink, pad=pad, score=0.85)

    if (
        line("entry", (1671, 371, 1812, 428)) == "委托"
        and line("friends", (1538, 368, 1666, 428)) == "好友"
    ):
        return Board("phone")
    if line("items", (897, 152, 1026, 200), ("light", 160)) == "获得物品":
        if line("close", (841, 745, 1083, 847), ("light", 173)) == "点击空白处关闭":
            return Board("items")
        return UNKNOWN
    if (
        line("title", (93, 41, 194, 89), ("light", 160)) != "委托"
        or line("running", (198, 804, 404, 864), ("light", 183)) != "进行中的委托"
        or line("reward", (1219, 637, 1346, 695), ("light", 176)) != "委托奖励"
    ):
        return UNKNOWN

    # Slashes often look like 1. Only accept an actually read ratio,
    # never infer "4/4" from "414" or the number of visible icons alone.
    counts = set()
    for threshold in (155, 190, 213):
        ratio = line(f"ratio{threshold}", (1100, 810, 1183, 857), ("light", threshold), pad=4)
        if hit := re.fullmatch(r"([0-4])/4", ratio):
            counts.add(int(hit[1]))
    slots = next(iter(counts)) if len(counts) == 1 else None
    status = line("hours", (1486, 640, 1770, 695), ("light", 190))
    match = re.fullmatch(r"已进行[:：]?(\d{1,2})/(\d{1,2})小时", status)
    hours = int(match[1]) if match and 0 <= int(match[1]) <= int(match[2]) else None
    claim = line("claim", (1453, 902, 1599, 958), ("dark", 137))
    b, g, r = im[903:953, 1322:1676, :3].astype(np.int16).transpose(2, 0, 1)
    enabled = float(((r > 189) & (g > 139) & (r - b > 60)).mean())
    if (
        enabled > 0.6
        and claim == "领取奖励"
        and (status == "奖励已达上限" or (hours is not None and hours > 0))
    ):
        return Board("ready", hours, slots)
    if hours == 0 and enabled < 0.1 and not claim and slots:
        return Board("running", hours, slots)
    return Board("board", hours, slots)
