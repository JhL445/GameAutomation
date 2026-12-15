"""Wuthering Waves 3.8.0 simplified Chinese, UHD bundle, 1080p."""

from .field import Templates, patch

# Fixed locations, never per-account counts.
MATERIAL_ROWS = (
    (555, 152, 586, 167),
    (612, 152, 642, 167),
    (669, 152, 699, 167),
    (732, 152, 757, 167),
)


class Wuthering(Templates):
    def __init__(self, root=None):
        super().__init__("wuthering", "3.8.0", "field", root)

    def match(self, image, key, threshold=0.87):
        if key == "WORLD" and super().match(image, "CITY", threshold):
            return True
        if key == "SUPPORTED_TARGET":
            target = self.target(image)
            if not target or not target["gold"]:
                return False
            owned, required = target["gold"]
            return owned < required
        if key == "GUIDE" and super().match(image, "PAGE", threshold):
            return True
        return super().match(image, key, threshold)

    def daily(self, im):
        completed = self.match(im, "DAILY", 0.92)
        return {
            "game": self.game,
            "complete": True if completed else None,
            "claimed_tiers": 5 if completed else None,
        }

    def party(self, im, *, hud=False):
        if self.match(im, "START_PARTY" if hud else "ROSTER", 0.90):
            return ("ash_lead", "锁暝", "莉莉")
        return None

    def target(self, im):
        if not self.match(im, "LILY", 0.91):
            return None
        from .resource import Counter

        reader = Counter()
        amounts = [reader.ratio(im, rect) for rect in MATERIAL_ROWS]
        return {
            "name": "莉莉",
            "source": "training_target",
            "domain": "余烬终课",
            "fillable": True if self.match(im, "FILLABLE", 0.93) else None,
            "echo": {"set": "茜染怀想之花", "domain": "沉心域无音区", "lead": "解形煞"}
            if self.match(im, "FLOWER", 0.94)
            else None,
            "gold": amounts[-1],
            "green_blue_purple": [a[0] for a in amounts[:3]] if all(amounts[:3]) else None,
        }

    def chest(self, im):
        import cv2

        if self.read(im)[0] != "CLEAR":
            return None
        region = patch(im, (156, 40, 807, 440))
        marker = self.templates["CHEST"][0][1]
        score = cv2.matchTemplate(
            cv2.cvtColor(region, cv2.COLOR_BGR2GRAY),
            cv2.cvtColor(marker, cv2.COLOR_BGR2GRAY),
            cv2.TM_CCOEFF_NORMED,
        )
        _, best, _, (x, y) = cv2.minMaxLoc(score)
        if best < 0.79:
            return None
        return x // 2 + 164, y // 2 + 48

    def payment(self, im, ocr):
        if not self.match(im, "PAY", 0.92) or not self.match(im, "SINGLE", 0.92):
            return None
        balance = ocr.read(im, (686, 19, 777, 45), r"([0-9]{1,3})/240")
        cost = ocr.read(im, (260, 326, 294, 351), r"(40)")
        if balance is not None and cost == 40 and cost <= balance <= 240:
            return balance
        return None

    def slot(self, im):
        if im.shape[:2] != (1080, 1920):
            return None
        counts = [
            int((patch(im, (868, y - 4, 877, y + 4)).min(axis=2) > 185).sum())
            for y in (111, 177, 243)
        ]
        if sum(n > 175 for n in counts) != 2 or min(counts) > 80:
            return None
        i = counts.index(min(counts)) + 1
        return i if self.match(im, i, 0.72) else None

    def read(self, im):
        slot = self.slot(im)
        if self.match(im, "CLEAR", 0.77) and not self.match(im, "CLOCK", 0.7):
            return "CLEAR", None
        if self.match(im, "START", 0.79):
            return "START", slot
        if self.match(im, "CLOCK", 0.65) and self.match(im, "FIGHT", 0.56):
            if self.match(im, "ECHO", 0.79):
                return "ECHO", None
            if slot and self.match(im, "HUD", 0.65):
                return "FIGHT", slot
        return None, slot
