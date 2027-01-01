"""Game-specific notification geometry, always on a separate navigation layer.

Coordinates are in the 1920 x 1080 VP reference plane. Never paint over an input
image. No detector in this module can certify a reward, cost or completed task.
"""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Badge:
    slot: str
    style: str
    box: tuple[int, int, int, int]

    def metadata(self):
        return {"slot": self.slot, "style": self.style, "box_1080": list(self.box)}


def grid(xs, ys, labels):
    return tuple(zip(labels.split(), ((x, y) for y in ys for x in xs), strict=True))


# Only corners of reviewed UI controls. A red pixel anywhere else has no meaning.
CORNERS = {
    ("starrail", "PHONE"): (
        *grid(
            (1395, 1525, 1655, 1784),
            (318, 447, 577, 707, 836),
            "shop_left shop friends assignments event_left events synthesis achievements "
            "messages pass warp character guide coop navigation tutorial "
            "party bag missions tools",
        ),
        ("mail", (1889, 355)),
        ("coop_update", (1423, 701)),
    ),
    ("starrail", "TRAVEL_LOG"): tuple((f"event_{i}", (242, 198 + i * 96)) for i in range(8)),
    ("zzz", "DAILY"): (("daily", (907, 156)), ("tier", (731, 268))),
    ("zzz", "TRAINING"): (("daily", (907, 156)),),
    ("nte", "PHONE"): grid(
        (1469, 1585, 1701, 1817),
        (434, 584, 734),
        "shop events city pass character news echo time market bond party friends",
    ),
    ("nte", "EVENT_UNKNOWN"): (("events", (200, 184)),),
    ("nte", "LOGIN_TASK"): (("daily", (126, 310)),),
    ("wuthering", "WU_TERMINAL"): (
        *grid(
            (1014, 1255, 1496, 1737),
            (154, 428, 700),
            "events shop radio wish character party data messages guide journey items achievements",
        ),
        ("next", (1782, 525)),
        ("profile", (118, 279)),
    ),
    ("wuthering", "DAILY"): (
        ("activity", (469, 122)),
        ("tasks", (118, 181)),
        ("tab_2", (118, 315)),
        ("tab_3", (118, 449)),
    ),
    ("genshin", "PAIMON"): (
        *grid(
            (263, 419, 575, 731),
            (344, 499, 654, 810, 965),
            "shop team friends achievements special_shop realm character training "
            "bag quests map events handbook wish pass coop archive character_archive unused1 unused2",
        ),
        ("news", (76, 470)),
        ("mail", (76, 579)),
    ),
    ("genshin", "DAILY"): tuple((f"book_{i}", (343, 226 + 96 * i)) for i in range(6)),
    ("silverpalace", "MENU"): (("pass", (1501, 421)), ("social", (1167, 542))),
    ("silverpalace", "PASS"): (
        ("tab", (923, 28)),
        ("daily", (408, 420)),
        ("weekly", (408, 516)),
        *((f"task_{i}", (1784, 416 + 115 * i)) for i in range(4)),
    ),
}
TEXT = {
    ("zzz", "DAILY"): (
        ("goals", 737, 154),
        ("training", 1111, 154),
        ("combat", 1298, 154),
    ),
    ("zzz", "TRAINING"): (
        ("goals", 737, 154),
        ("training", 1111, 154),
        ("combat", 1298, 154),
        ("hunt", 201, 776),
    ),
    ("nte", "EVENT_UNKNOWN"): tuple((f"event_{i}", 77, 166 + 96 * i) for i in range(9)),
    ("silverpalace", "MENU"): (
        ("events", 478, 420),
        ("daily", 588, 420),
        ("character", 698, 422),
        ("partner", 808, 422),
        ("city", 472, 541),
    ),
    ("silverpalace", "DAILY"): (("hotel", 1077, 219),),
    ("silverpalace", "TRIALS"): (("hotel", 1077, 219),),
}


