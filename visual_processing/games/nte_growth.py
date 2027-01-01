"""CN 1.5.14 development observations, grounded in two independent WGC frames."""

import asyncio
import re
from types import SimpleNamespace

from visual_processing.demonstration import events, load_image

from .field import SampleTemplates as Templates, patch
from .nte import Vision

SPECS = {
    "INDEX": ("guide_index", (52, 18, 124, 42), (34, 78, 72, 117), (43, 223, 68, 245)),
    "TARGET": (
        "target_needs",
        (142, 420, 201, 461),
        (108, 422, 145, 460),
        (357, 111, 460, 136),
        (837, 145, 879, 188),
        (690, 376, 725, 417),
    ),
    "TOTAL": (
        "target_total",
        (142, 420, 201, 461),
        (108, 422, 145, 460),
        (737, 146, 879, 188),
        (383, 157, 469, 190),
    ),
    "OLIVE": (
        "olive_detail",
        (459, 125, 538, 148),
        (366, 380, 500, 405),
        (390, 146, 423, 196),
    ),
    "TAPE": (
        "tape_detail",
        (459, 125, 538, 148),
        (368, 420, 473, 443),
        (365, 245, 453, 268),
    ),
    "DOVE": (
        "dove_enter",
        (638, 64, 752, 97),
        (294, 476, 324, 505),
        (704, 450, 829, 474),
        (701, 381, 743, 424),
        (735, 478, 812, 504),
    ),
    "CLOCK": (
        "clock_enter",
        (638, 64, 752, 97),
        (248, 476, 277, 505),
        (704, 450, 829, 474),
        (701, 381, 743, 424),
        (735, 478, 812, 504),
    ),
    "RESERVE": (
        "reserve_use",
        (416, 71, 548, 92),
        (209, 281, 751, 322),
        (361, 185, 430, 255),
        (606, 447, 675, 475),
    ),
    "VIAL": (
        "vial_page",
        (416, 71, 548, 92),
        (367, 278, 594, 301),
        (453, 188, 515, 252),
        (606, 447, 675, 475),
    ),
    "RESTORED": (
        "reserve_received",
        (447, 223, 514, 246),
        (462, 278, 492, 306),
        (419, 465, 541, 493),
    ),
    "DOVE80": (
        "dove_double",
        (433, 127, 528, 151),
        (328, 236, 372, 290),
        (406, 302, 461, 317),
        (557, 454, 641, 477),
    ),
    "DOVE40": (
        "dove_single",
        (433, 127, 528, 151),
        (328, 236, 372, 290),
        (406, 302, 461, 317),
        (557, 454, 641, 477),
    ),
    "DROPS": (
        "clock_result",
        (433, 127, 528, 151),
        (557, 454, 641, 477),
        (540, 415, 579, 446),
    ),
    "DETAIL": (
        "light1",
        (413, 95, 466, 115),
        (458, 152, 484, 175),
        (565, 179, 596, 207),
        (356, 272, 405, 285),
    ),
    "FULL": ("second_double", (366, 258, 580, 282)),
}


def reference(root, label):
    (folder,) = [p for p in root.glob("*_" + label) if p.name.partition("_")[2] == label]
    return folder


def number(reader, im, rect, pattern, red=False):
    import numpy as np

    roi = patch(im, rect)
    if red:
        roi = np.repeat(roi[:, :, 2:3], 3, axis=2)
    region = SimpleNamespace(pixels=roi, rect=tuple(2 * x for x in rect))
    results = []
    for scale, t in ((2, None), (2, 100), (2, 145), (3, None), (4, 145)):
        lines = asyncio.run(reader.ocr.read(region, scale=scale, threshold=t, invert=True))
        m = re.fullmatch(pattern, "".join("".join(l.text.split()) for l in lines))
        if m:
            results.append(tuple(int(x) for x in m.groups()))
    return results[0] if len(results) >= 2 and len(set(results)) == 1 else None


