"""Private, fitted crops at VI reference size. No account or trace identifiers."""

import re
from functools import lru_cache

import cv2
import numpy as np

from .silverpalace import normalize

# Distinctive text, glyphs and badges only. Avoid learning scenery or portrait.
BOXES = {
    "start": (732, 743, 1187, 787),
    "logo": (775, 440, 1150, 563),
    "sidebar": (1830, 202, 1898, 594),
    "region": (806, 868, 1114, 910),
    "card": (907, 829, 1018, 867),
    "card_reward": (850, 829, 1070, 867),
    "hud": (128, 776, 269, 838),
    "event": (1680, 148, 1888, 217),
    "daily": (255, 215, 496, 261),
    "tick": (308, 675, 349, 701),
    "trials": (539, 211, 790, 264),
    "gear": (268, 590, 498, 664),
    "income": (200, 93, 444, 139),
    "property": (605, 917, 752, 991),
    "assist": (861, 132, 1059, 181),
    "assist_btn": (1180, 960, 1455, 1003),
    "sent": (847, 557, 1069, 624),
    "map": (1440, 965, 1760, 1025),
    "stage": (1452, 964, 1808, 1012),
    "entrance": (747, 180, 835, 242),
    "boss": (36, 248, 264, 294),
    "timer": (897, 160, 929, 195),
    "normal": (1680, 949, 1723, 993),
    "burst": (1680, 949, 1723, 993),
    "heavy": (1594, 848, 1637, 894),
    "marker": (833, 233, 868, 260),
    "loot": (1057, 543, 1154, 581),
    "pickup_key": (930, 548, 962, 579),
    "pay": (562, 350, 995, 397),
    "done": (876, 209, 1045, 267),
    "twice": (603, 393, 664, 434),
    "again": (1099, 963, 1284, 1015),
    "pass_tasks": (849, 34, 933, 107),
    "pass_rewards": (757, 34, 832, 109),
    "pass_tick": (1494, 635, 1557, 688),
    "received": (887, 197, 1031, 248),
}


def crop(im, box):
    x, y, r, b = box
    return im[y:b, x:r]


def mono(im):
    if im.shape[:2] != (1080, 1920):
        raise ValueError("expected a 1920x1080 VI reference frame")
    return cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)


def ratio(text):
    m = re.fullmatch(r".*?(\d{1,4})/(\d{1,4})", text)
    if m and 0 <= int(m[1]) <= int(m[2]) and int(m[2]):
        return {"value": int(m[1]), "limit": int(m[2])}
    return None


def thermal(im):
    # The orange liquid is luminous and flashes white when E is released.
    stripe = im[975:982, 848:1118, :3].astype(np.int16)
    b, g, r = stripe.mean(0).T
    fill = (r > 190) & (g > 124) & ((g - b > 43) | (g > 222))
    return round(float(fill.mean()), 3)


@lru_cache(maxsize=256)
def _read(shape, pixels):
    from ..l3_ocr import recognizer

    model = recognizer()
    if model is None:
        return ""
    out = model.recognize(np.frombuffer(pixels, np.uint8).reshape(shape), compact=True)
    return normalize(out.text) if (out.score or 0) >= 0.62 else ""


