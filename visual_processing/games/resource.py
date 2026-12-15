"""Read a compact numeric counter with at least two agreeing OCR passes."""

import asyncio
import re
from types import SimpleNamespace

from .field import patch


class Counter:
    def __init__(self):
        from visual_processing import WindowsOCR

        self.ocr = WindowsOCR("en-US")

    def read(self, im, rect, pattern):
        region = SimpleNamespace(pixels=patch(im, rect), rect=tuple(v * 2 for v in rect))
        results = []
        for scale, threshold in ((2, 161), (2, None), (3, 130)):
            lines = asyncio.run(
                self.ocr.read(region, scale=scale, threshold=threshold, invert=True)
            )
            text = "".join("".join(line.text.split()) for line in lines)
            matched = re.fullmatch(pattern, text)
            if matched:
                results.append(int(matched[1]))
        return results[0] if len(results) >= 2 and len(set(results)) == 1 else None

    def ratio(self, im, rect, *, bright=False):
        """Read the live owned/required pair. Never substitute a saved balance."""
        region = SimpleNamespace(pixels=patch(im, rect), rect=tuple(v * 2 for v in rect))
        passes = (
            ((2, 225), (2, 205), (3, 220), (3, 235))
            if bright
            else ((2, None), (3, None), (4, None), (3, 130))
        )
        results = []
        for scale, threshold in passes:
            lines = asyncio.run(
                self.ocr.read(region, scale=scale, threshold=threshold, invert=True)
            )
            text = "".join("".join(line.text.split()) for line in lines)
            match = re.fullmatch(r"([0-9]{1,5})/([1-9][0-9]{0,3})", text)
            if match:
                results.append(tuple(map(int, match.groups())))
        if len(results) >= 2 and len(set(results)) == 1:
            return list(results[0])
        return None