def result_energy(im):
    """The two-digit balance on a coin receipt is easy to read as one digit.

    Keep the full numerator and require the same /360 in two light-text masks.
    """
    from .menu_ocr import for_image

    lines = for_image(im)
    # Below one run the numerator turns red. Keep it in both detection
    # masks so that a white denominator alone cannot imply a balance.
    roi = im[836:892, 1166:1288, :3]
    if ((roi[:, :, 2] > 165) & (roi[:, :, 1] < 104)).sum() >= 12:
        lines.image = im.copy()
        lines.image[836:892, 1166:1288, :3] = roi[:, :, 2:3]
    readings = [
        lines.line(f"receipt.energy.{t}", (1166, 836, 1288, 892), ("light", t), score=0.92)
        for t in (160, 202)
    ]
    match = re.fullmatch(r"(0|[1-9]\d{0,2})/360", readings[0] or "")
    if match and readings[0] == readings[1] and int(match[1]) <= 360:
        return int(match[1])


async def guide_target(pixels):
    """Identify the page and visible goal without inferring any material deficits."""
    from visual_processing import WindowsOCR

    if pixels.shape[:2] != (1080, 1920):
        return None
    ocr = WindowsOCR()

    async def text(box):
        l, t, r, b = box
        region = SimpleNamespace(rect=box, pixels=pixels[t:b, l:r, :3])
        return ["".join(line.text.split()) for line in await ocr.read(region, scale=2)]

    if await text((695, 204, 1010, 278)) != ["培养所需材料"]:
        return None
    lines = await text((275, 833, 486, 941))
    if (
        len(lines) == 2
        and lines[0] == "培养目标"
        and re.fullmatch(r"[\u4e00-\u9fff]{1,10}", lines[1])
    ):
        return lines[1]
    return None


def empty_reserve(im, lines=None):
    """Disabled reserve card uses a dim icon, a red stock zero and a zero quantity."""
    from .nte_city import field, for_image

    icon = im[520:550, 780:808, :3]
    if ((icon[:, :, 2] > 145) & (icon[:, :, 1] < 112)).sum() < 20:
        return False
    lines = lines or for_image(im)
    return (
        field(lines, (390, 260, 404, 275)) == "0"
        and field(lines, (245, 379, 289, 402)) == "0"
        and field(lines, (296, 450, 352, 474)) == "取消"
    )


