"""Chinese PC 7.2.0. One reviewed party and one domain."""

from .field import Templates


class Genshin(Templates):
    def __init__(self, root=None):
        super().__init__("genshin", "7.2.0", "field", root)

    def match(self, image, key, threshold=0.87):
        if key == "DOOR" and super().match(image, "FROST", threshold):
            return True
        if key == "DOOR" and image.shape[:2] == (1080, 1920):
            import cv2

            from .field import patch

            for (x, y, r, b), ref in self.templates[key]:
                search = patch(image, (x - 6, max(0, y - 18), r + 6, b + 18))
                if cv2.matchTemplate(search, ref, cv2.TM_CCOEFF_NORMED).max() < threshold:
                    return False
            return True
        return super().match(image, key, threshold)

    def party(self, im, *, hud=False):
        if hud:
            ok = self.match(im, "START_PARTY", 0.90)
        else:
            import cv2

            from .field import patch

            if im.shape[:2] != (1080, 1920):
                return None

            # The four name plates settle a few pixels apart during entry.
            def match_name(box, ref):
                x, y, r, b = box
                crop = patch(im, (x - 3, y - 3, r + 3, b + 3))

                def gray(a):
                    return cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)

                return cv2.matchTemplate(gray(crop), gray(ref), cv2.TM_CCOEFF_NORMED).max()

            scores = [match_name(box, ref) for box, ref in self.templates["ROSTER"]]
            ok = min(scores) > 0.68 and sum(scores) / len(scores) > 0.79
        return ("玛薇卡", "希诺宁", "奥黛塔", "米提亚") if ok else None

    def target(self, im):
        if self.match(im, "NONE", 0.94) and self.match(im, "GUIDE_ACTIVE", 0.90):
            return {"name": None, "materials_available": False, "reason": "guide_empty"}
        return None

    def daily(self, im):
        done = self.match(im, "DAILY", 0.91)
        return {
            "game": self.game,
            "complete": True if done else None,
            "commission_rewards": 4 if done else None,
            "bonus_claimed": True if done else None,
            "resin_progress": 120 if done and self.match(im, "RESIN120", 0.96) else None,
        }

    def slot(self, im):
        active = [i for i in range(1, 5) if self.match(im, i, 0.77)]
        return active[0] if len(active) == 1 else None

    def after_clear(self, im):
        import cv2

        from .field import patch

        if not self.match(im, "INSIDE", 0.43) or self.match(im, "TIMER", 0.67):
            return False

        def yellow(im):
            a = im.astype("float32")
            return a[:, :, 2] - a[:, :, 0]

        ref = self.templates["FINISHED"][0][1]
        search = patch(im, (446, 466, 555, 495))
        return cv2.matchTemplate(yellow(search), yellow(ref), cv2.TM_CCOEFF_NORMED).max() > 0.68

    def trunk(self, im):
        import cv2
        import numpy as np

        small = cv2.resize(im[:664, :, :3], (480, 166))
        h, s, v = cv2.split(cv2.cvtColor(small, cv2.COLOR_BGR2HSV))
        mask = ((h <= 27) & (h >= 5) & (s < 77) & (s > 7) & (v > 138)).astype("uint8")
        opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((4, 4), np.uint8))
        stats = cv2.connectedComponentsWithStats(opened)[2]
        candidates = [
            (area, x * 2 + w)
            for x, y, w, height, area in stats[1:]
            if area > 300 and y < 48 and height > 26 and w < height * 1.4 and 80 < x * 2 + w < 880
        ]
        return int(max(candidates)[1]) if candidates else None

    def resin(self, im, ocr):
        if not self.match(im, "RESIN", 0.93):
            return None
        n = ocr.read(im, (692, 12, 758, 35), r"([0-9]{1,3})/200")
        return n if n is not None and 40 <= n <= 200 else None

    def fighting(self, im):
        import cv2

        from .field import patch

        if not self.match(im, "TIMER", 0.69) or self.match(im, "ABORT", 0.85):
            return False

        def contrast(im):
            gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype("float32")
            return gray - cv2.GaussianBlur(gray, (9, 9), 2)

        def strokes(key):
            rect, ref = self.templates[key][0]
            return cv2.matchTemplate(
                contrast(patch(im, rect)), contrast(ref), cv2.TM_CCOEFF_NORMED
            )[0, 0]

        score = strokes("COUNT")
        # Bright backgrounds can wash out the tally. Require the other reviewed
        # text rendering and a strong timer as corroboration in the gray zone.
        return score > 0.60 or (
            score > 0.55 and self.match(im, "TIMER", 0.90) and strokes("KILLS") > 0.82
        )

    def read(self, im):
        if self.match(im, "CLEAR", 0.78):
            return "CLEAR", None
        slot = self.slot(im)
        if slot and self.match(im, "START") and self.match(im, "INSIDE", 0.72):
            return "START", slot
        if slot and self.fighting(im):
            return "FIGHT", slot
        return None, slot
