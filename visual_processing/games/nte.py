"""NTE UI anchors, 960x540 reference coordinates, based on local CN 1.5.14 traces."""

from .field import SampleTemplates as Templates

REGIONS = {
    "PASS": ("pass_tasks", (54, 19, 127, 43), (34, 101, 79, 149)),
    "TASKS_READY": (
        "bp_claim",
        (55, 18, 121, 41),
        (760, 429, 912, 458),
        (340, 281, 469, 326),
        (816, 287, 861, 320),
    ),
    "TASKS_RETURN": (
        "daily_after",
        (55, 18, 121, 41),
        (340, 212, 474, 232),
        (825, 224, 853, 247),
        (815, 153, 868, 179),
        (341, 241, 398, 260),
    ),
    "TASKS_FINAL": (
        "pass_claim_final",
        (55, 18, 121, 41),
        (338, 207, 470, 264),
        (823, 226, 858, 247),
        (760, 429, 912, 458),
    ),
    "PASS_DONE": (
        "pass_done",
        (55, 18, 121, 41),
        (338, 207, 470, 264),
        *((821, y - 17, 859, y + 17) for y in (168, 236, 305, 371)),
    ),
    "TASKS_EARNED": (
        "claim_energy",
        (164, 316, 292, 340),
        (190, 359, 264, 384),
        (176, 399, 281, 431),
        (352, 317, 424, 385),
        (349, 399, 419, 431),
    ),
    "BOXES": (
        "claim_boxes",
        (180, 104, 240, 138),
        *((x - 11, 110, x + 11, 132) for x in (342, 463, 582, 702, 823)),
    ),
    "PRIZES": (
        "daily_prizes",
        (445, 223, 515, 244),
        (419, 467, 544, 489),
        (240, 265, 297, 322),
    ),
    "DAILY_DONE": (
        "daily_done",
        (180, 104, 240, 138),
        *((x - 11, 110, x + 11, 132) for x in (342, 463, 582, 702, 823)),
    ),
    "PHONE": (
        "inspect_events",
        (759, 217, 795, 274),
        (820, 366, 850, 428),
        (870, 212, 913, 277),
    ),
    "GIFTS_DONE": (
        "gift_checked",
        (782, 83, 930, 119),
        (835, 443, 894, 465),
        *((x - 8, y - 8, x + 8, y + 8) for x in (604, 693, 782) for y in (231, 370)),
        (892, 272, 910, 290),
    ),
    "SINGLE": (
        "exit_single",
        (437, 125, 524, 151),
        (450, 302, 509, 318),
        (547, 450, 639, 480),
    ),
    "TASKS_OPEN": (
        "to_daily",
        (340, 209, 458, 259),
        (781, 220, 897, 258),
        (335, 143, 464, 190),
        (810, 151, 865, 186),
    ),
    "LOGIN_TASK": (
        "claim_login",
        (184, 315, 270, 385),
        (180, 400, 273, 431),
        (59, 20, 122, 41),
    ),
    "DAILY20": (
        "daily_20",
        (488, 318, 596, 386),
        (490, 399, 590, 428),
        (523, 361, 561, 381),
        (183, 105, 235, 137),
    ),
    "MATERIALS": (
        "coins",
        (411, 294, 476, 327),
        (836, 298, 920, 328),
        (106, 67, 204, 97),
    ),
    "MAP": ("teleport", (766, 40, 886, 66), (892, 226, 942, 248), (800, 469, 864, 493)),
    "DOOR": ("door", (577, 284, 690, 304), (550, 288, 570, 303)),
    "BOOK": (
        "select_coin",
        (638, 64, 723, 94),
        (15, 189, 127, 234),
        (247, 478, 278, 504),
    ),
    "COIN": (
        "enter_coins",
        (639, 64, 720, 94),
        (247, 478, 278, 504),
        (715, 449, 825, 471),
        (709, 413, 738, 438),
        (719, 479, 836, 504),
    ),
    "ARRIVED": ("approach", (374, 72, 582, 161), (706, 9, 733, 52)),
    "FIGHT": ("stage_begin", (36, 139, 111, 158), (10, 8, 30, 31)),
    "VICTORY": ("settle", (439, 110, 523, 131), (10, 9, 31, 30)),
    "LOOT": ("souvenir", (600, 286, 660, 302), (582, 287, 598, 302)),
    "PAY": ("pay80", (357, 257, 448, 282), (507, 334, 699, 364), (263, 338, 457, 360)),
    "DOUBLE": (
        "again80",
        (437, 125, 524, 151),
        (450, 302, 509, 318),
        (547, 450, 639, 480),
    ),
    "ENTRY": (
        "official_enter",
        (448, 456, 512, 475),
        (16, 24, 78, 90),
        (4, 483, 48, 517),
        (914, 4, 950, 43),
    ),
    "MONTHLY": ("monthly", (399, 55, 558, 85), (421, 476, 546, 499), (395, 147, 540, 304)),
    "MONTHLY_RECEIPT": (
        "monthly_receipt",
        (456, 242, 508, 262),
        (413, 281, 540, 344),
        (425, 469, 535, 490),
    ),
    "RECONNECT": ("reconnecting", (400, 267, 468, 284), (469, 267, 560, 284)),
}


