"""Visual observations for one reviewed HIA preset. Full-size Chinese client."""

import asyncio
import re

from visual_processing import Region, WindowsOCR

from .zzz_patrol import crop, score

# Two or more independent regions per scene. Do not use the shifting enemy count
# or animation colors as a proxy for completion.
AREAS = {
    "EXP_4": (
        (54, 354, 219, 440),
        (426, 74, 535, 96),
        (761, 11, 882, 39),
        (181, 502, 310, 528),
        (805, 500, 927, 529),
        (773, 508, 801, 521),
        *((x, 125, x + 124, 290) for x in (76, 245, 415, 585, 754)),
    ),
    "YIXUAN_TEAM": (
        (85, 446, 209, 464),
        (323, 446, 434, 464),
        (562, 446, 690, 464),
        (820, 503, 914, 526),
        (768, 507, 798, 522),
    ),
    "YIXUAN": ((40, 24, 126, 51), (286, 23, 321, 42), (378, 23, 414, 42), (766, 469, 798, 500)),
    "MATERIAL_CLEAR": (
        (365, 84, 596, 134),
        (43, 335, 304, 417),
        (668, 259, 780, 307),
        (783, 504, 914, 528),
        (42, 179, 302, 276),
    ),
}


PARTY_AREAS = {
    "FUFU": AREAS["YIXUAN"],
    "LUCIA": AREAS["YIXUAN"],
}


def sufficient(image, scene):
    # Cost /100 is matched separately. Require a white three-digit numerator.
    # A red insufficient balance, low-digit amount or partial read must abstain.
    left, right = (1504, 1546) if scene == "EXP_4" else (1488, 1534)
    ink = image[1019:1039, left:right, :3].min(axis=2) > 170
    return all(part.sum() > 36 for part in (ink[:, :13], ink[:, 14:27], ink[:, 28:]))


class SimulatorVision:
    def __init__(self, bank):
        self.bank = bank

    @classmethod
    def fit(cls, samples):
        import numpy as np

        bank = {}
        for label, boxes in AREAS.items():
            for i, box in enumerate(boxes):
                bank[f"{label}_{i}"] = np.stack([crop(im, box) for im in samples[label]])
        return cls(bank)

    @classmethod
    def load(cls, path):
        from visual_processing.weights import load_bank

        regions = {
            f"{k}_{i}": tuple(v * 2 for v in box)
            for k, boxes in (AREAS | PARTY_AREAS).items()
            for i, box in enumerate(boxes)
        }
        return cls(load_bank(path, regions))

    def party(self, image):
        # YIXUAN_TEAM includes all three ordered card labels.
        if self.read(image) == "YIXUAN_TEAM":
            return ("仪玄", "橘福福", "卢西娅")
        return None

    def read(self, image):
        if image.shape[:2] != (1080, 1920):
            return None
        for label, boxes in (AREAS | PARTY_AREAS).items():
            if f"{label}_0" not in self.bank:
                continue
            threshold = 0.78 if label in ("YIXUAN", "FUFU", "LUCIA") else 0.9
            if not all(
                max(score(image, rect, t) for t in self.bank[f"{label}_{i}"]) >= threshold
                for i, rect in enumerate(boxes)
            ):
                continue
            if (
                label in ("YIXUAN", "FUFU", "LUCIA")
                and score(image, boxes[0], self.bank[f"{label}_0"][0]) < 0.9
            ):
                continue
            if label in ("EXP_4", "YIXUAN_TEAM") and not sufficient(image, label):
                return "CHECK_POWER"
            return label
        return None


def ultimate_ready(image):
    """The filled Q icon pulses. Gray after use, orange when available."""
    q = crop(image, (871, 396, 907, 430))
    b, g, r = q.transpose(2, 0, 1)
    fraction = ((r > 180) & (g > 75) & (b < 125)).mean()
    if fraction > 0.085:
        return True
    return False if fraction < 0.04 else None


def read_rewards(frame):
    """Do not automatically acknowledge a result with unverified quantities."""
    area = Region(frame, (1320, 614, 1570, 676))
    ocr = WindowsOCR()
    counts = []
    for scale in (3, 4):
        lines = asyncio.run(ocr.read(area, scale=scale, threshold=130, language="en-US"))
        values = " ".join(line.text for line in lines).split()
        if len(values) != 2 or not all(re.fullmatch(r"1[5-9]|20", v) for v in values):
            return None
        counts.append(list(map(int, values)))
    return (
        dict(zip(("资深调查员记录", "正式调查员记录"), counts[0]))
        if counts[0] == counts[1]
        else None
    )
