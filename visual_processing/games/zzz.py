"""Chinese ZZZ, 1920x1080. Local multi-region template classifier."""

from __future__ import annotations

from dataclasses import asdict, dataclass

# Each region names a visual cue to learn, in a 960x540 preview.
# Stronger conditions for dialogs, the daily bar and mutable shop inventory.
DAILY = (448, 73, 534, 105)
GO = (427, 420, 533, 447)
TALK = (195, 414, 259, 510)
CONFIRM = (408, 348, 550, 383)
WRENCH = (894, 352, 925, 386)
ENTER = (443, 435, 516, 451)
HUD = (670, 16, 796, 76)
CUES = {
    "ENTRY": [ENTER],
    "READY": [ENTER, WRENCH],
    "MONTHLY": [(361, 209, 451, 230), (369, 313, 430, 337)],
    "WORLD": [HUD, (701, 460, 868, 526)],
    "DAILY_START": [DAILY, (416, 239, 509, 258), GO],
    "DAILY_200": [DAILY, (415, 238, 543, 270), GO],
    "DAILY_300": [DAILY, (416, 236, 547, 264), GO],
    "CAFE_COUNTER": [(42, 96, 151, 119), HUD],
    "CAFE_DIALOG": [(428, 396, 527, 420), TALK],
    "CAFE_CHOICES": [(716, 280, 845, 309), (718, 320, 851, 386)],
    "COFFEE_REWARD": [(446, 226, 514, 323), CONFIRM],
    "BOX_COUNTER": [(42, 97, 150, 118), HUD],
    "FREE_BOX": [(609, 476, 776, 498), (647, 212, 733, 285)],
    "BOX_REVEAL": [(395, 478, 564, 497), (344, 304, 616, 379)],
    "BOX_HALF": [(396, 478, 564, 497), (346, 220, 612, 299)],
    "BOX_REWARD": [(454, 201, 507, 224), CONFIRM],
    "CARD": [(414, 415, 547, 450), (858, 461, 959, 496)],
    "SOLD": [(619, 472, 762, 501), (644, 208, 739, 285)],
    "STORE_COUNTER": [(70, 199, 166, 270), (418, 125, 461, 170), HUD],
    "STORE_DIALOG": [(441, 397, 520, 420), TALK],
    "STORE_CHOICES": [(717, 318, 819, 348), (718, 356, 809, 386)],
    "STORE_YESTERDAY": [(260, 107, 344, 144), (656, 98, 708, 138)],
    "STORE_EMPTY": [(412, 280, 497, 306), (425, 350, 478, 400)],
    "PROMOTER": [(30, 497, 119, 531), (766, 495, 919, 536)],
    "NEED_TAPES": [(406, 144, 496, 172), (553, 340, 629, 411)],
    "TAPES": [(630, 498, 770, 532), (26, 497, 147, 531)],
    "READY_STORE": [(751, 467, 908, 502), (408, 145, 500, 171)],
    "CONFIRM_STORE": [(420, 248, 540, 277), (329, 297, 629, 330)],
    "OPENED": [(393, 246, 561, 281), (406, 296, 551, 335)],
    "DAILY_FULL": [DAILY, (761, 161, 811, 175)],
    "DAILY_REWARD": [(345, 229, 406, 324), CONFIRM],
    "DONE": [DAILY] + [(x - 12, 138, x + 12, 159) for x in (375, 511, 648, 785)],
}
POINTS = {"DAILY_START": 100, "DAILY_200": 200, "DAILY_300": 300, "DAILY_FULL": 400, "DONE": 400}


@dataclass(frozen=True)
class Reading:
    scene: str
    score: float
    facts: dict

    def json(self):
        return dict(schema="zzz-observation/v1", game="zzz", **asdict(self))


def preview(pixels):
    import cv2

    if pixels.shape[:2] != (1080, 1920):
        raise ValueError("ZZZ 仅验收 1920×1080 客户区")
    return cv2.resize(pixels[:, :, :3], (960, 540))


