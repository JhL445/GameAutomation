"""3.4 CN, 1080p. Match reviewed prompts and count occupied stat cells."""

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from visual_processing.demonstration import events, load_image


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
    # Training manifest for the reviewed first ordinary battle. No replay frame
    # is ever used as input to the controller.
    samples: ClassVar[dict] = {
        "target": (36, (254, 135, 423, 191)),
        "complete": (36, (84, 162, 216, 217)),
        "stage": (36, (267, 264, 385, 293)),
        "leader": (46, (43, 23, 129, 53)),
        "second": (46, (291, 26, 318, 40)),
        "third": (46, (382, 26, 408, 40)),
        "charge": (46, (54, 55, 117, 72)),
        "mission": (46, (41, 158, 172, 219)),
        "clear": (48, (40, 336, 306, 416)),
        "finish": (48, (595, 498, 930, 532)),
        "star": (49, (318, 353, 363, 369)),
        "wing": (52, (318, 353, 369, 369)),
        "level": (49, (311, 144, 380, 161)),
        "rank": (49, (614, 185, 641, 209)),
        "new": (49, (310, 414, 382, 445)),
        "discard": (50, (310, 414, 382, 445)),
        "unmarked": (49, (413, 466, 543, 497)),
        "marked": (50, (413, 466, 543, 497)),
    }

    def __init__(self, root=None, *, reviewed_four=False):
        if root is None:
            from visual_processing.weights import MODELS, load_bank

            self.root = MODELS / "zzz"
            self.stats = None
            self.samples = dict(type(self).samples)
            self.samples.update(slot4=(64, (313, 163, 341, 191)), def12=(64, (316, 228, 473, 250)))
            bank = load_bank(
                self.root / "patrol.npz",
                {k: tuple(2 * v for v in r) for k, (_, r) in self.samples.items()},
            )
            self.templates = {k: a[0] for k, a in bank.items()}
            if not reviewed_four:
                for key in ("slot4", "def12"):
                    del self.templates[key]
                    del self.samples[key]
            return
        self.samples = dict(type(self).samples)
        self.root = Path(root)
        self.stats = None
        if reviewed_four:
            self.samples.update(slot4=(64, (313, 163, 341, 191)), def12=(64, (316, 228, 473, 250)))
        self.templates = {}
        for name, (idx, rect) in self.samples.items():
            path = Path(root) / f"b{idx}"
            log = events(path)
            if (log[0].get("game"), log[0].get("version"), log[0].get("source")) != (
                "zzz",
                "3.4.0",
                "codex",
            ):
                raise ValueError("样本来源不符")
            frame = next(e for e in log if e["event"] == "frame")
            self.templates[name] = crop(load_image(path, frame), rect).copy()

    def matches(self, im, cue, threshold=0.93):
        return (
            im.shape[:2] == (1080, 1920)
            and score(im, self.samples[cue][1], self.templates[cue]) >= threshold
        )

    def training(self, im):
        """Only reuse the reviewed plan when all three F2 cues still agree."""
        if not all(self.matches(im, key) for key in ("target", "complete")):
            return None
        # The double-drop badge moves the whole title by 34 reference pixels.
        # Match the full name only at those two calibrated offsets.
        title = self.templates["stage"][:, 70:224, :]
        if self.matches(im, "stage") or score(im, (268, 264, 345, 293), title) >= 0.93:
            return {"target": "挽昼", "completed": True, "stage": "扈从与私兵"}
        return None

    def party(self, im):
        if self.ready(im) and self.matches(im, "second", 0.90) and self.matches(im, "third", 0.90):
            return ("蕾米埃尔", "菲欧妮", "维琳娜")
        return None

    def ready(self, im):
        return (
            self.matches(im, "leader", 0.87)
            and self.matches(im, "charge", 0.82)
            and self.matches(im, "mission", 0.78)
        )

    def cleared(self, im):
        return self.matches(im, "clear", 0.86) and self.matches(im, "finish", 0.93)

    def finish_only(self, im):
        """The shaded repeat button changes the joint template. Never authorize a repeat here."""
        from .menu_ocr import for_image

        return self.matches(im, "clear", 0.86) and list(
            for_image(im).candidates("finish", (1532, 973, 1850, 1079), ("light", 165))
        ) == ["完成"]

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

    def _stats(self):
        from .zzz_disc_stats import DiscStats

        if self.stats is None:
            self.stats = DiscStats(self.root)
        return self.stats

    def attributes(self, im, *, full=False):
        # A good off-main roll is protected, so always read every occupied cell.
        count = self.count(im)
        if count in (3, 4) and (self.root / "discs.json").is_file():
            series = [s for s in ("star", "wing") if self.matches(im, s)]
            if len(series) == 1:
                return self._stats().read(im, series[0], count)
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
        if (
            not marks and len(candidates) == 1 and lines and (self.root / "discs.json").is_file()
        ) and self._stats().locked(im):
            marks.append("lock")
        if len(candidates) != 1 or len(marks) != 1 or not lines:
            return None
        stats = crop(im, (309, 112, 650, 325))
        bits = cv2.resize(stats.min(axis=2), (96, 64), interpolation=cv2.INTER_AREA) > 120
        return Disc(candidates[0], lines, marks[0], np.packbits(bits).tobytes().hex())
