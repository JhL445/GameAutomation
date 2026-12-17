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
        (110, 526, 206, 539),
        # Right-hand entry icons rotate with events. Keep button + version text.
    ),
    "MONTHLY": ("monthly", (399, 55, 558, 85), (421, 476, 546, 499)),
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

        self.setup_battle(root, specs)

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
        return all(p < 190 if n == slot else p > 205 for n, p in enumerate(peaks, 1))

    @staticmethod
    def balance(reader, scene, images):
        if scene not in ("COIN", "DOUBLE", "SINGLE") or len(images) != 2:
            return None
        rect = (799, 24, 860, 45) if scene == "COIN" else (580, 418, 645, 444)
        a, b = [reader.read(im, rect, r"([0-9]{1,3})/360") for im in images]
        return a if a == b and type(a) is int and 0 <= a <= 360 else None

    def fresh(self, im):
        import cv2

        from .field import patch

        return (
            self.team(im)
            and cv2.matchTemplate(patch(im, (42, 159, 71, 177)), self.start, cv2.TM_CCOEFF_NORMED)[
                0, 0
            ]
            > 0.8
        )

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

    def marker(self, im):
        """Shortlist at half resolution, then confirm in full-resolution BGR.

        Full-size correlation over all anchors can consume the movement frame's
        deadline. A grayscale proposal alone never authorizes a turn.
        """
        import cv2

        region = im[250:954, :, :3]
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
        return best[1] if best[0] > 0.73 else None

    def read(self, pixels):
        hits = [
            k for k in self.templates if self.match(pixels, k, 0.74 if k == "VICTORY" else 0.88)
        ]
        if "RECONNECT" in hits:
            return "RECONNECT"
        if "LOOT" in hits and "VICTORY" in hits:
            return "LOOT"
        if "ARRIVED" in hits and "WORLD" in hits:
            return "ARRIVED"
        if "DOOR" in hits and "WORLD" in hits:
            return "DOOR"
        return hits[0] if len(hits) == 1 else "UNKNOWN"
