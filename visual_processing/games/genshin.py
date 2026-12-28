"""Chinese PC 7.2.0. One reviewed party and one domain."""

from .field import Templates
from .genshin_menu import ENTRY, blessing, handbook, login, login_anchors
from .menu_ocr import for_image


def entry_prompt(image, reader, entry):
    """Localize the Chinese CTA independently of the changing sidebar icons."""
    import asyncio
    from types import SimpleNamespace

    if image.shape[:2] != (1080, 1920):
        return None
    if not login_anchors(image, entry):
        return None
    box = (825, 986, 1090, 1048)
    roi = SimpleNamespace(rect=box, pixels=image[986:1048, 825:1090, :3])
    lines = asyncio.run(reader.read(roi, scale=2))
    if len(lines) != 1 or "".join(lines[0].text.split()) != "点击进入":
        return login(for_image(image), entry)
    return {"text": "点击进入", "box_client": tuple(lines[0].box_client)}


def blessing_prompt(image, reader):
    """A free daily Welkin prompt requires both its CTA and the remaining-days line."""
    import asyncio
    import re
    from types import SimpleNamespace

    if image.shape[:2] != (1080, 1920):
        return None
    roi = SimpleNamespace(rect=(699, 789, 1198, 953), pixels=image[789:953, 699:1198, :3])
    lines = asyncio.run(reader.read(roi, scale=2))
    if len(lines) != 2:
        return blessing(for_image(image))
    action, duration = ["".join(line.text.split()) for line in lines]
    if action != "点击领取今日空月祝福奖励" or not re.fullmatch(r"剩余[0-9]{1,3}天", duration):
        return blessing(for_image(image))
    return {
        "text": action,
        "box_client": tuple(lines[0].box_client),
        "duration": duration,
        "duration_box": tuple(lines[1].box_client),
    }


