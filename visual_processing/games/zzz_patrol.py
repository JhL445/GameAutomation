"""3.4 CN, 1080p. Match reviewed prompts and count occupied stat cells."""

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from visual_processing.weights import MODELS, load_bank


def crop(im, rect):
    x, y, r, b = rect
    return im[2 * y : 2 * b, 2 * x : 2 * r, :3]


def score(im, rect, template):
    import cv2

    return float(cv2.matchTemplate(crop(im, rect), template, cv2.TM_CCOEFF_NORMED).max())


@dataclass(frozen=True)
class Disc:
    series: str
    lines: int
    mark: str
    fingerprint: str


class PatrolVision:
    # Maps a semantic cue to its fixed region in the half-size preview.
    samples: ClassVar[dict] = {
        "target": (254, 135, 423, 191),
        "complete": (84, 162, 216, 217),
        "stage": (267, 264, 385, 293),
        "leader": (43, 23, 129, 53),
        "second": (291, 26, 318, 40),
        "third": (382, 26, 408, 40),
        "charge": (54, 55, 117, 72),
        "mission": (41, 158, 172, 219),
        "clear": (40, 336, 306, 416),
        "finish": (595, 498, 930, 532),
        "star": (318, 353, 363, 369),
        "wing": (318, 353, 369, 369),
        "level": (311, 144, 380, 161),
        "rank": (614, 185, 641, 209),
        "new": (310, 414, 382, 445),
        "discard": (310, 414, 382, 445),
        "unmarked": (413, 466, 543, 497),
        "marked": (413, 466, 543, 497),
    }

    def __init__(self, root=None, *, reviewed_four=False):
        self.samples = dict(type(self).samples)
        self.samples.update(slot4=(313, 163, 341, 191), def12=(316, 228, 473, 250))
        regions = {k: tuple(v * 2 for v in rect) for k, rect in self.samples.items()}
        folder = Path(root) if root is not None else MODELS / "zzz"
        bank = load_bank(folder / "patrol.npz", regions)
        self.templates = {k: a[0] for k, a in bank.items()}
        if not reviewed_four:
            self.templates.pop("slot4")
            self.templates.pop("def12")

    def matches(self, im, cue, threshold=0.93):
        return (
            im.shape[:2] == (1080, 1920)
            and score(im, self.samples[cue], self.templates[cue]) >= threshold
        )

    def training(self, im):
        """Only reuse the reviewed plan when all three F2 cues still agree."""
        if all(self.matches(im, key) for key in ("target", "complete", "stage")):
            return {"target": "挽昼", "completed": True, "stage": "扈从与私兵"}
        return None

    def party(self, im):
        if self.ready(im) and self.matches(im, "second", 0.90) and self.matches(im, "third", 0.90):
            return ("蕾米埃尔", "菲欧娜", "维琳娜")
        return None

    def ready(self, im):
        return (
            self.matches(im, "leader", 0.87)
            and self.matches(im, "charge", 0.82)
            and self.matches(im, "mission", 0.78)
        )

    def cleared(self, im):
        return self.matches(im, "clear", 0.86) and self.matches(im, "finish", 0.93)

    @staticmethod
    def gold(im, index):
        # Only the first two visible rows. Avoid the quantity / bonus label.
        import numpy as np

        if not 0 <= index < 8:
            raise ValueError(index)
        x, y = 692 + 63 * (index % 4), 270 + 80 * (index // 4)
        band = crop(im, (x - 17, y - 4, x + 17, y + 4))
        b, g, r = band.transpose(2, 0, 1)
        return bool(np.mean((r > 200) & (g > 128) & (b < 100)) > 0.28)

    @staticmethod
    def count(im):
        import numpy as np

        occupied = []
        for y in (286, 313):
            for x in (318, 489):
                patch = crop(im, (x, y - 9, x + 153, y + 9))
                n = int(np.sum(patch.min(axis=2) > 160))
                if 0 < n < 90:
                    return None
                occupied.append(n > 0)
        return {(True, True, True, False): 3, (True,) * 4: 4}.get(tuple(occupied))

    def attributes(self, im):
        # First verified four-line case. Read slot and main independently.
        if (
            "slot4" in self.templates
            and self.matches(im, "slot4", 0.98)
            and self.matches(im, "def12", 0.98)
        ):
            return {"slot": 4, "main": "def%"}
        return {}

    def detail(self, im):
        import cv2
        import numpy as np

        if not (self.matches(im, "rank") and self.matches(im, "level")):
            return None
        candidates = [s for s in ("star", "wing") if self.matches(im, s)]
        marks = [
            s
            for s, text in (("new", "unmarked"), ("discard", "marked"))
            if self.matches(im, s) and self.matches(im, text)
        ]
        lines = self.count(im)
        if len(candidates) != 1 or len(marks) != 1 or not lines:
            return None
        stats = crop(im, (309, 112, 650, 325))
        bits = cv2.resize(stats.min(axis=2), (96, 64), interpolation=cv2.INTER_AREA) > 120
        return Disc(candidates[0], lines, marks[0], np.packbits(bits).tobytes().hex())