class SilverVision:
    def __init__(self, model):
        with np.load(model, allow_pickle=False) as data:
            self.bank = {
                k: data[k]
                for k in BOXES
                if k in data or k not in {"logo", "sidebar", "region", "pickup_key"}
            }
            for k, tiles in self.bank.items():
                x, y, r, b = BOXES[k]
                if tiles.ndim != 3 or tiles.shape[1:] != (b - y, r - x) or not len(tiles):
                    raise ValueError(k)

    def read(self, im, depth):
        gray = mono(im)
        facts = {}
        objects = []

        def score(k, dy=0, pad=0, dx=0):
            x, y, r, b = BOXES[k]
            sub = gray[y + dy - pad : b + dy + pad, x + dx - pad : r + dx + pad]
            return max(
                float(cv2.minMaxLoc(cv2.matchTemplate(sub, t, cv2.TM_CCOEFF_NORMED))[1])
                for t in self.bank[k]
            )

        def read(box):
            roi = crop(im, box)[:, :, :3]
            return _read(roi.shape, roi.tobytes()) if depth >= 3 else ""

        def obj(k, box):
            objects.append({"role": k, "box": list(box)})

        def found(k, page):
            obj(k, BOXES[k])
            return page, facts, objects

        if score("pay") > 0.78:
            if depth >= 3:
                facts["vitality"] = ratio(read((1735, 39, 1839, 77)))
                prices = []
                for y in (474, 609):
                    s = read((693, y - 35, 1089, y + 36))
                    hit = re.search(r"[×xX*](\d+)", s)
                    prices.append(int(hit[1]) if hit else None)
                facts["costs"] = prices
                # Read actual blue selection background, not the order of clicks.
                blue = []
                for y in (474, 609):
                    b, _, r = im[y - 19 : y + 19, 1160:1260, :3].mean((0, 1))
                    blue.append(b - r > 45)
                facts["multiplier"] = blue.index(True) + 1 if sum(blue) == 1 else None
            return found("pay", "PAY")
        if score("done") > 0.8 and score("again", pad=8) > 0.72:
            facts.update(double=score("twice", pad=5) > 0.76, again=True)
            obj("again", BOXES["again"])
            return found("done", "SETTLEMENT")
        if score("received") > 0.87:
            return found("received", "RECEIPT")
        if score("assist") > 0.8 and score("done") < 0.78 and score("assist_btn") > 0.72:
            return found("assist", "ASSIST")
        if score("sent") > 0.8:
            return found("sent", "DISPATCHED")
        if score("daily") > 0.84:
            checks = [20 * (i + 1) for i in range(5) if score("tick", round(-86.5 * i), 4) > 0.73]
            facts["checked"] = checks
            if depth >= 3:
                n = read((293, 763, 435, 864))
                if re.fullmatch(r"\d{1,3}", n):
                    facts["steps"] = {"value": int(n), "limit": 100}
                tasks = []
                for i in range(2):
                    dy = round(i * 156)
                    title = read((490, 315 + dy, 889, 364 + dy))
                    if not title:
                        continue
                    cta = read((1495, 325 + dy, 1648, 394 + dy))
                    points = read((1230, 332 + dy, 1390, 393 + dy))
                    n = re.search(r"\d+", points)
                    progress = ratio(read((481, 390 + dy, 882, 437 + dy)))
                    tasks.append(
                        {
                            "name": title,
                            "claim": "领取" in cta,
                            "points": int(n[0]) if n else None,
                            "progress": progress,
                        }
                    )
                facts["tasks"] = tasks
            return found("daily", "DAILY")
        if score("trials") > 0.84:
            if depth >= 3:
                facts["vitality"] = ratio(read((1556, 35, 1685, 81)))
                facts["target_label"] = read((285, 342, 405, 388))
                facts["gear"] = score("gear") > 0.72
            return found("trials", "TRIALS")
        if score("pass_tasks") > 0.82:
            facts["daily_ticks"] = sum(
                score("pass_tick", round(i * 113.5), 6) > 0.72 for i in (-2, -1, 0, 1)
            )
            return found("pass_tasks", "PASS")
        if score("pass_rewards") > 0.82:
            return found("pass_rewards", "PASS_REWARDS")
        if score("property") > 0.78:
            facts["available"] = score("income") > 0.7
            return found("property", "PROPERTY")
        if score("stage") > 0.83:
            facts["stage"] = read((1410, 86, 1743, 142))
            cost = read((1692, 910, 1745, 951))
            if cost.isdecimal():
                facts["base_cost"] = int(cost)
            return found("stage", "STAGE")
        if score("map") > 0.83:
            return found("map", "MAP")
        if score("event") > 0.8:
            return found("event", "EVENTS")
        # The reward line slides into place. Its first readable exposure can
        # be one or two pixels off even when the F glyph is already stationary.
        if score("loot", pad=3) > 0.9:
            facts["f_visible"] = "pickup_key" in self.bank and score("pickup_key", pad=3) > 0.79
            if facts["f_visible"]:
                obj("pickup_key", BOXES["pickup_key"])
            return found("loot", "PICKUP")
        if score("boss") > 0.52 or score("timer") > 0.76:
            # The UI slides horizontally during combat. Q and heavy move together.
            _, dx, normal, burst = max(
                (max(n, u), off, n, u)
                for off in (0, 60)
                for n, u in [(score("normal", pad=6, dx=off), score("burst", pad=6, dx=off))]
            )
            if max(normal, burst) > 0.64:
                heavy = score("heavy", pad=7, dx=dx)
                ult = burst > normal
                q = im[949:993, 1680 + dx : 1723 + dx, :3].mean((0, 1))
                facts.update(
                    kit="heat_swords",
                    ultimate=ult,
                    q_ready=not ult and bool(q[2] - q[0] > 42),
                    heat=thermal(im),
                    heavy=heavy > 0.51,
                )
                obj("heat", (848, 975, 1118, 982))
            return found("boss", "FIGHT")
        if score("hud", pad=4) > 0.60 or score("hud", pad=4, dx=-60) > 0.60:
            if score("entrance") > 0.75:
                return found("entrance", "ENTRANCE")
            # Bright, outlined reward glyph. Restrict candidates to the playfield.
            # Rear arrows reach y=823. Keep their entire icon in view,
            # but require a strong match below the old playfield crop.
            patch = gray[92:858, 80:1840]
            _, mask = cv2.threshold(patch, 207, 255, cv2.THRESH_BINARY)
            best = 0.56
            for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                x, y, w, h = cv2.boundingRect(c)
                if not (3 <= w <= 46 and 7 <= h <= 30):
                    continue
                x0, y0 = max(0, x - 34), max(0, y - 27)
                sub = patch[y0 : y + h + 27, x0 : x + w + 34]
                if sub.shape[0] < 27 or sub.shape[1] < 35:
                    continue
                for t in self.bank["marker"]:
                    _, v, _, (u, j) = cv2.minMaxLoc(cv2.matchTemplate(sub, t, cv2.TM_CCOEFF_NORMED))
                    if v > best and (92 + y0 + j + 13 < 605 or v >= 0.82):
                        best = v
                        left, top = 80 + x0 + u, 92 + y0 + j
                        facts["marker_x"] = left + 17
                        facts["marker_y"] = top + 13
                        box = (left, top, left + 35, top + 27)
            if "marker_x" in facts:
                obj("reward_marker", box)
                return "SEEK", facts, objects
            return found("hud", "WORLD")
        # The start caption can blink out for the entire splash interval.
        if (
            {"logo", "sidebar", "region"} <= self.bank.keys()
            and score("sidebar") > 0.92
            and score("logo") > 0.83
            and score("region") > 0.78
        ):
            obj("sidebar", BOXES["sidebar"])
            obj("region", BOXES["region"])
            return found("logo", "LOGIN")
        for k, page in (
            ("card_reward", "MONTHLY_REWARD"),
            ("card", "MONTHLY"),
            ("start", "LOGIN"),
        ):
            if score(k) > 0.7:
                return found(k, page)
        return "UNKNOWN", facts, objects
