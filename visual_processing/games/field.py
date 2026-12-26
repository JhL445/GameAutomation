"""Reviewed, game-specific regions learned from local WGC traces."""

from visual_processing.demonstration import events, load_image
import json
from visual_processing.weights import MODELS, load_bank


def patch(image, rect):
    x, y, r, b = rect
    return image[2 * y : 2 * b, 2 * x : 2 * r, :3]


class Templates:
    def __init__(self, game, version, pack="field", root=None):
        self.game, self.version = game, version
        folder = root if root is not None else MODELS / game
        boxes = json.loads((folder / f"{pack}.json").read_text(encoding="utf8"))
        regions = {f"{k}_{i}": box for k, group in boxes.items() for i, box in enumerate(group)}
        weights = load_bank(folder / f"{pack}.npz", regions)
        # Spatial searches use the original 960x540 logical coordinate grid.
        self.templates = {
            int(k) if k.isdecimal() else k: [
                (tuple(v // 2 for v in box), weights[f"{k}_{i}"][0]) for i, box in enumerate(group)
            ]
            for k, group in boxes.items()
        }

    def score(self, image, key):
        import cv2

        if image.shape[:2] != (1080, 1920) or not self.templates.get(key):
            return -1
        return min(
            float(cv2.matchTemplate(patch(image, r), p, cv2.TM_CCOEFF_NORMED)[0, 0])
            for r, p in self.templates[key]
        )

    def accepted_score(self, image, key, threshold):
        """Exact minimum for a passing page. One failed anchor rules it out."""
        import cv2

        if image.shape[:2] != (1080, 1920) or not self.templates.get(key):
            return -1.0
        minimum = 1.0
        for rect, template in self.templates[key]:
            value = float(
                cv2.matchTemplate(patch(image, rect), template, cv2.TM_CCOEFF_NORMED)[0, 0]
            )
            if not value >= threshold:
                return -1.0
            minimum = min(minimum, value)
        return minimum

    def match(self, image, key, threshold=0.87):
        if getattr(self, "game", None) in ("wuthering", "zzz", "genshin", "nte"):
            return self.accepted_score(image, key, threshold) >= threshold
        return self.score(image, key) >= threshold


class SampleTemplates(Templates):
    """Optional site-local cues. No examples or frame records are shipped."""

    def __init__(self, root, game, version, specs):
        self.game, self.version = game, version
        self.templates = {}
        for key, (sample, *boxes) in specs.items():
            folder = root / sample
            log = events(folder)
            if (
                log[0]["game"] != game
                or log[0]["version"] != version
                or log[0]["source"] != "codex"
            ):
                raise ValueError("Unexpected training trace")
            frame = next(e for e in log if e["event"] == "frame")
            if not frame["input_ready"] or not frame["frame"]["is_foreground"]:
                raise ValueError("Unsafe reference")
            im = load_image(folder, frame)
            self.templates[key] = [(r, patch(im, r).copy()) for r in boxes]