class Vision(Templates):
    def __init__(self, root):
        specs = {}
        for name, (slug, *rects) in REGIONS.items():
            paths = [p for p in root.glob("*_" + slug) if p.name.partition("_")[2] == slug]
            if len(paths) != 1:
                raise ValueError("unverified NTE reference " + slug)
            specs[name] = (paths[0].name, *rects)
        super().__init__(root, "nte", "1.5.14", specs)
        # The actual pre-click "world" trace already contained a network overlay.
        from visual_processing.demonstration import events, load_image

        from .field import patch

        folder = root / specs["MONTHLY_RECEIPT"][0]
        item = [e for e in events(folder) if e["event"] == "frame"][-1]
        image = load_image(folder, item)
        self.templates["WORLD"] = [
            (r, patch(image, r).copy())
            for r in ((702, 11, 734, 51), (797, 14, 888, 51), (143, 37, 158, 53))
        ]
        # The minimap, area and quest marker move after teleporting. Use
        # independent lower-left and top-row HUD anchors as a second test.
        self.world_hud = [
            (r, patch(image, r).copy())
            for r in (
                (8, 494, 70, 522),
                (749, 10, 774, 50),
                (697, 31, 733, 54),
                (787, 30, 821, 54),
                (875, 26, 950, 55),
            )
        ]

        # The resource number and App build change on every patch. The age
        # badge, power icon and settings must all corroborate a faded CTA.
        self.entry_anchors = self.templates["ENTRY"][1:]
        # Sun glare changes the translucent toolbar at the coin entrance.
        # Match the sign, fixed curtain and chat prompt independently.
        folder = root / specs["ARRIVED"][0]
        approach = load_image(folder, next(e for e in events(folder) if e["event"] == "frame"))
        self.approach = [
            (box, patch(approach, box).copy(), score)
            for box, score in (
                ((347, 11, 579, 63), 0.86),
                ((380, 70, 470, 166), 0.82),
                ((472, 63, 520, 142), 0.81),
                ((11, 494, 66, 520), 0.78),
            )
        ]
        self.setup_battle(root, specs)

    def match(self, image, key, threshold=0.87):
        if key == "LOOT" and getattr(self, "city", False) and threshold <= 0.88:
            from .human_cues import matches

            if matches("nte", "souvenir", image):
                return True
        if key == "VICTORY" and hasattr(self, "gallery_start"):
            return self.score(image, key) >= threshold
        if super().match(image, key, threshold):
            return True
        if key == "ARRIVED" and image.shape[:2] == (1080, 1920) and threshold <= 0.88:
            import cv2

            return all(
                cv2.matchTemplate(
                    image[2 * y - 5 : 2 * b + 5, 2 * x - 3 : 2 * r + 3, :3],
                    ref,
                    cv2.TM_CCOEFF_NORMED,
                ).max()
                >= floor
                for (x, y, r, b), ref, floor in self.approach
            )
        if key == "WORLD" and image.shape[:2] == (1080, 1920) and threshold <= 0.88:
            import cv2
            from .field import patch

            scores = [
                cv2.matchTemplate(patch(image, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0]
                for r, ref in self.world_hud
            ]
            # A translucent F4 caption can drift by ~.01 with moving reflections.
            # Require the chat prompt, the four top key groups and high overall agreement.
            if min(scores) > 0.90 or (min(scores) >= 0.86 and sum(scores) >= 4.56):
                return True
            toolbar = min(scores[1:]) > 0.65 and sum(scores[1:]) > 3.2
            # Bright skies show through transparent toolbar icons. Use labelled
            # shortcuts across the HUD and chat rather than the scenery behind them.
            glare = scores[0] > 0.40 and max(scores[1:]) > 0.40
            if (toolbar or glare) and getattr(self, "city", False):
                from .nte_city import field, for_image

                lines = for_image(image)
                keys = [
                    (157, 35, 182, 54),
                    (667, 34, 690, 54),
                    (710, 34, 732, 54),
                    (747, 35, 773, 54),
                    (786, 33, 820, 54),
                    (911, 34, 945, 55),
                ]
                labels = [field(lines, box) for box in keys]
                if (
                    toolbar
                    and sum(a == b for a, b in zip(labels, ("F5", "F1", "F2", "F3", "F4", "ESC")))
                    >= 5
                ):
                    return True
                if (
                    glare
                    and labels[0] == "F5"
                    and labels[-1] == "ESC"
                    and labels[1] in ("F1", "F")
                    and field(lines, (8, 494, 70, 522)) == "Enter"
                    and (labels[4] == "F4" or field(lines, (789, 35, 815, 53)) == "F4")
                ):
                    return True
            # Post-battle rooftops show through the chat bar. Require all four
            # quick-access controls and the separate right-hand icons.
            if (
                scores[0] > 0.60
                and min(scores[1:]) > 0.92
                and all(
                    cv2.matchTemplate(patch(image, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= bound
                    for (r, ref), bound in zip(self.templates["WORLD"][:2], (0.81, 0.90))
                )
            ):
                return True
        if key in ("DOUBLE", "SINGLE") and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image

            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.89
                for box, ref in self.templates[key][1:]
            ):
                lines = for_image(image)
                amount = "240000" if key == "DOUBLE" else "120000"
                return (
                    lines.line(
                        "reward.title.coin", (851, 230, 1071, 314), ("light", 160), max_height=75
                    )
                    == "获得道具"
                    and lines.line("reward.amount", (884, 594, 1033, 648), ("light", 160)) == amount
                    and lines.line("reward.next", (1100, 897, 1280, 968), ("dark", 100))
                    == "再次挑战"
                )
        if key == "COIN" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image

            # The new cost caption no longer matches the old bitmap. Require
            # title, selected difficulty, reward, CTA and the exact unit price.
            anchors = self.templates[key]
            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.89
                for box, ref in (anchors[0], anchors[1], anchors[3], anchors[4])
            ):
                lines = for_image(image)
                return (
                    lines.line("coin.name", (1260, 118, 1451, 189), ("light", 156)) == "硬币记"
                    and lines.line("coin.cost", (1397, 900, 1667, 951), ("light", 156))
                    == "本性像素消耗x40"
                    and lines.line("coin.enter", (1479, 953, 1618, 1010), ("dark", 119)) == "进入"
                )
        if key == "MATERIALS" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image

            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.93
                for box, ref in self.templates[key][:2]
            ):
                lines = for_image(image)
                return (
                    lines.line("materials.coin", (794, 588, 960, 653), ("light", 165)) == "硬币记"
                    and lines.line("materials.goto", (1689, 584, 1838, 652), ("dark", 122))
                    == "前往"
                )
        if key == "PRIZES" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image
            from .nte_menu import receipt

            return all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= floor
                for (box, ref), floor in zip(self.templates[key], (0.86, 0.70, 0.93))
            ) and bool(receipt(for_image(image)))
        if key in ("BOXES", "DAILY_DONE") and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch

            # Five pulsing icons are separate evidence. No missing or mixed
            # tier may be covered by a full activity counter.
            box, counter = self.templates[key][0]
            if cv2.matchTemplate(patch(image, box), counter, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.95:
                other = "DAILY_DONE" if key == "BOXES" else "BOXES"
                return all(
                    cv2.matchTemplate(patch(image, b), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.83
                    and cv2.matchTemplate(patch(image, b), opp, cv2.TM_CCOEFF_NORMED)[0, 0] < 0.60
                    for (b, ref), (_, opp) in zip(
                        self.templates[key][1:], self.templates[other][1:]
                    )
                )
        if key == "TASKS_EARNED" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image
            from .nte_menu import earned_daily

            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.94
                for box, ref in self.templates[key][2::2]
            ):
                return earned_daily(for_image(image))
        if key == "DAILY20" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image

            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= score
                for (box, ref), score in zip(self.templates[key], (0.82, 0.94, 0.92, 0.94))
            ):
                lines = for_image(image)
                return (
                    lines.line("daily.activity", (379, 199, 483, 274), ("light", 173)) == "20"
                    and lines.line("task.2.title", (932, 622, 1226, 686), ("light", 165))
                    == "累计消耗180点本性像素"
                    and lines.line("task.2.ratio", (993, 706, 1165, 764), ("light", 165)) == "0/180"
                )
        if (
            key in ("TASKS_OPEN", "TASKS_RETURN")
            and threshold <= 0.88
            and image.shape[:2] == (1080, 1920)
        ):
            import cv2
            from .field import patch
            from .menu_ocr import for_image

            done = self.templates["PASS_DONE"]
            anchors = (done[0], *done[-2:], self.templates["TASKS_OPEN"][1])
            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= score
                for (box, ref), score in zip(anchors, (0.86, 0.94, 0.94, 0.94))
            ):
                lines = for_image(image)
                # The completed numerator changes colour. A dark mask drops
                # the leading '2' in 20/100. Verify the whole row and its CTA.
                complete_row = lines.line("pass.full", (671, 478, 1001, 528), ("light", 140))
                if key == "TASKS_RETURN":
                    return (
                        complete_row == "[20/100]"
                        and lines.line("pass.energy", (664, 270, 1064, 337), ("light", 140))
                        == "任意消耗本性像素"
                        and lines.line("pass.claimable", (1620, 302, 1760, 364), ("light", 140))
                        == "领取"
                        and lines.line("pass.goto", (1620, 440, 1760, 502), ("dark", 125)) == "前往"
                    )
                if complete_row == "[20/100]":
                    return False
                return (
                    lines.line("pass.activity", (668, 416, 1039, 479), ("dark", 125))
                    == "每日活跃到达100点"
                    and lines.line("pass.progress", (671, 478, 1001, 528), ("dark", 125)) == "0/100"
                    and lines.line("pass.goto", (1620, 440, 1760, 502), ("dark", 125)) == "前往"
                )
        if (
            key in ("TASKS_FINAL", "PASS_DONE")
            and threshold <= 0.88
            and image.shape[:2] == (1080, 1920)
        ):
            import cv2
            from .field import patch
            from .menu_ocr import for_image
            from .nte_menu import final_pass_tasks

            done = self.templates["PASS_DONE"]
            anchors = done[2:] if key == "PASS_DONE" else done[-2:] + self.templates[key][-2:]
            title, ref = done[0]
            if cv2.matchTemplate(patch(image, title), ref, cv2.TM_CCOEFF_NORMED)[
                0, 0
            ] > 0.86 and all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.93
                for box, ref in anchors
            ):
                return final_pass_tasks(for_image(image), key == "PASS_DONE")
        if key == "TASKS_READY" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch
            from .menu_ocr import for_image
            from .nte_menu import initial_pass_tasks

            title, button = self.templates[key][:2]
            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= score
                for (box, ref), score in ((title, 0.86), (button, 0.95))
            ):
                return initial_pass_tasks(for_image(image))
        if key == "MONTHLY_RECEIPT" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            # 1.6 has lighter footer strokes. Only the paired monthly items,
            # title and exact close instruction may replace that anchor.
            import cv2
            from .field import patch
            from .menu_ocr import for_image
            from .nte_menu import receipt

            title, items, _ = self.templates[key]
            if all(
                cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= score
                for (box, ref), score in ((title, 0.86), (items, 0.92))
            ) and receipt(for_image(image)):
                return True
        # 4K downsampling moves thin strokes by a fraction of a model pixel.
        # Restrict the tolerant path to navigation and login. Never use it to
        # infer a balance, a multiplier, a mark, or an available reward tier.
        if (
            key
            in {
                "MONTHLY_RECEIPT",
                "WORLD",
                "PHONE",
                "INDEX",
                "EVENT_UNKNOWN",
                "PASS",
                "TARGET",
                "TOTAL",
                "MATERIALS",
                "BOOK",
                "MAP",
                "DOOR",
            }
            and image.shape[:2] == (1080, 1920)
            and threshold <= 0.88
            and len(self.templates[key]) >= 2
        ):
            import cv2

            for (x, y, r, b), ref in self.templates[key]:
                area = image[max(2 * y - 2, 0) : 2 * b + 2, max(2 * x - 2, 0) : 2 * r + 2, :3]
                if cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED).max() < 0.67:
                    return False
                smooth = cv2.GaussianBlur(area, (5, 5), 1.3)
                base = cv2.GaussianBlur(ref, (5, 5), 1.3)
                if cv2.matchTemplate(smooth, base, cv2.TM_CCOEFF_NORMED).max() < 0.89:
                    return False
            return True
        if key == "MONTHLY" and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch

            title, prompt, ticket = [
                cv2.matchTemplate(patch(image, b), ref, cv2.TM_CCOEFF_NORMED)[0, 0]
                for b, ref in self.templates[key]
            ]
            if title < 0.83 or ticket < 0.94 or threshold > 0.88:
                return False
            if prompt >= 0.65:
                return True
            # The animated button can lose template contrast even when both
            # the card and the L3 claim text are stable on consecutive frames.
            from .menu_ocr import for_image
            from .nte_menu import free_prompt

            return bool(free_prompt(for_image(image), "MONTHLY"))
        if key == "LOGIN_TASK" and threshold <= 0.88 and image.shape[:2] == (1080, 1920):
            import cv2
            from .field import patch

            scores = [
                cv2.matchTemplate(patch(image, b), ref, cv2.TM_CCOEFF_NORMED)[0, 0]
                for b, ref in self.templates[key]
            ]
            # The task name + 1/1 and claim button remain strict. The small
            # guide title has thinner strokes at 4K and does not grant a claim.
            return scores[0] >= 0.90 and scores[1] >= 0.93 and scores[2] >= 0.82
        if key != "ENTRY" or image.shape[:2] != (1080, 1920) or not hasattr(self, "entry_anchors"):
            return False
        import cv2
        from .field import patch

        def present(pair, score):
            box, ref = pair
            return cv2.matchTemplate(patch(image, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= score

        if present(self.templates[key][0], max(0.78, threshold - 0.10)) and all(
            present(pair, max(0.94, threshold)) for pair in self.entry_anchors
        ):
            return True
        # Dusk and daylight change the translucent settings icon. A verified
        # prompt and two stable icons suffice for a login-only recovery.
        if (
            threshold > 0.88
            or not present(self.templates[key][0], 0.57)
            or not present(self.entry_anchors[0], 0.82)
            or not present(self.entry_anchors[1], 0.86)
        ):
            return False
        import asyncio
        from types import SimpleNamespace
        from ..visual import WindowsOCR

        if not hasattr(self, "_login_ocr"):
            self._login_ocr = WindowsOCR()
        roi = SimpleNamespace(rect=(870, 895, 1050, 957), pixels=image[895:957, 870:1050, :3])
        for threshold in (185, 165, None):
            lines = asyncio.run(
                self._login_ocr.read(roi, scale=3, invert=True, threshold=threshold)
            )
            if "".join("".join(s.text.split()) for s in lines) in ("进入游戏", "点击进入游戏"):
                return True
        return False

    def setup_battle(self, root, specs):
        from visual_processing.demonstration import events, load_image

        from .field import patch

        def first(key):
            folder = root / specs[key][0]
            return load_image(folder, events(folder)[1])

        team = first("FIGHT")
        self.portraits = [
            ((886, y - 10, 905, y + 9), patch(team, (886, y - 10, 905, y + 9)).copy())
            for y in (122, 187, 254, 319)
        ]
        self.start = patch(team, (42, 159, 71, 177)).copy()
        self.markers = []
        for name, x, y in (("VICTORY", 110, 277), ("LOOT", 488, 328)):
            self.markers.append(patch(first(name), (x - 7, y - 5, x + 7, y + 5)).copy())

        for key, x, y in (
            ("turn3", 345, 223),
            ("reward_second", 325, 455),
            ("local_combat_check", 477, 158),
        ):
            folder = next(root.glob("*_" + key))
            im = load_image(folder, events(folder)[1])
            self.markers.append(patch(im, (x - 6, y - 4, x + 6, y + 4)).copy())

    @staticmethod
    def active_slot(im, slot):
        # The active slot alone has a dim number key.
        peaks = [
            im[2 * y - 8 : 2 * y + 9, 1874:1890, :3].mean(axis=2).max()
            for y in (125, 190, 256, 323)
        ]
        # JPEG ringing can add one bright pixel to a dim key. Accept a
        # borderline key only if every other number is at least 40 brighter.
        if not 1 <= slot <= len(peaks):
            return False
        active = peaks[slot - 1]
        other = min(p for n, p in enumerate(peaks, 1) if n != slot)
        if (active < 190 and other > 205) or (active < 195 and other - active >= 40):
            return True
        if active < 200 and other > 215:
            # A few bright edge pixels can mask the one dim key. Require all
            # three other keys to have a bright core, not just a single pixel.
            import numpy as np

            core = [
                np.partition(im[2 * y - 8 : 2 * y + 9, 1874:1890, :3].mean(2).ravel(), -4)[-4]
                for y in (125, 190, 256, 323)
            ]
            if core[slot - 1] < 190 and min(p for n, p in enumerate(core, 1) if n != slot) > 210:
                return True
        if max(peaks) < 180 or active >= 175 or sum(v < 195 for v in peaks) < 2:
            return False
        # A just-departed character can be dimmed by swap cooldown too.
        # Its number still has contrast. Abstain if several badges are fading.
        import numpy as np

        keys = np.stack([im[y - 9 : y + 9, 1873:1891, :3].mean(2) for y in (250, 380, 512, 646)])
        low, high = np.percentile(keys, (10, 95), axis=(1, 2))
        delta = high - low
        return bool(
            40 <= delta[slot - 1] <= 85
            and all(
                d >= max(94, delta[slot - 1] + 23) for j, d in enumerate(delta) if j != slot - 1
            )
        )

    @staticmethod
    def balance(reader, scene, images):
        if scene not in ("COIN", "DOUBLE", "SINGLE") or len(images) != 2:
            return None
        rect = (799, 24, 860, 45) if scene == "COIN" else (580, 418, 645, 444)
        a, b = [reader.read(im, rect, r"([0-9]{1,3})/360") for im in images]
        return a if a == b and type(a) is int and 0 <= a <= 360 else None

    def score(self, image, key):
        """The 1.6 challenge counter moved. The top-left exit did not."""
        score = super().score(image, key)
        if key == "VICTORY" and hasattr(self, "gallery_start") and 0.45 < score < 0.74:
            # A bright floor or billboard leaks through the translucent result banner.
            from .menu_ocr import for_image

            if for_image(image).read("nte.victory", (870, 208, 1040, 264)) == "挑战成功":
                return 0.9
        if (
            key != "FIGHT"
            or score > 0.70
            or image.shape[:2] != (1080, 1920)
            or self.templates[key][0][0] != (36, 139, 111, 158)
        ):
            return score
        import cv2
        from .field import patch

        (_, title), (box, exit_icon) = self.templates[key]
        exit_score = cv2.matchTemplate(patch(image, box), exit_icon, cv2.TM_CCOEFF_NORMED)[0, 0]
        if exit_score < 0.88:
            return score
        moved = cv2.matchTemplate(image[297:337, 70:222, :3], title, cv2.TM_CCOEFF_NORMED).max()
        return max(score, float(min(exit_score, moved)))

    def fresh(self, im):
        import cv2

        from .field import patch

        if hasattr(self, "gallery_start"):
            if self.portrait_order(im) is None:
                return False
            return self.score(im, "FIGHT") > 0.70 and any(
                cv2.matchTemplate(patch(im, (41, 168, 70, 185)), ref, cv2.TM_CCOEFF_NORMED)[0, 0]
                > 0.75
                for ref in self.gallery_start
            )
        if not self.team(im):
            return False
        if (
            cv2.matchTemplate(patch(im, (42, 159, 71, 177)), self.start, cv2.TM_CCOEFF_NORMED)[0, 0]
            > 0.8
        ):
            return True
        return (
            self.score(im, "FIGHT") > 0.70
            and cv2.matchTemplate(im[337:375, 82:142, :3], self.start, cv2.TM_CCOEFF_NORMED).max()
            > 0.8
        )

    def portrait_order(self, im):
        """Return one reference index per HUD row. Reject ties and duplicate faces."""
        import cv2
        from .field import patch

        if len(self.portraits) != 4:
            return None
        refs = [ref for _, ref in self.portraits]
        refs.extend(getattr(self, "extra_portraits", {}).values())
        order = []
        for (x, y, r, b), _ in self.portraits:
            row = patch(im, (x - 5, y - 5, r + 5, b + 5))
            best, alternate = sorted(
                (
                    (cv2.matchTemplate(row, ref, cv2.TM_CCOEFF_NORMED).max(), i)
                    for i, ref in enumerate(refs)
                ),
                reverse=True,
            )[:2]
            if not (best[0] > 0.68 and best[0] - alternate[0] >= 0.08) or best[1] in order:
                return None
            order.append(best[1])
        return tuple(order)

    def team(self, im):
        import cv2

        from .field import patch

        return all(
            cv2.matchTemplate(
                patch(im, (x - 5, y - 5, r + 5, b + 5)), ref, cv2.TM_CCOEFF_NORMED
            ).max()
            > 0.68
            for (x, y, r, b), ref in self.portraits
        )

    def marker(self, im, *, full=None):
        """Find the souvenir in a settled view, or run one explicitly selected VP pass.

        Real-time VP asks for the shortlist only. Post-stall readers may use
        the full colour pass once if the half-size proposal missed the icon.
        A grayscale proposal alone never authorizes a turn.
        """
        import cv2

        region = im[250:954, :, :3]
        if full:
            # The thumbnail shortlist can miss a partially obscured icon.
            # Recheck all colour templates at native scale without lowering
            # the minimum score or extending the search into the HUD.
            best = (0, None)
            for ref in self.markers:
                scores = cv2.matchTemplate(region, ref, cv2.TM_CCOEFF_NORMED)
                _, score, _, (x, y) = cv2.minMaxLoc(scores)
                if score > best[0]:
                    best = (score, ((x + 14) // 2, (y + 260) // 2))
            return best[1] if best[0] > 0.73 else None
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        best = (0, None)
        for ref in self.markers:
            thumb = cv2.resize(
                cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY),
                None,
                fx=0.5,
                fy=0.5,
                interpolation=cv2.INTER_AREA,
            )
            scores = cv2.matchTemplate(small, thumb, cv2.TM_CCOEFF_NORMED)
            h, w = ref.shape[:2]
            for _ in range(3):
                _, value, _, (x, y) = cv2.minMaxLoc(scores)
                if value < 0.48:
                    break
                left, top = max(0, 2 * x - 4), max(0, 2 * y - 4)
                area = region[top : 2 * y + h + 4, left : 2 * x + w + 4]
                _, score, _, (dx, dy) = cv2.minMaxLoc(
                    cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
                )
                if score > best[0]:
                    best = (score, ((left + dx + 14) // 2, (top + dy + 260) // 2))
                scores[max(0, y - 5) : y + 6, max(0, x - 5) : x + 6] = -1
        if best[0] > 0.73:
            return best[1]
        return self.marker(im, full=True) if full is None else None

    def read(self, pixels):
        hits = [
            k for k in self.templates if self.match(pixels, k, 0.74 if k == "VICTORY" else 0.88)
        ]
        if "RECONNECT" in hits:
            return "RECONNECT"
        if "PRIZES" in hits and set(hits) <= {"PRIZES", "DAILY_DONE"}:
            return "PRIZES"
        if "LOOT" in hits and "VICTORY" in hits:
            return "LOOT"
        if "ARRIVED" in hits and "WORLD" in hits:
            return "ARRIVED"
        if "DOOR" in hits and "WORLD" in hits:
            return "DOOR"
        return hits[0] if len(hits) == 1 else "UNKNOWN"
