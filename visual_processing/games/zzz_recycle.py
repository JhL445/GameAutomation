"""L3 evidence for ZZZ's dismantle detour. All regions are in the VI 1080p view."""

import re
from dataclasses import dataclass

import numpy as np

from .menu_ocr import for_image


@dataclass(frozen=True)
class View:
    kind: str
    count: int = 0


def _chip(im, x, y):
    # Sample inside the left and right ends, away from the label and the border.
    color = im[y - 7 : y + 8, x - 12 : x + 12, :3].astype(float)
    b, g, r = color.mean(axis=(0, 1))
    if b > 210 and 90 < g < 185 and r < 45:
        return "on"
    if 13 < b < 66 and max(b, g, r) - min(b, g, r) < 12:
        return "off"
    return "unknown"


def _visible_trash(im, count):
    """Veto a selection if a tick lacks the independent red trash badge."""
    checked = 0
    for y in range(145, 950, 168):
        for x in range(195, 1240, 129):
            b, g, r = im[y - 12 : y + 13, x - 13 : x + 14, :3].transpose(2, 0, 1)
            green = np.mean((g > 110) & (b < 80) & (r > 70))
            if 0.12 < green < 0.25:
                return False
            if green < 0.25:
                continue
            checked += 1
            b, g, r = im[y + 51 : y + 72, x - 15 : x + 6, :3].transpose(2, 0, 1)
            if np.mean((r > 105) & (g < 57) & (b < 60)) < 0.35:
                return False
    return checked == min(45, count)


def read(im, page):
    """No generic OK detector. The FSM selects exactly one permitted page."""
    if getattr(im, "shape", ())[:2] != (1080, 1920):
        return None
    m = for_image(im)

    def line(key, box):
        return m.line("recycle." + key, box, ("light", 150), score=0.88)

    if page == "list":
        title = line("title", (177, 20, 456, 82))
        hit = re.fullmatch(r"驱动盘拆解(0|[1-9][0-9]{0,2})/300", title)
        if not hit or line("show", (1496, 25, 1649, 82)) != "显示已装备":
            return None
        # Show equipped must remain OFF (knob on left).
        if not (im[34:69, 1650:1686, :3].mean() > 53 and im[34:69, 1735:1767, :3].mean() < 48):
            return None
        n = int(hit[1])
        quick = line("quick", (191, 1001, 356, 1054))
        if n == 0 and quick == "快速选择":
            return View("empty")
        if not 0 < n <= 300 or quick != "取消选择":
            return None
        if not _visible_trash(im, n):
            return View("mixed", n)
        if (
            line("salvage", (1653, 874, 1793, 935)) == "拆解"
            and line("qty1", (1280, 834, 1355, 867)) == str(n)
            and line("qty2", (1368, 834, 1430, 867)) == str(n)
        ):
            return View("selected", n)
        return None
    if page == "quick":
        if (
            line("filter", (586, 280, 773, 341)) != "快速选择"
            or line("trash", (711, 446, 876, 517)) != "全选已弃置"
            or line("apply", (1050, 747, 1198, 816)) != "确认"
        ):
            return None
        # These three controls include unmarked discs. Even one enabled is a veto.
        if any(_chip(im, x, y) != "off" for x, y in ((694, 590), (1040, 590), (694, 640))):
            return View("unsafe_filter")
        hit = re.fullmatch(
            r"符合以上条件的驱动盘数量[:：](0|[1-9][0-9]{0,4})",
            line("matches", (808, 688, 1140, 733)),
        )
        chip = _chip(im, 692, 480)
        if hit and chip == "on":
            return View("discarded_only", int(hit[1]))
        if hit and chip == "off" and hit[1] == "0":
            return View("no_filter")
    if page == "confirm":
        if (
            line("body", (730, 480, 1200, 526)).rstrip("，,") == "选中的驱动盘稀有度包含S级"
            and line("question", (817, 527, 1100, 570)) in ("确认要分解吗?", "确认要分解吗？")
            and line("cancel", (748, 610, 907, 681)) == "取消"
            and line("ok", (1086, 608, 1176, 678)) == "确认"
        ):
            return View("confirm_s")
    if page == "reward":
        if (
            line("received", (908, 384, 1014, 445)) == "获得"
            and line("dismiss", (922, 678, 1045, 759)) == "确认"
            and line("master", (811, 610, 949, 644)) == "高保真母盘"
            and line("plate", (956, 610, 1073, 644)) == "晶质镀剂"
        ):
            n = line("first", (827, 579, 940, 610))
            if re.fullmatch("[1-9][0-9]{0,2}", n) and line("second", (968, 579, 1064, 610)) == n:
                return View("reward", int(n))
    return None