def _red(game, slot, p, x, y):
    radius = 21
    l, t = x - radius, y - radius
    b, g, r = p[t : y + radius, l : x + radius, :3].astype(np.int16).transpose(2, 0, 1)
    ink = (r > 155) & (r - g > 65) & (r - b > 44) & (g < 147) & (b < 160)
    if game == "starrail" and slot == "shop":
        ink &= (r - g > 100) & (r > 185)
    for i, j, w, h, n in cv2.connectedComponentsWithStats(ink.astype("uint8"))[2][1:]:
        cx, cy = i + w // 2, j + h // 2
        if (
            abs(cx - radius) > 5
            or abs(cy - radius) > 6
            or not 0.73 < w / h < (1.55 if game == "zzz" else 1.32)
        ):
            continue
        aspect = n / (w * h)
        mid = np.s_[cy - 6 : cy + 7, cx - 4 : cx + 5]
        if game == "wuthering":
            if not (11 <= w <= 20 and 11 <= h <= 20 and 0.39 <= aspect < 0.69):
                continue
            # Pink diamond with a narrow tip at both ends.
            s = ink[j : j + h, i : i + w]
            if (
                s[[0, -1]].mean() > 0.50
                or np.abs(np.diff(s.sum(axis=1))).max() > 4
                or s[h // 2].mean() < 0.66
            ):
                continue
            style = "diamond"
        elif game == "silverpalace":
            if not (
                10 <= w <= 18 and 10 <= h <= 18 and 0.59 < aspect < 0.91 and ink[mid].mean() > 0.80
            ):
                continue
            style = "dot"
        elif game == "zzz":
            s = ink[j : j + h, i : i + w]
            if not (
                26 <= w <= 33
                and 19 <= h <= 30
                and 0.40 < aspect < 0.68
                and s[: h // 3].mean() > s[-h // 3 :].mean() + 0.24
                and (r[mid] < 90).sum() > 24
            ):
                continue
            style = "triangle"
        else:
            # White punctuation at the centre, with red on both sides.
            if not (17 <= w <= 30 and 17 <= h <= 30 and 0.48 < aspect < 0.83):
                continue
            white = (b[mid] > 156) & (g[mid] > 156) & (r[mid] > 176)
            if not (14 <= white.sum() <= 85 and white.any(axis=1).sum() >= 7):
                continue
            style = "exclamation"
        return Badge(slot, style, (int(i + l), int(j + t), int(i + l + w), int(j + t + h)))


def _text(game, slot, p, x, y):
    l, t = x - 40, y - 18
    b, g, r = p[t : y + 18, l : x + 40, :3].astype(np.int16).transpose(2, 0, 1)
    if game == "silverpalace":
        # Pale plate surrounding a dark 新 glyph. Some edges touch the icon.
        dim = 12 if slot == "city" else 0
        gold = (b > 122 - dim) & (g > 166 - dim) & (r > 179 - dim) & (r - b > 10)
        for dx in (0, -3, 3):
            core = gold[10:26, 32 + dx : 48 + dx]
            sides = gold[11:25, 21 + dx : 59 + dx][:, np.r_[0:9, 29:38]]
            if (
                0.25 < core.mean() < 0.77
                and sides.mean() > 0.84
                and (gold[:4, 28:52].mean() < 0.4 or gold[-4:, 28:52].mean() < 0.4)
                and (g[11:25, 32 + dx : 48 + dx] < 128).sum() > 32
            ):
                return Badge(slot, "new_zh", (x - 22 + dx, y - 12, x + 22 + dx, y + 12))
        return None
    yellow = (r > 178) & (g > 151) & (b < 110) & (r - b > 95)
    if game == "zzz" and yellow.sum() > 180:
        # The moving glint turns part of the same word white or pink.
        yellow |= (r > 176) & (g > 135)
    # N, E, W have separate strokes of similar height. Ignore optional '!'.
    chars = sorted(
        (int(i), int(j), int(w), int(h))
        for i, j, w, h, n in cv2.connectedComponentsWithStats(yellow.astype("uint8"))[2][1:]
        if 11 <= w <= 24 and 13 <= h <= 19 and 0.41 < n / (w * h) < 0.83
    )
    for a, c, d in zip(chars, chars[1:], chars[2:]):
        if (
            abs(a[0] - 14) <= 8
            and abs(a[1] - 10) <= 6
            and 12 <= a[2] <= 19
            and 11 <= c[2] <= 18
            and d[2] >= 18
            and all(
                abs(u[1] - v[1]) <= 2 and abs(u[3] - v[3]) <= 2 and -3 <= v[0] - u[0] - u[2] <= 4
                for u, v in ((a, c), (c, d))
            )
        ):
            return Badge(
                slot,
                "new",
                (
                    l + a[0],
                    t + a[1],
                    l + d[0] + d[2] + (10 if game == "zzz" else 0),
                    t + a[1] + a[3],
                ),
            )


def _phone_corners(image, feedback):
    # With no season pass the last eleven icons shift one column and
    # Feedback fills the final cell. Prefer the reader's explicit layout.
    if feedback is None:

        def ribbon(x):
            b, g, r = image[692:716, x : x + 80, :3].transpose(2, 0, 1)
            return bool(((r > 210) & (g > 147) & (b < 106)).mean() > 0.35)

        if ribbon(1309) != ribbon(1440):
            feedback = ribbon(1309)
    fixed = CORNERS["starrail", "PHONE"]
    if feedback is False:
        return fixed
    tail = grid(
        (1395, 1525, 1655, 1784),
        (577, 707, 836),
        "messages warp character guide coop navigation tutorial party bag missions tools feedback",
    )
    if feedback is None:
        tail = tuple(
            (name if i == 0 else f"cell_{i + 8}", point) for i, (name, point) in enumerate(tail)
        )
    return (*fixed[:8], *tail, ("mail", (1889, 355)), ("coop_update", (1293, 701)))


def scan(game, page, image, *, feedback=None):
    """Call on a known page, never a full-screen search for things to click."""
    key = game, page
    if (
        not isinstance(image, np.ndarray)
        or image.ndim != 3
        or image.shape[2] < 3
        or image.dtype != np.uint8
    ):
        return ()
    if key not in CORNERS and key not in TEXT:
        return ()
    if image.shape[:2] == (2160, 3840):
        image = cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)
    if image.shape[:2] != (1080, 1920):
        return ()
    out = []
    corners = CORNERS.get(key, ())
    if key == ("starrail", "PHONE"):
        corners = _phone_corners(image, feedback)
    for slot, (x, y) in corners:
        if slot.startswith(("unused", "shop_left", "event_left")):
            continue
        # In the travel log the selected row is wider.
        mark = _red(game, slot, image, x, y)
        if not mark and key == ("starrail", "TRAVEL_LOG"):
            mark = _red(game, slot, image, x + 17, y)
        if mark:
            out.append(mark)
    for slot, x, y in TEXT.get(key, ()):
        mark = _text(game, slot, image, x, y)
        if mark:
            out.append(mark)
    return tuple(out)


# Scenes may encode a reward state. Project only the name for diagnostics,
# never map back from a panel to a claim or completion.
ALIASES = {
    "zzz": {
        **{
            k: "DAILY"
            for k in (
                "DAILY_START",
                "DAILY_200",
                "DAILY_300",
                "DAILY_FULL",
                "DONE",
                "DISC_DAILY",
            )
        },
        "DISC_TRAINING": "TRAINING",
    },
    "wuthering": {"MENU": "WU_TERMINAL"},
    "nte": {
        "TASKS_EARNED": "LOGIN_TASK",
        "DAILY20": "LOGIN_TASK",
        "DAILY_DONE": "LOGIN_TASK",
    },
}


def annotate(reader):
    """Store decorations outside stable facts, click targets and transaction evidence."""
    obs = reader.result
    game = obs.frame.window.game
    page = ALIASES.get(game, {}).get(obs.scene, obs.scene)
    if (game, page) not in CORNERS and (game, page) not in TEXT:
        return
    feedback = (
        obs.facts.get("menu_layout") == "feedback"
        if game == "starrail" and page == "PHONE"
        else None
    )
    marks = scan(game, page, obs.frame.pixels, feedback=feedback)
    reader.note("navigation_badges", page=page, marks=[m.metadata() for m in marks])


class BadgeHistory:
    """Observe repeat visits without borrowing action authority across frames.

    Only remember slot names. An absence is reported once after two later
    views of this same panel. Even then it is not a receipt.
    """

    def __init__(self):
        self._games = {}

    def observe(self, game, instance, number, timestamp, view, *, layout=None):
        prior = self._games.get(game)
        if prior is None or prior[0] != instance:
            prior = (instance, {})
            self._games[game] = prior
        panels = prior[1]
        page = view["page"]
        if (game, page) not in CORNERS and (game, page) not in TEXT:
            return ()
        current = {m["slot"] for m in view["marks"]}
        key = page, layout
        if key in panels:
            index, stamp, seen, missing = panels[key]
            if number <= index or timestamp <= stamp:
                return ()
        else:
            seen = missing = set()
        gone = missing - current
        panels[key] = (number, timestamp, current, seen - current)
        return tuple(sorted(gone))
