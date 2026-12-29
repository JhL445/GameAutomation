"""Observe the tree, payment rows, settlement and practice exits independently."""

import re

from .genshin_rewards import Cue, interaction
from .menu_ocr import for_image
from .human_cues import matches


def balance(lines, box):
    label = lines.line("balance", box, ("light", 188))
    result = re.fullmatch(r"(0|[1-9]\d?|1\d\d|200)/200", label)
    return int(result[1]) if result else None


def tree_panel(image):
    lines = for_image(image)
    title = lines.line("tree", (852, 231, 1063, 320), ("dark", 129))
    if title == "提示":
        prompt = lines.line("leave", (667, 466, 1265, 569), ("dark", 128))
        if (
            re.fullmatch("尚未领取当前秘境的奖励[,，]是否退出[?？]", prompt)
            and lines.line("confirm", (1104, 714, 1270, 796), ("light", 163)) == "确认"
            and lines.line("cancel", (681, 711, 845, 797)) == "取消"
        ):
            return Cue("UNCLAIMED_EXIT", lines.box("confirm"))
    if title != "石化古树":
        return None
    amount = balance(lines, (1358, 26, 1534, 76))
    row = lines.line("price", (666, 461, 1055, 528), ("dark", 170))
    if (
        amount is not None
        and re.fullmatch(r"使用40个原粹树脂[,，]获取2次产出", row)
        and lines.line("use", (1215, 456, 1332, 538), ("light", 160)) == "使用"
    ):
        return Cue("DOUBLE", lines.box("use"), amount)
    return Cue("TREE_MENU")


def settlement(image, model, *, repeat=False):
    if not model.match(image, "LOOT", 0.86):
        return None
    lines = for_image(image)
    if (
        lines.line("exit", (657, 965, 857, 1028), ("dark", 135)) != "退出秘境"
        or lines.line("repeat", (1110, 967, 1282, 1024), ("dark", 130)) != "继续挑战"
    ):
        if not matches("genshin", "again", image):
            return None
        # No OCR geometry on a missed label. Only use the fitted button interior.
        box = (1110, 972, 1280, 1019) if repeat else (677, 972, 828, 1019)
    else:
        box = lines.box("repeat" if repeat else "exit")
    amount = balance(lines, (1743, 31, 1888, 78))
    # Artifact domains put lock assistance where the normal resin counter
    # sits. Require the actual header before looking one column to its left.
    if amount is None and lines.line("assist", (1773, 31, 1880, 68), ("light", 185)) == "锁定辅助":
        amount = balance(lines, (1541, 24, 1678, 70))
        if amount is None:
            amount = balance(lines, (1526, 29, 1705, 71))
    return Cue("REPEAT" if repeat else "LEAVE", box, amount)


def centered_stairs(image):
    """Before the trunk is visible, look for parallel steps either side of the avatar."""
    import cv2

    if image.shape[:2] != (1080, 1920):
        return False
    gray = cv2.cvtColor(image[296:688, 544:1376, :3], cv2.COLOR_BGR2GRAY)
    rows = cv2.Sobel(cv2.resize(gray, (104, 98), interpolation=cv2.INTER_AREA), cv2.CV_32F, 0, 1)
    edges = rows[:, 10:43].mean(1) * rows[:, 63:94].mean(1)
    return float(edges.mean()) >= 1100 and (edges > 1900).sum() >= 10


