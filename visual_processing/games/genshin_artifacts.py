"""Genshin post-payment loot only. No inventory, auto-lock settings or destruction."""

import asyncio
import re
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from visual_processing.observation import compact
from visual_processing.visual import Region, WindowsOCR

from .genshin_domain import balance as resin_balance
from .genshin_domain import settlement
from .menu_ocr import for_image


@dataclass(frozen=True)
class Tile:
    x: int
    title: str
    mark: str

    @property
    def box(self):
        return self.x - 30, 484, self.x + 30, 548


def grid(image, model, balance):
    """Match the three independent anchors before reading the fixed reward row."""
    if image.shape[:2] != (1080, 1920) or type(balance) is not int:
        return None
    result = settlement(image, model)
    if result and result.value is not None and result.value != balance:
        return None
    lines = for_image(image)
    if lines.line("assist", (1773, 31, 1880, 68), ("light", 185)) != "锁定辅助" or (
        lines.line("gain", (874, 321, 1040, 416), ("light", 179)) != "获得"
        and lines.line("gain_inner", (905, 334, 1019, 398), ("light", 185)) != "获得"
        and lines.line("gain_bright", (905, 334, 1019, 398), ("light", 210)) != "获得"
    ):
        return None
    # A one-pixel shift can miss the fixed LOOT template. Require all
    # independent labels and the same post-debit amount on this read-only path.
    if not result or result.value is None:
        if (
            lines.line("exit", (657, 965, 857, 1028), ("dark", 135)) != "退出秘境"
            or lines.line("repeat", (1110, 967, 1282, 1024), ("dark", 130)) != "继续挑战"
        ):
            return None
        amount = resin_balance(lines, (1541, 24, 1678, 70))
        if amount is None:
            amount = resin_balance(lines, (1526, 29, 1705, 71))
        if amount != balance:
            return None
    tiles = []
    for x in range(580, 1281, 140):
        b, g, r = np.median(image[453:464, x + 28 : x + 52, :3], axis=(0, 1))
        if b > 130 and b - r > 30:  # first purple tile terminates a gold run
            return tiles or None
        if not (130 < r < 192 and 80 < g < 133 and 30 < b < 89 and r - g > 30):
            return None
        title = lines.line(f"artifact{x}", (x - 68, 601, x + 68, 642), ("light", 164))
        if not re.fullmatch("[一-龥·]{3,12}", title):
            # Preserve the slot in the batch. No identity means no marking.
            title = ""
        b, g, r = image[451:473, x - 59 : x - 38, :3].astype(int).transpose(2, 0, 1)
        red = np.sum((r > 198) & (r - g > 58) & (b > 78) & (g > 92))
        mark = "lock" if red >= 75 else ("unknown" if red > 8 else "unmarked")
        tiles.append(Tile(x, title, mark))
    return None


STATS = {
    "生命值": "hp",
    "攻击力": "atk",
    "防御力": "def",
    "元素精通": "em",
    "元素充能效率": "er",
    "暴击率": "cr",
    "暴击伤害": "cd",
    "治疗加成": "heal",
    "物理伤害加成": "physical",
    **{
        k + "元素伤害加成": v
        for k, v in zip(
            "火水风雷草冰岩",
            ("pyro", "hydro", "anemo", "electro", "dendro", "cryo", "geo"),
        )
    },
}
MARKS = {
    "锁定": "lock",
    "标记为弃置": "discard",
    "取消锁定": "unlock",
    "解除锁定": "unlock",
    "取消弃置": "unmark",
    "取消弃置标记": "unmark",
}


def parse_detail(rows, title, series):
    """Accept only a whole, level-zero single panel with explicit reversible controls."""
    slots = ("生之花", "死之羽", "时之沙", "空之杯", "理之冠")
    texts = [s for s, _ in rows]
    if (
        texts.count(title) != 1
        or texts.count("+0") != 1
        or any(re.search("已装备|装备中|分解|销毁|强化至|是否", s) for s in texts)
    ):
        return None
    parts = [s for s in texts if s in slots]
    names = [s.rstrip(":：") for s in texts if s.rstrip(":：") in series]
    if len(parts) != 1 or len(names) != 1:
        return None
    actions = {MARKS[s]: tuple(box) for s, box in rows if s in MARKS}
    if len(actions) != sum(s in MARKS for s in texts):
        return None
    mark = {
        frozenset(("lock", "discard")): "new",
        frozenset(("unlock", "discard")): "lock",
        frozenset(("unmark", "lock")): "discard",
    }.get(frozenset(actions))
    if not mark:
        return None
    mains, subs = [], []
    for line in texts:
        stat = re.fullmatch(r"[·•]?([一-龥]+)(\+?)([\d,.]+)(%?)", line)
        if not stat:
            if "+" in line and line != "+0":
                return None
            continue
        key = STATS.get(stat[1])
        if not key:
            return None
        if key in ("hp", "atk", "def"):
            key += stat[4]
        elif (key == "em") == bool(stat[4]):
            return None
        (subs if stat[2] else mains).append(key)
    if len(mains) != 1 or len(subs) not in (3, 4):
        return None
    return {
        "title": title,
        "slot": parts[0],
        "set": names[0],
        "main": mains[0],
        "subs": subs,
        "level": 0,
        "rarity": 5,
        "mark": mark,
        "verified": True,
        "equipped": False,
    }, actions