def crop(im, box, pad=0):
    x, y, r, b = box
    return im[max(y - pad, 0) : b + pad, max(x - pad, 0) : r + pad]


class Vision:
    def __init__(self, data, region=None, *, keycaps=False):
        self.data = data
        # The region belongs to this device. It is never saved by fit/save.
        self.region = region
        self.keycaps = keycaps

    @classmethod
    def fit(cls, samples):
        import cv2
        import numpy as np

        by_label = {}
        for label, image in samples:
            if label == "MONTHLY" and image.shape[:2] == (540, 960):
                # Allow half-size monthly reward previews.
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = cv2.cvtColor(preview(image), cv2.COLOR_BGR2GRAY)
            for j, box in enumerate(CUES[label]):
                by_label.setdefault(f"{label}_{j}", []).append(crop(gray, box).copy())
        return cls({k: np.stack(v) for k, v in by_label.items()})

    def save(self, path):
        import numpy as np
        from visual_processing.weights import encode

        np.savez_compressed(path, **{key: encode(value) for key, value in self.data.items()})

    @classmethod
    def load(cls, path, *, local_region=None, keycaps=False):
        from visual_processing.weights import load_bank

        regions = {f"{k}_{i}": box for k, boxes in CUES.items() for i, box in enumerate(boxes)}
        region = None
        if local_region is not None and local_region.is_file():
            region = load_bank(local_region, {"region": (442, 485, 519, 512)})["region"][0]
        return cls(load_bank(path, regions), region, keycaps=keycaps)

    def login_variant(self, pixels):
        """Require the user's separately calibrated region for alternate login text."""
        import cv2
        from .menu_ocr import for_image
        from .zzz_menu import login_text

        if self.region is None:
            return None
        gray = cv2.cvtColor(preview(pixels), cv2.COLOR_BGR2GRAY)
        tile = crop(gray, (442, 485, 519, 512), 3)
        if cv2.matchTemplate(tile, self.region, cv2.TM_CCOEFF_NORMED).max() >= 0.94:
            return login_text(for_image(pixels))
        return None

    def scores(self, pixels):
        import cv2

        im = preview(pixels)
        gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        scores = {}
        key_score = None
        daily_header = None
        for label, regions in CUES.items():
            score = 1.0
            for j, box in enumerate(regions):
                view = crop(gray, box, 14 if label == "STORE_COUNTER" else 3)
                templates = self.data.get(f"{label}_{j}", ())
                value = max(
                    (
                        float(cv2.matchTemplate(view, t, cv2.TM_CCOEFF_NORMED).max())
                        for t in templates
                    ),
                    default=0.0,
                )
                if self.keycaps and box == DAILY and 0.45 <= value < 0.77:
                    # Substitute the tab header only. Neither the red tier
                    # notifier nor checkmarks, task text or totals are masked.
                    if daily_header is None:
                        from ..navigation_badges import support

                        hit = support("zzz", "DAILY", pixels)
                        daily_header = hit.filtered if hit else 0.0
                    value = max(value, daily_header)
                if self.keycaps and box == HUD and value < 0.77:
                    # Check all three keycap interiors. After area downsampling
                    # their top/bottom edge pixels can pick up moving scenery.
                    # Do not relax the independent second cue or threshold.
                    if key_score is None:
                        block = crop(gray, HUD)
                        key_score = max(
                            (
                                min(
                                    float(
                                        cv2.matchTemplate(
                                            block[41:52, x : x + 22],
                                            t[41:52, x : x + 22],
                                            cv2.TM_CCOEFF_NORMED,
                                        )[0, 0]
                                    )
                                    for x in (9, 53, 97)
                                )
                                for t in self.data.get("WORLD_0", ())
                            ),
                            default=0.0,
                        )
                    if key_score >= 0.92:
                        value = key_score
                score = min(score, value)
                if score < 0.45:
                    break
            scores[label] = score
        # Without a local region check, let the user handle server selection.
        if self.region is None:
            scores["ENTRY"] = 0.0
        elif scores["ENTRY"] >= 0.77:
            area = crop(gray, (442, 485, 519, 512), 3)
            scores["ENTRY"] = min(
                scores["ENTRY"],
                float(cv2.matchTemplate(area, self.region, cv2.TM_CCOEFF_NORMED).max()),
            )
        # Green connectors count completed tiers. A red badge and four ticks
        # distinguish the claim button from the completed page.
        green = sum(
            float(
                (
                    im[145:153, x : x + 36, 1].astype("int16") - im[145:153, x : x + 36, 2] > 35
                ).mean()
            )
            > 0.7
            for x in (423, 559, 694)
        )
        red = crop(im, (763, 117, 788, 145))
        badge = ((red[:, :, 2] > 170) & (red[:, :, 1] < 85)).sum() > 16
        for label, count in POINTS.items():
            if count != (green + 1) * 100 or (count == 400 and badge != (label == "DAILY_FULL")):
                scores[label] = 0.0
        # A selected promoter, three loaded tapes and the store title must
        # be visually distinct from the empty-slot screen.
        slots = crop(im, (532, 312, 882, 440))
        if (slots.max(axis=2).astype("int16") - slots.min(axis=2) > 28).mean() < 0.15:
            scores["READY_STORE"] = 0.0
        return scores

    def cafe_turn(self, pixels):
        """The speaker and continue chevron stay fixed when the greeting changes."""
        import cv2

        if pixels.shape[:2] != (1080, 1920):
            return False
        box = CUES["CAFE_DIALOG"][0]
        block = crop(cv2.cvtColor(preview(pixels), cv2.COLOR_BGR2GRAY), box, 3)
        if not any(
            cv2.matchTemplate(block, t, cv2.TM_CCOEFF_NORMED).max() >= 0.93
            for t in self.data.get("CAFE_DIALOG_0", ())
        ):
            return False
        if (pixels[953:1002, 959:1040, :3].max(axis=2) < 70).mean() < 0.88:
            return False
        mask = (pixels[975:1007, 1463:1508, :3].min(axis=2) > 220).astype("uint8")
        return any(
            5 <= x <= 23 and 5 <= y <= 10 and 9 <= w <= 14 and 17 <= h <= 22 and 90 <= area <= 185
            for x, y, w, h, area in cv2.connectedComponentsWithStats(mask)[2][1:]
        )

    def read(self, pixels):
        scores = self.scores(pixels)
        # More specific panels include the HUD or an earlier dialog underneath.
        for specific, base in (
            ("COFFEE_REWARD", "BOX_REWARD"),
            ("DAILY_REWARD", "BOX_REWARD"),
            ("CAFE_CHOICES", "CAFE_DIALOG"),
            ("STORE_CHOICES", "STORE_DIALOG"),
            ("READY", "ENTRY"),
        ):
            if scores[specific] >= 0.8:
                scores[base] = 0.0
        for label in ("CAFE_COUNTER", "BOX_COUNTER", "STORE_COUNTER"):
            if scores[label] > 0.72:
                scores["WORLD"] = 0.0
        if scores["NEED_TAPES"] >= 0.85:
            scores["READY_STORE"] = 0.0
        label, second = sorted(scores, key=scores.get, reverse=True)[:2]
        score = scores[label]
        threshold = {"WORLD": 0.69, "MONTHLY": 0.90}.get(label, 0.77)
        if score < threshold or score - scores[second] < 0.03:
            if score < 0.62 and scores["CAFE_CHOICES"] < 0.45 and self.cafe_turn(pixels):
                return Reading("CAFE_DIALOG", 0.93, {"cafe_continue": True})
            return Reading("UNKNOWN", round(score, 3), {})
        facts = {}
        if label in POINTS:
            facts["engagement"] = POINTS[label]
            facts["rewards_claimed"] = label == "DONE"
        return Reading(label, round(score, 3), facts)
