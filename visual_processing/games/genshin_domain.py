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
    x = model.trunk(image)
    if x is None:
        x = model.trunk(image, scale=2)
    if x is None:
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
    names = tuple(
        lines.line(f"slot{j}", (1610, 248 + j * 91, 1773, 287 + j * 91), ("light", 201))
        for j in range(4)
    )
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
        if not hp or hp[0] <= 0 or 100 * hp[0] >= 55 * hp[1]:
            return False
        values.append(hp)
    return values[0][1] == values[1][1]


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


def selected_domain(image, kind):
    label = DOMAIN_LABELS.get(kind)
    if not label:
        return None
    lines = for_image(image)
    text = lines.line("selected", (52, 478, 327, 529), ("dark", 139))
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
    if (
        action == "开始挑战"
        and lines.line("team", (1197, 972, 1548, 1048), ("dark", 128)) == "快速编队"
    ):
        return Cue("TEAM", lines.box("action"))
    if (
        lines.line("mechanic", (822, 393, 1065, 474), ("light", 165)) == "地脉异常"
        and lines.line("close", (864, 642, 1074, 721), ("light", 127)) == "点击任意位置关闭"
    ):
        return Cue("LEY", lines.box("close"))
    if matches("genshin", "ley", image):
        return Cue("LEY", (870, 663, 1053, 703))
