"""Simplified Chinese UHD. Keep training provenance separate from the live build."""

from .field import Templates, patch

ENTRY_REGIONS = ("b06", (444, 499, 516, 518), (389, 398, 571, 431), (890, 194, 930, 246))

# Both the interaction strip and the left-side reward label must match
# after CLEAR. The steering stop and the subsequent prompt use one cutoff.
REWARD_PROMPT = 0.83

# Fixed locations, never per-account counts.
MATERIAL_ROWS = (
    (555, 152, 586, 167),
    (612, 152, 642, 167),
    (669, 152, 699, 167),
    (732, 152, 757, 167),
)


class Wuthering(Templates):
    calibration_version = "3.8.0"

    def __init__(self, root=None, *, client_version="3.8.0"):
        if client_version not in (self.calibration_version, "4.0.0"):
            raise ValueError("unsupported Wuthering client")
        if root is None or (root / "field.npz").is_file():
            super().__init__("wuthering", self.calibration_version, "field", root)
            self.version = client_version
            return
        from .field import SampleTemplates

        SampleTemplates.__init__(
            self,
            root,
            "wuthering",
            self.calibration_version,
            {
                # Red dots above the book icons change after a challenge.
                "ENTRY": ENTRY_REGIONS,
                "TRAINING_TAB": ("b11", (22, 147, 53, 178)),
                "CITY_RETURN": (
                    "b90",
                    (7, 15, 26, 37),
                    (695, 21, 712, 35),
                    (776, 21, 793, 35),
                    (859, 21, 876, 35),
                    (899, 21, 916, 35),
                ),
                "CITY": ("b90", (695, 14, 796, 36), (7, 15, 26, 37)),
                "WORLD": ("b09", (695, 14, 796, 36), (7, 15, 26, 37)),
                "GUIDE": ("b10", (25, 21, 122, 46), (26, 83, 53, 109)),
                "PAGE": ("b11", (25, 21, 119, 46), (139, 61, 192, 80)),
                "DAILY": (
                    "b11",
                    (94, 58, 237, 81),
                    *((x - 17, 461, x + 17, 495) for x in (377, 503, 630, 757, 885)),
                ),
                "LILY": ("b12", (98, 72, 172, 114), (696, 121, 753, 153), (821, 128, 900, 155)),
                "FILLABLE": ("b112", (862, 104, 901, 121), (862, 179, 901, 196)),
                "FLOWER": (
                    "b112",
                    (390, 311, 472, 330),
                    (440, 438, 539, 462),
                    (443, 365, 493, 386),
                ),
                "ASH_MATERIAL": (
                    "b12",
                    (710, 121, 754, 152),
                    (652, 121, 696, 152),
                    (545, 121, 584, 152),
                    (741, 155, 755, 164),
                ),
                "RESERVE": ("b12", (468, 21, 488, 42), (612, 21, 635, 42)),
                "ECHO": ("b48", (895, 497, 919, 508), (861, 494, 876, 511)),
                "DOMAIN": (
                    "b13",
                    (26, 21, 116, 45),
                    (65, 287, 211, 323),
                    (692, 448, 840, 469),
                    (784, 479, 916, 503),
                ),
                "START_PARTY": ("b20", *((882, y - 10, 902, y + 9) for y in (126, 192, 258))),
                "ROSTER": ("b14", (286, 408, 327, 427), (566, 409, 608, 427), (849, 408, 888, 427)),
                "TEAM": (
                    "b14",
                    (112, 49, 184, 69),
                    (285, 409, 329, 429),
                    (560, 411, 605, 427),
                    (850, 410, 888, 428),
                ),
                "READY": ("b17", (5, 133, 78, 152), (8, 15, 26, 37)),
                "START": ("b20", (608, 267, 717, 290), (9, 132, 79, 150)),
                "CLEAR": ("b27", (26, 134, 74, 150)),
                "FIGHT": ("b22", (26, 133, 102, 150)),
                "CLOCK": ("b22", (435, 67, 452, 85)),
                "REWARD": ("b35", (608, 267, 717, 290), (26, 134, 74, 150)),
                "CHEST": ("b56", (586, 275, 602, 291)),
                "SINGLE": ("b36", (235, 324, 412, 353), (262, 329, 283, 347), (315, 329, 382, 348)),
                "PAY": ("b36", (312, 247, 636, 270), (544, 326, 716, 352)),
                "DOUBLE": ("b36", (542, 324, 718, 353), (570, 326, 604, 351), (621, 328, 692, 350)),
                # Three separate green 双倍 badges on the result, independent of the payment UI.
                "DOUBLE_MARKS": (
                    "b37",
                    (193, 203, 218, 217),
                    (278, 203, 302, 217),
                    (363, 203, 387, 217),
                ),
                "SETTLED": ("b37", (422, 144, 532, 174), (282, 449, 423, 471)),
                "HUD": ("b20", (8, 14, 27, 38), (756, 502, 867, 513)),
                **{i: ("b17", (888, y - 9, 905, y + 10)) for i, y in enumerate((126, 192, 258), 1)},
            },
        )
        self.version = client_version

    def match(self, image, key, threshold=0.87):
        if (
            key == "GUIDE"
            and "RESERVE" in self.templates
            and not super().match(image, key, threshold)
        ):
            # In 4.0 the inactive daily icon can have a badge. Bind the
            # material guide by its heading and both currency icons instead.
            from .menu_ocr import for_image

            if (
                super().match(image, "RESERVE", 0.93)
                and for_image(image).read("guide.title", (97, 40, 234, 98)) == "素材获取"
            ):
                return True
            # The daily and weekly tabs below are also guide pages.
        if key == "REWARD" and threshold <= REWARD_PROMPT:
            from .human_cues import matches

            if matches("wuthering", "reward", image):
                return True
        if key == "WORLD" and (
            super().match(image, "CITY", threshold)
            or (
                "CITY_RETURN" in self.templates
                and super().match(image, "CITY_RETURN", max(threshold, 0.88))
            )
        ):
            return True
        if (
            key == "WORLD"
            and "CITY_RETURN" in self.templates
            and threshold <= 0.82
            and image.shape[:2] == (1080, 1920)
        ):
            # After closing activity, minimap contrast depends on the terrain.
            # This fallback is for the menu reader only. Keep all four HUD
            # shortcuts mandatory, including the far-right terminal.
            import cv2

            anchors = self.templates["CITY_RETURN"]
            if len(anchors) == 5:
                scores = [
                    cv2.matchTemplate(patch(image, rect), ref, cv2.TM_CCOEFF_NORMED)[0, 0]
                    for rect, ref in anchors
                ]
                if scores[0] >= 0.80 and min(scores[1:]) >= 0.93:
                    return True
                # A story instance can leave only one portrait. Its four bright
                # shortcuts and minimap still identify navigation, not party readiness.
                # On leaving mail the terrain under the minimap can change
                # during the camera pan. Compensate only with four very strong
                # HUD icons, never use this to infer party or battle readiness.
                stable_icons = (
                    scores[0] >= 0.65 and min(scores[1:]) >= 0.93 and sum(scores[1:]) >= 3.82
                )
                ordinary = (
                    scores[0] >= 0.76
                    and min(scores[1:]) >= 0.86
                    and min(scores[2:]) >= 0.90
                    and sum(scores[1:]) >= 3.64
                )
                if (
                    (stable_icons or ordinary)
                    and not super().match(image, "CLOCK", 0.35)
                    and all(
                        (patch(image, rect).min(axis=2) > 227).mean() > 0.025 for rect, _ in anchors
                    )
                ):
                    return True
                # A pale sky washes out the white terminal icon. Require an
                # independent, ordered three-portrait match and no fight timer.
                if (
                    scores[0] >= 0.75
                    and min(scores[1:4]) >= 0.80
                    and scores[4] >= 0.65
                    and sum(scores[1:]) >= 3.26
                    and not super().match(image, "CLOCK", 0.35)
                    and self.party(image, hud=True)
                    and all(
                        (patch(image, rect).min(axis=2) > 227).mean() > 0.025 for rect, _ in anchors
                    )
                ):
                    return True
                # Minimap terrain and the nearby story interaction vary. Use
                # all four world shortcuts plus the ordered party, never F.
                if (
                    scores[0] >= 0.65
                    and min(scores[1:]) >= 0.88
                    and not super().match(image, "CLOCK", 0.35)
                    and self.slot(image) in (1, 2, 3)
                    and self.party(image, hud=True)
                ):
                    return True
        if key == "SUPPORTED_TARGET" and "ASH_MATERIAL" not in self.templates:
            target = self.target(image)
            return bool(target and target.get("gold") and target["gold"][0] < target["gold"][1])
        if key == "SUPPORTED_TARGET":
            target = self.target(image)
            # Inventory changes after each claim. Verify the material family,
            # target, denominator and entry instead of freezing the numerator.
            if not target or target.get("domain") != "余烬终课":
                return False
            if super().match(image, "ASH_MATERIAL", 0.96):
                return True
            # The gold icon can vary slightly with inventory/animation. Preserve
            # the other three independent anchors and verify the required count.
            import cv2

            anchors = self.templates["ASH_MATERIAL"]
            scores = [
                float(cv2.matchTemplate(patch(image, rect), ref, cv2.TM_CCOEFF_NORMED)[0, 0])
                for rect, ref in anchors
            ]
            if scores[0] < 0.95 or min(scores[1:]) < 0.96:
                return False
            from .resource import Counter

            if not hasattr(self, "_target_counter"):
                self._target_counter = Counter()
            # The numerator changes after every settlement and is red while short.
            # Check the complete row, including its denominator, not a single digit.
            from .wuthering_menu import material_count

            return material_count(image, self._target_counter) is not None
        if key == "GUIDE" and super().match(image, "PAGE", threshold):
            return True
        if (
            key == "GUIDE"
            and "GUIDE" in self.templates
            and "PAGE" in self.templates
            and image.shape[:2] == (1080, 1920)
        ):
            # Completing activity can reopen the weekly tab. The title and
            # sidebar icon still identify navigation, never a daily receipt.
            import cv2

            title, sidebar = self.templates["PAGE"][0], self.templates["GUIDE"][1]
            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0]
                >= max(0.94, threshold)
                for box, ref in (title, sidebar)
            ):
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
            return ("心", "锁暝", "莉莉")
        return None

    def target(self, im):
        if not self.match(im, "LILY", 0.91):
            import re
            from .menu_ocr import for_image

            if not self.match(im, "GUIDE") or not self.match(im, "RESERVE", 0.93):
                return None
            guide = for_image(im)
            if guide.read("guide.goal", (279, 141, 475, 190)) != "培养目标":
                return None
            name = guide.read("guide.name", (280, 184, 463, 226))
            if not re.fullmatch(r"[\u4e00-\u9fff]{1,8}", name or "") or name in (
                "未设置",
                "培养目标",
                "未选择",
            ):
                return None
            return {"name": name, "source": "training_target"}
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
        if self.read(im)[0] != "CLEAR":
            return None
        return self._chest_marker(im, 0.79)

    def _chest_marker(self, im, minimum):
        """Find the bearing independently of the objective during its fade-in."""
        import cv2

        region = patch(im, (156, 40, 807, 440))
        marker = self.templates["CHEST"][0][1]
        score = cv2.matchTemplate(
            cv2.cvtColor(region, cv2.COLOR_BGR2GRAY),
            cv2.cvtColor(marker, cv2.COLOR_BGR2GRAY),
            cv2.TM_CCOEFF_NORMED,
        )
        _, best, _, (x, y) = cv2.minMaxLoc(score)
        if best < minimum:
            return None
        return x // 2 + 164, y // 2 + 48

    def settlement(self, im, multiplier):
        if not self.match(im, "SETTLED", 0.90):
            return False
        # An absent local badge template cannot verify even a single reward.
        if not self.templates.get("DOUBLE_MARKS"):
            return False
        badges = self.score(im, "DOUBLE_MARKS")
        return (multiplier == 2 and badges >= 0.94) or (multiplier == 1 and badges < 0.5)

    def payment(self, im, ocr, *, multiplier=1):
        if not self.match(im, "PAY", 0.92) or not self.match(im, "SINGLE", 0.92):
            return None
        if type(multiplier) is not int or multiplier not in (1, 2):
            return None
        if multiplier == 2 and not self.match(im, "DOUBLE", 0.95):
            return None
        balance = ocr.read(im, (686, 19, 777, 45), r"([0-9]{1,3})/240")
        rect = (570, 326, 604, 351) if multiplier == 2 else (260, 326, 294, 351)
        cost = ocr.read(im, rect, r"([0-9]{1,3})")
        if type(balance) is int and cost == 40 * multiplier and cost <= balance <= 240:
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

    def retry_button(self, im):
        """Read the defeat title and both choices. No retry from a reward modal."""
        import asyncio
        from types import SimpleNamespace
        from ..visual import WindowsOCR

        if im.shape[:2] != (1080, 1920):
            return None
        from .menu_ocr import for_image
        from .wuthering_menu import defeat

        proof = defeat(for_image(im))
        if proof:
            return proof
        if not hasattr(self, "_combat_text"):
            self._combat_text = WindowsOCR()
        proof = []
        for box, label in [
            ((818, 253, 1108, 368), "挑战失败"),
            ((549, 884, 861, 959), "退出副本"),
            ((1067, 886, 1345, 958), "重新挑战"),
        ]:
            x, y, r, b = box
            region = SimpleNamespace(rect=box, pixels=im[y:b, x:r, :3])
            lines = asyncio.run(self._combat_text.read(region, scale=3))
            if len(lines) != 1 or "".join(lines[0].text.split()) != label:
                return None
            proof.append({"text": label, "box": lines[0].box_client})
        return proof

    def remaining_enemy(self, im):
        """Only on a combat timeout. Do not run OCR in the reflex loop."""
        import asyncio
        import re
        from types import SimpleNamespace
        from ..visual import WindowsOCR

        if not hasattr(self, "_combat_text"):
            self._combat_text = WindowsOCR()
        box = (25, 244, 293, 317)
        roi = SimpleNamespace(pixels=im[244:317, 25:293, :3], rect=box)
        lines = asyncio.run(self._combat_text.read(roi, scale=2))
        text = "".join("".join(line.text.split()) for line in lines)
        match = re.fullmatch(r"限时击败敌人[：:]([0-4])/4", text)
        return 4 - int(match[1]) if match else None

    def arena(self, im):
        """Distinguish the timed tacet challenge from the untimed boss fight."""
        from .human_cues import matches

        if not self.match(im, "HUD", 0.56):
            return None
        if self.match(im, "CLOCK", 0.65):
            if matches("wuthering", "tacet", im):
                return "tacet"
        elif matches("wuthering", "boss", im):
            return "keto"

    def read(self, im):
        from .human_cues import matches

        slot = self.slot(im)
        clear = self.score(im, "CLEAR")
        if clear >= 0.77 and not self.match(im, "CLOCK", 0.70):
            return "CLEAR", None
        # A fading left-hand objective can be corroborated by a bright chest
        # marker. This only stops combat. Interaction still requires REWARD.
        if (
            0.74 <= clear < 0.77
            and not self.match(im, "CLOCK", 0.35)
            and self.match(im, "HUD", 0.90)
            and not self.match(im, "START", 0.79)
            and self._chest_marker(im, 0.92) is not None
        ):
            return "CLEAR", None
        if self.match(im, "START", 0.79):
            return "START", slot
        # In the third member's echo form the normal skill strip is absent.
        # Require independent fight, roster and transform evidence. The reflex
        # controller must also have a sent slot-3 transform before toggling it.
        if (
            slot == 3
            and self.match(im, "ECHO", 0.9)
            and self.match(im, "CLOCK", 0.85)
            and self.match(im, "START_PARTY", 0.90)
            and matches("wuthering", "tacet", im)
        ):
            return "ECHO", None
        if (
            slot
            and not self.match(im, "CLOCK", 0.5)
            and self.match(im, "HUD", 0.56)
            and matches("wuthering", "won", im)
        ):
            return "CLEAR", None
        if (self.match(im, "CLOCK", 0.65) and self.match(im, "FIGHT", 0.56)) or self.arena(im):
            if self.match(im, "ECHO", 0.79):
                return "ECHO", None
            if slot and (self.match(im, "HUD", 0.65) or self.arena(im)):
                return "FIGHT", slot
        return None, slot
