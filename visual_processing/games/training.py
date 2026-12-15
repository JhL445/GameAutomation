"""Known Simplified Chinese training-plan observations. Keep F1 separate from the active character."""

from .field import Templates


class Training(Templates):
    def __init__(self, root=None):
        super().__init__("genshin", "7.2.0", "policy", root)

    def target(self, im):
        if self.match(im, "LIST", 0.95) and self.match(im, "MITYA", 0.95):
            return {"name": "米提亚", "source": "training_plan", "count": 1}
        return None

    def talent(self, im):
        """Only report material pairs confirmed on this screen."""
        from .resource import Counter

        if not self.match(im, "LEVEL", 0.93):
            return None
        reader = Counter()
        boxes = ((70, 464, 113, 475), (123, 464, 163, 475), (174, 464, 215, 475))
        amounts = [reader.ratio(im, box, bright=True) for box in boxes]
        return {"materials": amounts} if all(amounts) else None

    def artifact(self, im):
        # Individual rolls and equipment ownership require independent evidence.
        if all(self.match(im, key, 0.91) for key in ("ZERO", "CROWN", "UNMARKED")):
            return {
                "set": "影中沉凝的幻灭",
                "slot": "理之冠",
                "level": 0,
                "stars": 5,
                "preview_visible": self.match(im, "PREVIEW", 0.9),
            }
        return None