def stair_lights(image):
    """Estimate the stair axis from paired braziers when the pale trunk blends into snow.

    Return a 960-wide steering coordinate only. Lights never authorize F or a
    reward. The lower, foreground pair may be off-axis after an oblique entry.
    """
    from itertools import combinations
    import cv2
    import numpy as np

    if image.shape[:2] != (1080, 1920):
        return None
    b, g, r = cv2.split(image[:410, :, :3].astype(np.int16))
    warm = ((r > 243) & (g > 191) & (g - b > 24) & (r >= g)).astype(np.uint8)
    blobs = cv2.morphologyEx(warm, cv2.MORPH_CLOSE, np.ones((4, 4), np.uint8))
    shapes = cv2.connectedComponentsWithStats(blobs)[2][1:].tolist()
    flames = [
        (x + w // 2, y + h // 2, w, h)
        for x, y, w, h, area in shapes
        if area >= 55
        and 15 <= w < 142
        and 9 <= h < 144
        and 120 < x
        and x + w // 2 < 1595
        and y + h // 2 < 335
        and (y < 295 or abs(x - 950) > 245)
    ]
    if not 2 <= len(flames) <= 12:
        return None
    pairs = []
    for (x, y, w, h), (xx, yy, ww, hh) in combinations(flames, 2):
        gap = abs(x - xx)
        if (
            145 < gap < 1390
            and abs(y - yy) < max(8, 0.048 * gap)
            and 4 * max(w, ww) < gap < 18 * min(w, ww)
            and max(h, hh) < min(h, hh) * 2.6
            and max(w, ww) < min(w, ww) * 2.4
        ):
            pairs.append((y + yy, (x + xx) // 4))
    if pairs:
        return min(pairs)[1]


def distant_stairs(image, *, oblique=False):
    """Paired high and low braziers flank the staircase in snow-lit domains.

    Require a second, wider pair. A lone flame, HUD or central character
    effect is not a target. This estimates heading only, never interaction.
    """
    from itertools import combinations
    import cv2
    import numpy as np

    if image.shape[:2] != (1080, 1920):
        return None
    b, g, r = cv2.split(cv2.resize(image[:440, :, :3], (960, 220)).astype(np.int16))
    warm = ((r > 243) & (g > 178) & (g - b > 13) & (r >= g)).astype(np.uint8)
    blobs = cv2.morphologyEx(warm, cv2.MORPH_CLOSE, np.ones((4, 4), np.uint8))
    top = 42 if oblique else 90
    marks = [
        (x + w // 2, y + h // 2, w, h)
        for x, y, w, h, area in cv2.connectedComponentsWithStats(blobs)[2][1:]
        if area >= 16
        and 6 <= w < 54
        and 4 <= h < 40
        and 60 < x < 852
        and top < y < 206
        and abs(x + w // 2 - 810) > 22
    ]
    if not 4 <= len(marks) <= 12:
        return None
    pairs = []
    for (x, y, w, h), (xx, yy, ww, hh) in combinations(marks, 2):
        gap = abs(xx - x)
        if (
            65 < gap < 500
            and abs(y - yy) < max(5, gap * 0.055)
            and 3 * max(w, ww) < gap < 21 * min(w, ww)
            and max(h, hh) <= 2 * min(h, hh)
        ):
            pairs.append(((x + xx) // 2, (y + yy) // 2, gap))
    if oblique:
        # From the side, the near pair brackets the ramp mouth. Steering
        # directly at the distant tree can send the player into the railing.
        candidates = [
            (x + 2 * u) // 3
            for x, y, gap in pairs
            for u, v, wide in pairs
            if 85 < gap < 215
            and 17 <= v - y <= 62
            and 1.5 * gap < wide < 2.55 * gap
            and abs(x - u) <= 1.30 * gap
        ]
    else:
        candidates = [
            (2 * x + u) // 3
            for x, y, gap in pairs
            for u, v, wide in pairs
            if 9 <= v - y <= 56 and 1.45 * gap < wide < 2.9 * gap and abs(x - u) <= 0.45 * gap
        ]
    if candidates and max(candidates) - min(candidates) <= 35:
        return int(np.median(candidates))


def pale_trunk(image):
    """Locate a cool, nearly white trunk in a snowy domain, not the blue terrain.

    The pale vertical region must stand apart from two darker backdrops.
    This is a heading estimate only, never proof of arrival or a usable tree.
    """
    import cv2
    import numpy as np

    im = cv2.resize(image[:670, :, :3], (480, 168), interpolation=cv2.INTER_AREA)
    b, g, r = cv2.split(im.astype(np.int16))
    _, s, v = cv2.split(cv2.cvtColor(im, cv2.COLOR_BGR2HSV))
    mask = ((s < 40) & (v > 160) & (r >= g - 3) & (b >= g - 9) & (b < r + 20) & (g > 155)).astype(
        "uint8"
    )
    out = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((7, 4), np.uint8))
    regions = cv2.connectedComponentsWithStats(out)[2][1:]
    candidates = []
    for x, y, w, h, area in regions:
        if (
            not 40 < x < 398
            or not 5 < y < 78
            or not 9 <= w <= 62
            or h < max(35, 1.55 * w)
            or area < w * h * 0.42
            or y + h < 76
            or x + w * 2 >= 475
        ):
            continue
        band = g[y + h // 2 : y + h]
        left, right = band[:, x - w : x], band[:, x + w : x + 2 * w]
        center = band[:, x : x + w].mean()
        if left.size and right.size and center - max(left.mean(), right.mean()) > 24:
            candidates.append(int(2 * x + w))
    return candidates[0] if len(candidates) == 1 else None


def view_heading(image):
    """Degrees clockwise from east on the fixed-north 1080p minimap, or None."""
    import cv2
    import numpy as np

    # Polar samples around the camera cone, not the player arrow.
    rad = np.arange(360, dtype=np.float32)[:, None] * np.float32(np.pi / 180)
    rings = np.arange(21, 74, dtype=np.float32)[None, :]
    gray = cv2.cvtColor(image[:215, :270, :3], cv2.COLOR_BGR2GRAY)
    values = cv2.remap(
        gray, 168 + np.cos(rad) * rings, 125 + np.sin(rad) * rings, cv2.INTER_LINEAR
    ).astype(np.float32)
    diff = np.roll(values, -2, 0) - np.roll(values, 2, 0)
    gain = np.clip(diff, -32, 32).mean(axis=1)
    start = np.roll(gain, 45)
    end = -np.roll(gain, -45)
    score = np.minimum(start, end) + 0.25 * (start + end)
    angle = int(np.argmax(score))
    other = score[np.abs((np.arange(360) - angle + 180) % 360 - 180) > 10].max()
    if score[angle] >= 17 and score[angle] - other >= 7:
        return angle


def gateway(image):
    """Light tree cores framed by a pair of warm uprights beyond the arena."""
    import cv2
    import numpy as np

    im = cv2.resize(image[:600, :, :3], (480, 150), interpolation=cv2.INTER_AREA)
    b, g, r = cv2.split(im.astype(np.int16))
    pale = ((g > 167) & (abs(b - g) < 24) & (abs(r - g) < 28)).astype(np.float32)
    warm = ((r > g + 13) & (r > b + 3) & (g > 78) & (b > 68)).astype(np.float32)
    points = []
    for scale in (12, 18, 26, 36):
        radius = scale * 2
        span = min(76, scale * 3)
        white = cv2.boxFilter(pale, -1, (scale, span))
        flank = cv2.boxFilter(warm, -1, (scale, span))
        light = cv2.boxFilter(im[:, :, 1].astype(np.float32), -1, (scale, span))
        sl = slice(span // 2, 106 - span // 4)

        def center(a):
            return a[sl, radius:-radius]

        def dimmer(a):
            return np.maximum(a[sl, : -2 * radius], a[sl, 2 * radius :])

        sides = np.minimum(flank[sl, : -2 * radius], flank[sl, 2 * radius :])
        contrast = center(light) - dimmer(light)
        ok = (center(white) > 0.38) & (sides > 0.21) & (contrast > 20)
        # Reject the central avatar/halo below the skyline before ranking.
        # A distant gate must have a visible core above the avatar's head.
        xx = np.arange(radius, im.shape[1] - radius)
        yy = np.arange(sl.start, sl.stop)[:, None]
        ok &= (abs(xx - 240) > 48) | (yy < 78)
        score = (center(white) + sides + contrast / 110) * ok
        _, quality, _, (x, y) = cv2.minMaxLoc(score)
        if quality >= 1.50:
            points.append((round(quality, 2), (x + radius) * 2))
    if points and max(x for _, x in points) - min(x for _, x in points) < 50:
        return max(points)[1]


def near_trunk(image):
    """At the foot of the stairs the top of the pale trunk leaves the frame.

    Measure only a continuous vertical band touching the upper edge, with
    darker columns on both sides. A centered tree does not imply arrival.
    """
    import cv2
    import numpy as np

    im = cv2.resize(image[:660, :, :3], (480, 165), interpolation=cv2.INTER_AREA)
    b, g, r = cv2.split(im.astype(np.int16))
    pale = ((b >= g - 8) & (b <= g + 32) & (abs(r - g) < 14) & (g >= 160)).astype("uint8")
    out = cv2.morphologyEx(pale, cv2.MORPH_OPEN, np.ones((10, 5), np.uint8))
    out = cv2.morphologyEx(out, cv2.MORPH_CLOSE, np.ones((4, 7), np.uint8))
    candidates = []
    for x, y, w, h, area in cv2.connectedComponentsWithStats(out)[2][1:]:
        if (
            y > 10
            or x < 12
            or x + w > 468
            or not 24 <= w <= 136
            or h < max(46, 0.78 * w)
            or area < h * w * 0.46
        ):
            continue
        band = g[y : y + h]
        core = band[:, x : x + w].mean()
        if (
            core >= 170
            and core - max(band[:, x - 10 : x].mean(), band[:, x + w : x + w + 10].mean()) >= 10
        ):
            candidates.append(int(2 * x + w))
    return candidates[0] if len(candidates) == 1 else None


def tree_axis(model, image):
    """Ungated horizontal proposal for comparing the existing L1 detectors."""
    x = near_trunk(image)
    if x is None:
        x = model.trunk(image)
    if x is None:
        x = pale_trunk(image)
    if x is None:
        x = gateway(image)
    return x


def fast_tree(model, image, index, *, locator=None):
    """Movement-only pass. Never infer an F prompt or a blind sweep here."""
    from apps.genshin.agent import tree_direction as steer

    if (
        not model.after_clear(image)
        or model.match(image, "EXIT", 0.60)
        or model.match(image, "ABORT", 0.72)
        or model.match(image, "TREE", 0.78)
        or matches("genshin", "tree", image)
    ):
        return None
    x = tree_axis(model, image) if locator is None else locator(image)
    if x is None:
        return None
    if index < 9 and abs(x - 480) > 270 and centered_stairs(image):
        return Cue("TRUNK", value="field_walk")
    return Cue("TRUNK", value=steer(x, index)[1])


def tree_direction(model, image, index):
    """Only scan within a verified post-clear HUD. Never move under a modal."""
    from apps.genshin.agent import tree_direction as steer

    if (
        not model.after_clear(image)
        or model.match(image, "EXIT", 0.60)
        or model.match(image, "ABORT", 0.72)
        or tree_panel(image)
    ):
        return None
    if (model.match(image, "TREE", 0.78) or matches("genshin", "tree", image)) and interaction(
        for_image(image)
    ) == "领取奖励":
        return Cue("IN_RANGE")
    x = near_trunk(image)
    if x is None:
        x = model.trunk(image)
    if x is None:
        x = pale_trunk(image)
    if x is None:
        x = model.trunk(image, scale=2)
    if x is None:
        x = gateway(image)
    if x is None:
        lights = distant_stairs(image)
        if lights is None:
            lights = stair_lights(image)
        if lights is not None:
            return Cue("STAIRS", value=steer(lights, index)[1])
    if index < 9 and centered_stairs(image) and (x is None or abs(x - 480) > 270):
        return Cue("TRUNK", value="field_walk")
    kind, op = steer(x, index)
    return Cue(kind, value=op)


def domain_start(image, model):
    return (
        model.match(image, "INSIDE", 0.53)
        and model.match(image, "START", 0.79)
        and interaction(for_image(image)) == "启动"
    )


def current_party(image):
    lines = for_image(image)

    def slot(j):
        box = (1610, 248 + j * 91, 1773, 287 + j * 91)
        # On snow the grass touches the white active-slot text. Relocate
        # brighter strokes, retaining the OCR threshold and two-frame match.
        return lines.line(f"slot{j}", box, ("light", 201)) or lines.line(
            f"slot{j}_snow", box, ("light", 235)
        )

    names = tuple(slot(j) for j in range(4))
    return names if all(names) and len(set(names)) == 4 else None


def health_ink(image):
    """Cross-check OCR against the green portion of a 1080p active HP bar."""
    import numpy as np

    b, g, r = np.moveaxis(image[1005:1015, 808:1112, :3].astype(np.int16), 2, 0)
    green = ((g > 140) & (g - r > 24) & (g - b > 24)).sum(axis=0) >= 4
    occupied = np.flatnonzero(green)
    if len(occupied) >= 10 and green[:16].sum() >= 9:
        return int(occupied[-1] + 1) / len(green)


def active_hp(image):
    text = for_image(image).read("practice.hp", (883, 994, 1040, 1025), pad=2, min_score=0.90)
    match = re.fullmatch(r"(\d{1,6})/(\d{4,6})", (text or "").replace(" ", ""))
    if match:
        current, maximum = map(int, match.groups())
        if 0 <= current <= maximum and maximum > 0:
            fraction = health_ink(image)
            if fraction is not None and abs(current / maximum - fraction) > 0.14:
                # A glyph beside the bar can look like an extra digit. Do not
                # repair a numeric value by guessing the character's max HP.
                return None
            return current, maximum


def bench_percent(im, slot):
    import numpy as np

    y = (291, 382, 474, 565)[slot - 1]
    b, g, r = np.moveaxis(im[y - 5 : y + 6, 1686:1768, :3].astype(np.int16), 2, 0)
    fill = (g > 140) & (g - r > 24) & (g - b > 24)
    return min(100, int(fill.sum(axis=1).max()) * 100 // 70)


def sampler_open(im):
    """Xilonen HUD at 1080p. Look for two unfilled cells on the curved gold gauge."""
    import cv2
    import numpy as np

    if getattr(im, "shape", ())[:2] != (1080, 1920):
        return False
    b, g, r = np.moveaxis(im[460:646, 600:974, :3].astype(np.int16), 2, 0)
    dark = (r > 88) & (r < 222) & (b < 60) & (r > g * 1.35) & (g > b + 25) & (g < 145)
    gold = (r > 220) & (g > 158) & (r - b > 80)
    stats = cv2.connectedComponentsWithStats(dark.astype(np.uint8))[2][1:]
    cells = [
        (int(x), int(y), int(w))
        for x, y, w, h, area in stats
        if 7 <= w <= 24
        and 5 <= h <= 19
        and area > 34
        and gold[max(0, y - 4) : y + h + 4, max(0, x - 4) : x + w + 4].mean() > 0.22
    ]
    return any(
        1 <= x - u <= 0.86 * w and 0.64 * w <= v - y <= 1.55 * w and abs(w - z) <= 4
        for x, y, w in cells
        for u, v, z in cells
    )


def lit_party_burst(image, slot):
    """Known steel roster. A colored, full disc without a bright glyph is still unavailable."""
    import cv2
    import numpy as np

    hue = {2: (10, 34), 3: (82, 112), 4: (117, 163)}.get(slot)
    if not hue or getattr(image, "shape", ())[:2] != (1080, 1920):
        return False
    h, s, v = cv2.split(cv2.cvtColor(image[919:1018, 1770:1870, :3], cv2.COLOR_BGR2HSV))
    lit = (h >= hue[0]) & (h <= hue[1]) & (s >= 76) & (v > 199)
    white = (s < 68) & (v > 224)
    # Require a ring around the glyph, not one large patch of elemental FX.
    y, x = np.ogrid[:99, :100]
    ring = ((x - 49) ** 2 + (y - 49) ** 2 >= 42**2) & ((x - 49) ** 2 + (y - 49) ** 2 < 49**2)
    return bool(lit.mean() > 0.44 and 0.12 < white.mean() < 0.48 and lit[ring].mean() > 0.48)


def support_ready(im, lead=1):
    """Require an illuminated Geo burst and a damaged opener in its live slot."""
    import numpy as np

    b, g, r = np.moveaxis(im[920:1015, 1810:1900, :3].astype(np.int16), 2, 0)
    return bool(
        ((r >= 215) & (g > 133) & (r - b > 108)).mean() > 0.26
        and 20 <= bench_percent(im, lead) < 68
    )


def protect_rotation(frames, next_slot):
    """Cheap bar prefilter, then require two low readings and a healthy successor."""
    if len(frames) != 2 or next_slot not in (1, 2, 3, 4):
        return False
    values = []
    for frame in frames:
        im = frame.pixels
        if im is None or getattr(im, "shape", ())[:2] != (1080, 1920):
            return False
        bar = health_ink(im)
        if (bar is not None and bar > 0.60) or bench_percent(im, next_slot) < 60:
            return False
        hp = active_hp(im)
        # One missing digit must not authorize a long hold. Accept one
        # numeric reading plus a corroborating low bar on the other image.
        if hp is None:
            if bar is None or bar >= 0.55:
                return False
            continue
        if hp[0] <= 0 or 100 * hp[0] >= 55 * hp[1]:
            return False
        values.append(hp)
    return bool(values) and values[0][1] == values[-1][1]


def party_health(model, frames, *, minimum=55):
    """Stationary world/start HUD only. Bench bars are estimates, not exact HP."""
    readings = []
    unknown = {"status": "unknown"}
    for frame in frames:
        im = frame.pixels
        slot = model.slot(im)
        if slot not in (1, 2, 3, 4) or im.shape[:2] != (1080, 1920):
            return unknown
        hp = active_hp(im)
        if not hp:
            return unknown
        values = []
        for i in range(1, 5):
            if i == slot:
                values.append(100 * hp[0] // hp[1])
                continue
            values.append(bench_percent(im, i))
        readings.append((slot, values))
    if len(readings) != 2 or readings[0][0] != readings[1][0]:
        return unknown
    pairs = list(zip(readings[0][1], readings[1][1]))
    if any(abs(a - b) > 6 for a, b in pairs) or sum(max(a, b) > 0 for a, b in pairs) < 3:
        return unknown
    slots = [min(a, b) for a, b in pairs]
    # Empty/red bars cannot be treated as ready to fight.
    return dict(status="low" if min(slots) < minimum else "ok", active=slot, slots=slots)


DOMAIN_LABELS = {"weapon": "炼武", "talent": "精通", "artifact": "祝圣"}


def highlighted_domain_row(image):
    """Find the selected card, independent of list scroll and Sunday variants."""
    import numpy as np

    # The right side of a selected card is cream, without text or icons.
    # Reject partial rows and larger patches of the background below the list.
    strip = image[:, 410:805:4, :3]
    lit = (strip.min(axis=2) > 182).mean(axis=1) > 0.89
    edges = np.flatnonzero(np.diff(np.r_[False, lit, False]))
    rows = [
        int(y)
        for y, end in edges.reshape(-1, 2)
        if 80 <= y and end <= 1050 and 95 <= end - y <= 122
    ]
    return rows[0] if len(rows) == 1 else None


def selected_domain(image, kind):
    label = DOMAIN_LABELS.get(kind)
    if not label:
        return None
    top = highlighted_domain_row(image)
    if top is None:
        return None
    lines = for_image(image)
    text = lines.line("selected", (52, top + 6, 327, top + 57), ("dark", 139))
    match = re.fullmatch(label + r"秘境[:：]([\u4e00-\u9fff·]+)(IV|III|II|I)", text)
    return match.groups() if match else None


def selected_weapon_domain(image):
    return selected_domain(image, "weapon")


def entry_screen(image, kind="weapon"):
    lines = for_image(image)
    action = lines.line("action", (1580, 980, 1890, 1050), ("dark", 120))
    if action == "单人挑战":
        level = selected_domain(image, kind)
        if level:
            return Cue("SOLO", lines.box("action"), level)
    if action == "开始挑战":
        team = lines.line("team", (1197, 972, 1548, 1048), ("dark", 128))
        if not team:
            team = lines.line("team_inner", (1230, 981, 1520, 1048), ("dark", 145))
        if team == "快速编队":
            return Cue("TEAM", lines.box("action"))
    if (
        lines.line("mechanic", (822, 393, 1065, 474), ("light", 165)) == "地脉异常"
        and lines.line("close", (864, 642, 1074, 721), ("light", 127)) == "点击任意位置关闭"
    ):
        return Cue("LEY", lines.box("close"))
    if matches("genshin", "ley", image):
        return Cue("LEY", (870, 663, 1053, 703))
