"""Genshin opponent gauges. Screen-space clues, never distance in meters."""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Gauge:
    x: int
    y: int
    filled: int
    span: int
    thickness: int
    clipped: bool = False

    @property
    def bar(self):
        return self.x, self.y, self.filled


def gauge(blue, green, red, x, y, w, h):
    """Follow the dark, empty part after the red fill (including hit lag).

    Remaining HP is not an object's scale. Stay inside the gauge strip and
    stop at the first substantial break, including between two aligned bars.
    """
    cy = y + h // 2
    clipped = x <= 2 or x + w >= red.shape[1] - 1 or y <= 1
    end = x + w
    if not clipped:
        strip = np.s_[cy - 2 : cy + 2, end : min(x + 520, end + 330)]
        r, g, b = red[strip], green[strip], blue[strip]
        if r.size:
            empty = (r > 42) & (r < 143) & (cv2.subtract(r, g) > 15) & (cv2.subtract(r, b) > 7)
            recent = (r > 190) & (g > 140) & (cv2.subtract(g, b) > 48)
            line = np.count_nonzero(empty | recent, axis=0) >= 3
            gaps = np.flatnonzero(np.convolve((~line).astype(np.int16), (1,) * 7, "valid") == 7)
            tail = line[: gaps[0]] if gaps.size else line
            if len(tail) >= 9 and np.mean(tail) > 0.7:
                end += int(np.flatnonzero(tail)[-1]) + 1
    return Gauge(int((x + end) // 2), int(cy), int(w), int(end - x), int(h), clipped)