def panel_origin(image):
    """Find a five-star loot card independently of its stats or toggle state."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    b, g, r = image[:350, 1100:1170, :3].astype(int).transpose(2, 0, 1)
    band = ((r > 148) & (r < 219) & (r - g > 54) & (g - b > 30)).mean(axis=1) > 0.83
    starts = [
        i for i in range(10, 275) if not band[i - 1] and band[i : i + 50].sum() >= 47 and band[i]
    ]
    # Thin decorative stripes inside the same header can produce two edges.
    if not starts or starts[-1] - starts[0] > 5:
        return None
    dy = starts[0] - 102
    b, g, r = image[446 + dy : 588 + dy, 680:1240, :3].astype(int).transpose(2, 0, 1)
    ivory = (b > 190) & (g > 205) & (r > 215) & (r - b > 9)
    edges = np.flatnonzero(ivory.mean(axis=0) > 0.75)
    if not len(edges) or not 487 <= edges[-1] - edges[0] <= 491:
        return None
    dx = round((int(edges[0]) + int(edges[-1]) - 559) / 2)
    if abs(dx) > 10:
        return None
    for x in (756, 790, 824, 857, 891):
        b, g, r = image[347 + dy : 360 + dy, x + dx - 6 : x + dx + 6, :3].mean(axis=(0, 1))
        if not (r > 230 and 175 < g < 225 and b < 93):
            return None
    return dx, dy


def panel_identity(image, origin=None):
    """Sufficient to dismiss this +0 preview, never sufficient to mark it."""
    origin = origin or panel_origin(image)
    if not origin:
        return None
    dx, dy = origin
    lines = for_image(image)
    if lines.line("level", (738 + dx, 400 + dy, 816 + dx, 447 + dy), ("light", 177)) != "+0":
        return None
    title = lines.line("title", (728 + dx, 105 + dy, 1185 + dx, 157 + dy), ("light", 177))
    return title if re.fullmatch("[一-龥·]{3,12}", title) else None


def icon_panel(image, title, *, origin=None, evidence=None):
    """Loot tooltip with separate main-stat value and an open padlock. The star is not discard."""
    origin = origin or panel_origin(image)
    proof = evidence if evidence is not None else {}
    observed = panel_identity(image, origin) if origin else None
    proof.update(stage="identity", origin=origin, title=observed)
    if not title or not origin or observed != title:
        return None
    dx, dy = origin
    lines = for_image(image)

    def text(name, box, ink=("light", 177)):
        l, t, r, b = box
        return lines.line(name, (l + dx, t + dy, r + dx, b + dy), ink)

    slot = text("slot", (729, 157, 963, 205))
    main = STATS.get(text("main", (731, 237, 1003, 276), ("light", 168)))
    value = text("value", (728, 271, 947, 333))
    name = text("set", (735, 607, 1195, 651), ("dark", 184)).rstrip("：:")
    proof.update(stage="main", slot=slot, main=main, value=value, series=name)
    if (
        not main
        or not re.fullmatch(r"\d+([.,]\d+)?%?", value)
        or slot not in ("生之花", "死之羽", "时之沙", "空之杯", "理之冠")
        or not re.fullmatch("[一-龥·]{3,14}", name)
    ):
        return None
    if main in ("hp", "atk", "def"):
        main += "%" if value.endswith("%") else ""
    elif (main == "em") == value.endswith("%"):
        return None
    subs, extra = [], {}
    for y in range(454, 600, 39):
        row = text(f"sub{y}", (742, y, 1166, y + 38), ("dark", 170))
        proof.update(stage="substat", line=len(subs) + 1, text=row)
        m = re.fullmatch(r"[·•]?([一-龥]+)\+\d+(?:\.\d+)?(%?)(\(待激活\))?", row)
        if not m or not (key := STATS.get(m[1])):
            return None
        if key in ("hp", "def", "atk"):
            key += m[2]
        elif (key == "em") == bool(m[2]):
            return None
        if m[3]:
            if len(subs) != 3:
                return None
            extra["preview"] = key
        else:
            subs.append(key)
    proof["stage"] = "padlock"
    icon = image[403 + dy : 443 + dy, 1084 + dx : 1122 + dx, :3].astype(int)
    ink = (icon.mean(axis=2) < 198) & (np.ptp(icon, axis=2) < 38)
    red = (icon[:, :, 2] > 190) & (icon[:, :, 2] - icon[:, :, 1] > 52)
    if (
        ink[17:32, 9:29].mean() > 0.76
        and ink[9:15, 11:16].mean() > 0.26
        and ink[10:15, 22:27].mean() < 0.12
        and red.sum() < 8
    ):
        mark, controls = "new", {"lock": (1086 + dx, 408 + dy, 1120 + dx, 439 + dy)}
    elif red[17:32, 9:29].mean() > 0.67 and red[8:16, 21:28].mean() > 0.22:
        mark, controls = "lock", {}
    else:
        return None
    proof["stage"] = "complete"
    return dict(
        title=title,
        slot=slot,
        set=name,
        main=main,
        subs=subs,
        level=0,
        rarity=5,
        mark=mark,
        verified=True,
        equipped=False,
        **extra,
    ), controls


def detail(image, title, series, *, evidence=None):
    origin = panel_origin(image)
    if origin:
        # An unreadable lock icon is not permission to interpret text elsewhere
        # on this page as an alternative toggle.
        return icon_panel(image, title, origin=origin, evidence=evidence)
    if evidence is not None:
        evidence["stage"] = "no_card_geometry"
    roi = Region(SimpleNamespace(pixels=image), (0, 0, 1920, 1080))
    lines = asyncio.run(WindowsOCR().read(roi, scale=1, invert=True))
    rows = [(compact(line.text), line.box_client) for line in lines]
    return parse_detail(rows, title, series)