def city_phone(pixels, templates):
    """Animated phone backdrop. Require three icons AND both complete rows."""
    import cv2

    if pixels.shape[:2] != (1080, 1920) or len(templates) != 3:
        return False
    if not all(
        cv2.matchTemplate(patch(pixels, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= limit
        for (box, ref), limit in zip(templates, (0.90, 0.92, 0.82))
    ):
        return False
    from .nte_city import field, for_image

    reader = for_image(pixels)
    return (
        field(reader, (705, 250, 922, 282)) == "商城活动都市大亨环期赏令"
        and field(reader, (750, 399, 919, 428)) == "羁遇编队好友"
    )


def selected_vial(pixels):
    """The free 60-point bottle must be the only pink-framed card."""
    if pixels.shape[:2] != (1080, 1920):
        return False

    def selected(x):
        b, g, r = patch(pixels, (x - 39, 182, x + 39, 260)).astype("int16").transpose(2, 0, 1)[:3]
        pink = (r - g > 65) & (b - g > 12) & (r > 175)
        return (
            min(pink[:12].sum(), pink[-12:].sum(), pink[:, :12].sum(), pink[:, -12:].sum()) >= 240
        )

    if not selected(485) or selected(396) or selected(573):
        return False
    from .nte_city import field, for_image

    o = for_image(pixels)
    return (
        field(o, (415, 64, 548, 101)) == "请选择补充方式"
        and "使用后可恢复60点「本性像素」" in field(o, (349, 276, 639, 306))
        and field(o, (597, 442, 681, 474)) == "使用"
    )


class GrowthVision(Vision):
    def __init__(self, root):
        super().__init__(root / "dev1")
        dev = root / "dev2"
        specs = {
            name: (reference(dev, label).name, *rects)
            for name, (label, *rects) in SPECS.items()
            if name != "FULL"
        }
        self.templates.update(Templates(dev, "nte", self.version, specs).templates)

        def sample(label, i=0):
            folder = reference(dev, label)
            rows = events(folder)
            if (rows[0]["source"], rows[0]["game"], rows[0]["version"]) != (
                "codex",
                "nte",
                self.version,
            ):
                raise ValueError(label)
            return load_image(folder, [e for e in rows if e["event"] == "frame"][i])

        def add(name, label, rect, i=0):
            self.templates[name] = [(rect, patch(sample(label, i), rect).copy())]

        add("FULL", "second_double", SPECS["FULL"][1], -1)
        add("ONE", "vial_page", (251, 381, 284, 400))
        add("TAPE_RESULT", "clock_result", (118, 221, 843, 320))
        self.generic = {}
        for label, key, boxes in [
            ("gift_today", "EVENT_UNKNOWN", [(16, 15, 96, 47), (904, 20, 928, 44)]),
            (
                "target_needs",
                "UNKNOWN_TARGET",
                [(43, 218, 67, 250), (53, 16, 128, 43), (359, 110, 467, 136)],
            ),
        ]:
            a = sample(label)
            self.generic[key] = [(r, patch(a, r).copy()) for r in boxes]
        self.world_refs = [
            [
                (r, patch(sample(label), r).copy())
                for r in ((670, 14, 730, 51), (788, 12, 898, 51), (142, 35, 159, 53))
            ]
            for label in ("dove3_done", "world_f1", "world_bp")
        ]
        self.icons = sample("clock_result")
        self.stage = None
        self.extra = {}
        for name in (
            "clock_battle",
            "clock_mid2",
            "dove_start",
            "dove_end",
            "dove2_scene",
            "light1",
            "light2",
            "dark1",
            "dark2",
            "reserve_received",
            "stock_ok",
            "reserve_use",
            "target_summary",
        ):
            self.extra[name] = sample(name)
        for name, x, y in (
            ("clock_victory", 848, 295),
            ("battle2_out", 650, 263),
            ("dove_loot", 444, 240),
        ):
            self.markers.append(patch(sample(name), (x - 6, y - 4, x + 6, y + 4)).copy())

    def use_stage(self, scene):
        self.stage = scene
        if scene in ("CLOCK", "DOVE"):
            b = self.extra["clock_battle" if scene == "CLOCK" else "dove_start"]
            self.start = patch(b, (42, 159, 71, 177)).copy()
            for key, im in (("FIGHT", b), ("SECOND", self.extra["clock_mid2"])):
                self.templates[key] = [
                    (r, patch(im, r).copy()) for r in ((41, 141, 110, 156), (10, 8, 30, 31))
                ]
            self.templates["VICTORY"] = self.templates["VICTORY"][:1]

    def match(self, image, key, threshold=0.87):
        if super().match(image, key, threshold):
            return True
        if key == "PHONE" and threshold <= 0.88 and getattr(self, "city", False):
            return city_phone(image, self.templates["PHONE"])
        if (
            key != "DETAIL"
            or not getattr(self, "city", False)
            or image.shape[:2] != (1080, 1920)
            or len(self.templates[key]) != 4
        ):
            return False
        # The 4K client rounds +0 and the substat heading in opposite directions.
        # Require all four anchors at their original score within two client pixels.
        import cv2

        for (x, y, r, b), ref in self.templates[key]:
            area = patch(image, (x - 1, y - 1, r + 1, b + 1))
            if not cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED).max() >= threshold:
                return False
        return True

    def read(self, pixels):
        if self.match(pixels, "FULL"):
            return "FULL"
        if self.match(pixels, "RECONNECT"):
            return "RECONNECT"
        if self.match(pixels, "LOOT"):
            return "LOOT"
        if self.match(pixels, "VICTORY", 0.74):
            return "VICTORY"
        if getattr(self, "gallery_practice", False) is True:
            from .nte_city import free_entry_prompt, free_exit_prompt

            if free_entry_prompt(pixels):
                return "FREE_ENTRY"
            if free_exit_prompt(pixels):
                return "FREE_EXIT"
        if getattr(self, "city", False):
            from .human_cues import matches

            if matches("nte", "pass_confirm", pixels):
                return "PASS_RECEIPT"
        if (
            max(
                self.score(pixels, "FIGHT"),
                self.score(pixels, "SECOND") if "SECOND" in self.templates else -1,
            )
            > 0.70
        ):
            return "FIGHT"
        if getattr(self, "gallery_start", None) is not None and self.score(pixels, "DROPS") > 0.45:
            from .nte_city import gallery_result

            if gallery_result(pixels):
                return "GALLERY_REWARD"
        hits = [
            name
            for name in self.templates
            # An interactable door and all modal pages have priority over the HUD.
            if not (name == "WORLD" and getattr(self, "city", False))
            and name
            not in {
                "ONE",
                "TAPE_RESULT",
                "FIGHT",
                "SECOND",
                "VICTORY",
                "RECONNECT",
                "LOOT",
                "FULL",
            }
            and self.match(pixels, name, 0.88)
        ]
        if (
            getattr(self, "city", False)
            and "TASKS_READY" in hits
            and set(hits) <= {"TASKS_READY", "TASKS_FINAL"}
        ):
            # Similar button templates cannot settle the initial vs final row set.
            from .nte_city import final_tasks, for_image

            if final_tasks(for_image(pixels)):
                return "TASKS_FINAL"
        # The transparent receipt still exposes all five claimed ticks. Close
        # that receipt first, then require a new unobstructed daily pair.
        if (
            getattr(self, "city", False)
            and "DAILY_DONE" in hits
            and pixels[198:263, 352:475, :3].max() < 175
        ):
            from .nte_city import field, for_image

            m = for_image(pixels)
            if (
                field(m, (423, 468, 536, 490)) == "点击空白区域关闭"
                and field(m, (449, 222, 511, 252)) == "获得物品"
            ):
                return "PRIZES"
            return "UNKNOWN"
        if "PRIZES" in hits and set(hits) <= {"PRIZES", "DAILY_DONE"}:
            return "PRIZES"
        if len(hits) > 1 and "DROPS" in hits:
            hits.remove("DROPS")
        if len(hits) > 1 and "WORLD" in hits and ("ARRIVED" in hits or "DOOR" in hits):
            hits.remove("WORLD")
        if not hits:
            import cv2

            # The publisher changed the reserve description. Match the selected
            # source and the button, then read the title and the resource name.
            if getattr(self, "city", False) and "RESERVE" in self.templates:
                if selected_vial(pixels):
                    return "VIAL"
                title, description, selected, use = self.templates["RESERVE"]
                if all(
                    cv2.matchTemplate(patch(pixels, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= limit
                    for (box, ref), limit in ((title, 0.76), (selected, 0.84), (use, 0.90))
                ):
                    from .nte_city import field, for_image

                    lines = for_image(pixels)
                    if (
                        field(lines, title[0]) == "请选择补充方式"
                        and "备用本性像素" in field(lines, description[0])
                        and field(lines, use[0]) == "使用"
                        and (
                            cv2.matchTemplate(
                                patch(pixels, selected[0]), selected[1], cv2.TM_CCOEFF_NORMED
                            )[0, 0]
                            >= 0.90
                            or empty_reserve(pixels, lines)
                        )
                    ):
                        return "RESERVE"

            if getattr(self, "city", False) and "RESTORED" in self.templates:
                title, energy, close = self.templates["RESTORED"]
                if all(
                    cv2.matchTemplate(patch(pixels, box), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= limit
                    for (box, ref), limit in ((title, 0.86), (energy, 0.92), (close, 0.66))
                ):
                    from .nte_city import field, for_image

                    lines = for_image(pixels)
                    if (
                        field(lines, title[0]) == "获得物品"
                        and field(lines, close[0]) == "点击空白区域关闭"
                        and re.fullmatch(r"[0-9]{1,3}/360", field(lines, (799, 24, 860, 45)))
                    ):
                        return "RESTORED"
            # Accept only the fixed reward title AND bottom close prompt.
            # The items in the centre vary with the day of the event.
            receipt = self.templates["MONTHLY_RECEIPT"]
            if all(
                cv2.matchTemplate(patch(pixels, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.72
                for r, ref in (receipt[0], receipt[-1])
            ):
                return "GIFT_RECEIPT"
            for name, regions in self.generic.items():
                if name == "UNKNOWN_TARGET":
                    tab, title, _ = regions
                    if all(
                        cv2.matchTemplate(patch(pixels, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.86
                        for r, ref in (tab, title)
                    ) and asyncio.run(guide_target(pixels)):
                        return name
                if all(
                    cv2.matchTemplate(patch(pixels, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.89
                    for r, ref in regions
                ):
                    return name
            if not getattr(self, "city", False) and any(
                all(
                    cv2.matchTemplate(patch(pixels, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.84
                    for r, ref in regions
                )
                for regions in self.world_refs
            ):
                return "WORLD"
        if not hits and getattr(self, "city", False):
            from .nte_city import city_hud

            if city_hud(pixels):
                return "WORLD"
            # The VI selector matches the checked cassette book, including its white selection ring.
            r, ref = self.templates["CLOCK"][1]
            if cv2.matchTemplate(patch(pixels, r), ref, cv2.TM_CCOEFF_NORMED)[0, 0] > 0.90:
                from .nte_city import gallery

                if gallery(pixels):
                    return "GALLERY"
            from .nte_city import panel

            identification = panel(pixels)
            if identification:
                return identification
        if not hits:
            # Only after the native reader, including any overlays and city panels.
            from .nte_return import return_world

            if return_world(pixels):
                return "WORLD"
            # Both the session and its VP verifier use this same reader.
            # Never override a popup, ambiguous template match or world HUD.
            from ..navigation_badges import support

            if support("nte", "PHONE", pixels):
                return "PHONE"
        return hits[0] if len(hits) == 1 else "UNKNOWN"

    @staticmethod
    def balance(reader, scene, images):
        if scene in ("COIN", "DOVE", "CLOCK", "GALLERY"):
            rect = (799, 24, 860, 45)
        elif scene in ("DROPS", "GALLERY_REWARD", "DOVE40", "DOVE80", "SINGLE", "DOUBLE"):
            rect = (585, 417, 644, 445)
        else:
            return None
        if len(images) != 2:
            return None
        if scene in ("DOUBLE", "SINGLE", "GALLERY_REWARD"):
            a, b = [result_energy(im) for im in images]
            if a is not None or b is not None:
                return a if a == b else None
        values = [number(reader, im, rect, r"(\d{1,3})/360", True) for im in images]
        if values[0] and values[0] == values[1] and values[0][0] <= 360:
            return values[0][0]
        if rect[0] == 799 and all(im[56:82, 1598:1628, 2].max() < 90 for im in images):
            # A single digit has a much larger blank left margin. Never crop
            # a visible leading digit when retrying OCR.
            values = [number(reader, im, (814, 24, 860, 45), r"(\d)/360", True) for im in images]
            if values[0] and values[0] == values[1]:
                return values[0][0]
        if rect[0] == 585:
            values = [
                number(reader, im, (588, 417, 644, 445), r"(\d{1,3})/360", True) for im in images
            ]
            if values[0] and values[0] == values[1] and values[0][0] < 40:
                return values[0][0]
        return Vision.balance(reader, "COIN" if rect[0] == 799 else "DOUBLE", images)

    def supply(self, reader, im, kind):
        if kind not in ("RESERVE", "VIAL") or self.read(im) != kind:
            return None
        if kind == "RESERVE" and getattr(self, "city", False) and empty_reserve(im):
            return 0, 0
        stock = reader.read(
            im,
            (367, 259, 425, 276) if kind == "RESERVE" else (460, 259, 506, 276),
            r"(\d+)",
        )
        if kind == "VIAL" and self.match(im, "ONE", 0.98):
            amount = (1,)
        else:
            amount = number(reader, im, (245, 379, 289, 402), r"(\d+)")
            if not amount and getattr(self, "city", False) and kind == "VIAL" and selected_vial(im):
                from .nte_city import field, for_image

                if field(for_image(im), (245, 379, 289, 402)) == "1":
                    amount = (1,)
            if not amount and getattr(self, "city", False) and kind == "RESERVE":
                from .nte_city import field, for_image

                digits = field(for_image(im), (245, 379, 289, 402))
                if (
                    re.fullmatch(r"[0-9]{1,3}", digits)
                    and type(stock) is int
                    and 0 < int(digits) <= min(stock, 360)
                ):
                    amount = (int(digits),)
        return stock, amount[0] if amount else None

    def totals(self, reader, im):
        if self.read(im) != "TOTAL":
            return None
        return [
            number(reader, im, box, r"(\d+)/(\d+)")
            for box in (
                (735, 187, 777, 201),
                (787, 187, 829, 201),
                (838, 186, 879, 202),
            )
        ]

    def facing_curtain(self, im):
        import cv2

        rect = (365, 194, 605, 295)
        return (
            cv2.matchTemplate(
                patch(im, rect),
                patch(self.extra["dove_end"], rect),
                cv2.TM_CCOEFF_NORMED,
            )[0, 0]
            > 0.50
        )

    def drops(self, im):
        """Locate fully visible S icons only. Clipped rewards remain for review."""
        import cv2

        if getattr(self, "gallery_start", None) is not None:
            from .nte_cards import gallery_slots

            return gallery_slots(im)

        result = []
        for x in range(152, 808, 86):
            candidates = []
            for name, ref in [("失落光芒", 152), ("迪亚波罗斯", 410)]:
                crop = patch(im, (x - 35, 228, x + 35, 297))
                anchor = patch(self.icons, (ref - 25, 237, ref + 25, 287))
                if cv2.matchTemplate(crop, anchor, cv2.TM_CCOEFF_NORMED).max() > 0.93:
                    candidates.append(name)
            if len(candidates) == 1:
                result.append((x, candidates[0]))
        return result

    def cassette(self, im):
        import cv2

        if self.read(im) != "DETAIL":
            return None

        def same(a, b, threshold=0.96):
            return cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] > threshold

        def lookup(box, choices):
            found = {
                value
                for key, value in choices.items()
                if same(patch(im, box), patch(self.extra[key], box))
            }
            return next(iter(found)) if len(found) == 1 else None

        name = lookup((459, 126, 543, 150), {"light1": "失落光芒", "dark1": "迪亚波罗斯"})
        main = lookup(
            (357, 249, 508, 268),
            {"light1": "暴击伤害", "light2": "咒", "dark1": "攻击力%", "dark2": "光"},
        )
        # Match a complete line, including flat vs percentage and the value.
        stats = {
            "light1": ["防御力", "暴击伤害", "生命值", "伤害增加"],
            "light2": ["攻击力%", "暴击率", "防御力", "环合强度"],
            "dark1": ["暴击伤害", "生命值%", "攻击力", "生命值"],
            "dark2": ["攻击力%", "暴击率", "伤害增加", "攻击力"],
        }
        subs = []
        for y in (295, 318, 341, 364):
            row = patch(im, (354, y - 11, 526, y + 11))
            found = {
                value
                for key, labels in stats.items()
                for cy, value in zip((295, 318, 341, 364), labels)
                if cv2.matchTemplate(
                    row,
                    patch(self.extra[key], (357, cy - 8, 521, cy + 8)),
                    cv2.TM_CCOEFF_NORMED,
                ).max()
                > 0.94
            }
            subs.append(next(iter(found)) if len(found) == 1 else None)

        # The historical templates cover two clock sets only. Read the actual
        # title and each row for the gallery, including the flat/percent unit.
        if getattr(self, "gallery_start", None) is not None or not (name and main and all(subs)):
            from .nte_cards import detail

            name, main, subs = detail(im) or (None, None, [None] * 4)

        def brightness(x):
            return int(patch(im, (x - 6, 116, x + 6, 127)).mean(axis=2).max())

        a, b = brightness(557), brightness(592)
        mark = (
            "none"
            if max(a, b) < 145
            else "discard"
            if a > 175 and b < 145
            else "lock"
            if b > 175 and a < 145
            else "unknown"
        )
        return {
            "set": name,
            "main": main,
            "subs": subs,
            "mark": mark,
            "level": 0,
            "rank": "S",
            "verified": bool(name and main and all(subs)),
        }