class Genshin(Templates):
    def _world_icons(self, image):
        if image.shape[:2] != (1080, 1920):
            return False
        import cv2

        from .field import patch

        # Ignore the rotating event shortcut. The Paimon, book and inventory
        # controls must still agree independently before opening the guide.
        (left, avatar), (right, icons) = self.templates["WORLD"]
        region = patch(image, right)
        face = patch(image, left)
        portrait = cv2.matchTemplate(face, avatar, cv2.TM_CCOEFF_NORMED)[0, 0]
        if not portrait >= 0.85:
            return False
        if portrait >= 0.90 and all(
            cv2.matchTemplate(region[:, x : x + 48], icons[:, x : x + 48], cv2.TM_CCOEFF_NORMED)[
                0, 0
            ]
            >= 0.81
            for x in (100, 150, 200, 250)
        ):
            return True
        # 7.3 notification dots and the FPS overlay can obscure the top edge.
        # Require a bright Paimon portrait and independent icon interiors.
        if (face.min(axis=2) >= 228).mean() < 0.05:
            return False

        def inner_score(x):
            def core(a):
                return cv2.cvtColor(a[14:51, x : x + 37], cv2.COLOR_BGR2GRAY)

            return cv2.matchTemplate(core(region), core(icons), cv2.TM_CCOEFF_NORMED)[0, 0]

        if portrait < 0.90:
            # A bright sky weakens the portrait correlation. Compensate with
            # the portrait silhouette and *all* five independent HUD icons.
            return 0.38 <= (face.min(axis=2) >= 228).mean() <= 0.62 and all(
                inner_score(x) >= 0.88 for x in (105, 158, 210, 260, 315)
            )
        return (
            inner_score(260) >= 0.91
            and sum(inner_score(x) >= 0.80 for x in (105, 158, 210, 315)) >= 2
        )

    def __init__(self, root=None):
        super().__init__("genshin", "7.2.0", "field", root)

    def load_entry(self, root):
        """Load only locally verified login anchors, separate from the public field model."""
        from .field import SampleTemplates

        if (root / ENTRY[0]).is_dir():
            bank = SampleTemplates(root, self.game, self.version, {"LOGIN": ENTRY})
            self.templates["LOGIN"] = bank.templates["LOGIN"]

    def match(self, image, key, threshold=0.87):
        if key == "WORLD" and threshold <= 0.88 and self._world_icons(image):
            return True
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
        if super().match(image, key, threshold):
            return True
        if key == "PAGE" and threshold <= 0.90 and image.shape[:2] == (1080, 1920):
            return self._unclaimed_page(image)
        return False

    def _unclaimed_page(self, image):
        """Identify the page independently of the completed 4/4 reference."""
        from types import SimpleNamespace
        import cv2
        from .field import patch

        anchors = self.templates["PAGE"]
        if len(anchors) != 3 or not all(
            cv2.matchTemplate(patch(image, rect), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= minimum
            for (rect, ref), minimum in zip(anchors, (0.94, 0.68, 0.90))
        ):
            return False
        result = SimpleNamespace(facts={}, issues=[])
        handbook(for_image(image), result)
        return (
            not result.issues
            and "resin_counter" in result.facts
            and result.facts.get("commission_counter") in ("0/4", "1/4", "2/4", "3/4")
        )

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
        if len(active) == 1:
            return active[0]
        if active or im.shape[:2] != (1080, 1920):
            return None
        # The Steel roster has a different third portrait. On the battle HUD
        # the active number key alone loses its white background.
        keys = [im[y - 9 : y + 9, 1860:1884, :3].min(2).mean() for y in (276, 366, 458, 549)]
        first, second = sorted(keys)[:2]
        if 55 < first < 198 and second > 204 and second - first >= 26:
            return keys.index(first) + 1
        from .genshin_marks import slot_contrast

        return slot_contrast(im)

    def after_clear(self, im, *, evidence=None):
        import cv2

        from .field import patch

        if self.match(im, "TIMER", 0.67):
            if evidence is not None:
                evidence.update(reject="combat_timer")
            return False

        def yellow(im):
            a = im.astype("float32")
            return a[:, :, 2] - a[:, :, 0]

        ref = self.templates["FINISHED"][0][1]
        search = patch(im, (446, 466, 555, 495))
        _, score, _, (x, y) = cv2.minMaxLoc(
            cv2.matchTemplate(yellow(search), yellow(ref), cv2.TM_CCOEFF_NORMED)
        )
        if evidence is not None:
            evidence.update(
                countdown=round(score, 4),
                location=(x, y),
                toolbar=round(self.score(im, "INSIDE"), 4),
            )
        if score <= 0.68:
            return False
        if self.match(im, "INSIDE", 0.43):
            return True
        # The bright sky can wash out the top-right toolbar. Require a
        # strongly matched, illuminated countdown and the independent exit
        # icon. Dimmed text behind the resin modal must never restart motion.
        if score < 0.80 or abs(y - 16) > 3 or not 22 <= x <= 46:
            return False
        text = search[y : y + ref.shape[0], x : x + ref.shape[1]]
        ink = ((yellow(text) > 72) & (text[:, :, 1] > 128)).mean()
        box, exit_icon = self.templates["INSIDE"][0]
        icon_score = cv2.matchTemplate(patch(im, box), exit_icon, cv2.TM_CCOEFF_NORMED)[0, 0]
        if evidence is not None:
            evidence.update(ink=round(float(ink), 4), exit_icon=round(float(icon_score), 4))
        # On snow a live countdown can score .81 although the saved JPEG
        # scores .89. Only accept the weaker band with a sharper exit icon.
        return bool(0.27 <= ink <= 0.80 and icon_score >= (0.62 if score >= 0.82 else 0.80))

    def seek_diagnostics(self, pair):
        """Keep raw HUD evidence when the archived JPEG may replay differently."""
        readings = []
        for f in pair:
            evidence = {"frame_id": f.frame_id}
            evidence["clear"] = self.after_clear(f.pixels, evidence=evidence)
            readings.append(evidence)
        return readings

    def trunk(self, im, *, scale=1):
        import cv2
        import numpy as np

        # The slower retry doubles both axes. The steering controller
        # always receives coordinates on the same 960-wide reference.
        if scale not in (1, 2):
            raise ValueError("unsupported tree search scale")
        small = cv2.resize(im[:664, :, :3], (480 * scale, 166 * scale))
        h, s, v = cv2.split(cv2.cvtColor(small, cv2.COLOR_BGR2HSV))
        mask = ((h <= 27) & (h >= 5) & (s < 77) & (s > 7) & (v > 138)).astype("uint8")
        opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((4 * scale,) * 2, np.uint8))
        stats = cv2.connectedComponentsWithStats(opened)[2]
        candidates = [
            (area, (x * 2 + w) // scale)
            for x, y, w, height, area in stats[1:]
            if area > 300 * scale**2
            and y < 48 * scale
            and height > 26 * scale
            and w < height * 1.4
            and 80 * scale < x * 2 + w < 880 * scale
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
