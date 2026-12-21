"""L3 line detection inside normalized menu anchors. No scene or action policy."""

import re
from types import SimpleNamespace

import cv2
import numpy as np

from ..l3_ocr import LocalLines, bounds
from ..observation import Reader


def locate(image, search, ink, *, max_height=58):
    """Reject panel edges, background fills and ornaments outside the line."""
    x, y, r, b = search
    if image.shape[:2] != (1080, 1920):
        return None
    roi = image[y:b, x:r, :3]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    color, threshold = ink
    if color == "red":
        mask = (roi[:, :, 2] > threshold) & (roi[:, :, 0] < 155)
    elif color == "light":
        mask = gray > threshold
    else:
        mask = gray < threshold
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    _, top, width, height, area = stats.T
    keep = (
        (area >= 5)
        & (height >= 3)
        & (height < b - y)
        & (width <= 2 * (b - y))
        & (top > 0)
        & (top + height < b - y)
    )
    keep[0] = False
    return bounds(keep[labels], (x, y), min_height=10, max_height=max_height)


def exception_hint(lines):
    """Only flag a candidate for review. These variants have no control binding."""
    for ink in (("light", 184), ("dark", 90)):
        titles = lines.centered("modal.title." + ink[0], (758, 278, 1162, 481), ink)
        if not any(t in ("提示", "系统提示", "连接异常", "网络异常", "版本更新") for t in titles):
            continue
        for body in lines.centered("modal.message." + ink[0], (475, 448, 1445, 667), ink):
            if re.search(
                r"网络(?:连接)?(?:异常|超时|已断开|失败)|与服务器.*断开|重新连接服务器",
                body,
            ):
                return "network_notice"
            if re.search(r"版本.*(?:过低|更新|不可用)|(?:需要|请).{0,6}更新客户端", body):
                return "update_notice"
    return None


class MenuLines(LocalLines):
    def flag_notice(self, out):
        hint = exception_hint(self)
        if hint:
            out.facts["dialog"] = hint
            out.issues.append("unverified_modal")

    def line(self, key, search, ink=("light", 182), *, pad=6, score=0.86, max_height=58):
        if not self.model:
            return ""
        box = locate(self.image, search, ink, max_height=max_height)
        return self.read(key, box, pad=pad, min_score=score)

    def box(self, key):
        return tuple(self.lines[key]["box"])

    def centered(self, key, search, ink):
        """Find short lines in an otherwise unrecognized centered modal."""
        return self.candidates(key, search, ink, centered=True)

    def candidates(self, key, search, ink, *, centered=False):
        """Locate a label inside a panel when the exact button position varies."""
        x, y, r, b = search
        gray = cv2.cvtColor(self.image[y:b, x:r, :3], cv2.COLOR_BGR2GRAY)
        mask = gray > ink[1] if ink[0] == "light" else gray < ink[1]
        merged = cv2.dilate(mask.astype(np.uint8), np.ones((5, 21), np.uint8))
        parts = cv2.connectedComponentsWithStats(merged)[2][1:]
        for i, (left, top, width, height, _) in enumerate(sorted(parts, key=lambda row: row[1])):
            if not (
                20 <= height <= 54
                and 52 <= width < r - x
                and (not centered or abs(2 * left + width - (r - x)) < 52)
            ):
                continue
            rect = (
                int(x + left),
                int(y + top),
                int(x + left + width),
                int(y + top + height),
            )
            text = self.line(f"{key}.{i}", rect, ink, score=0.93)
            if text:
                yield text


def menu(reader):
    """One evidence map per acquisition, shared across card and popup probes."""
    if getattr(reader, "line_ocr", False) is True:
        return reader.once("menu_lines", MenuLines, reader)
    return None


def for_image(image):
    """The paired menu verifier has normalized pixels but no VP observation."""
    source = SimpleNamespace(frame=SimpleNamespace(pixels=image))
    return MenuLines(Reader(source, None, evidence=False, line_ocr=True))


def interruption(image):
    """Use the existing L3 dialog detector on otherwise unclassified menu frames."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    return exception_hint(for_image(image))
