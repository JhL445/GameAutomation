"""L3 recognition of Katheryne's expedition dialogue, map and collection overlay."""

from .genshin_navigation import guild_greeting
from .genshin_rewards import Cue, interaction
from .menu_ocr import for_image

OPTIONS = {"探索派遣", "派遣探索", "进行探索派遣", "探索派遣奖励"}
CLAIM = {"全部领取", "一键领取", "领取全部", "全部收取", "一键收取", "全部领取奖励"}
AGAIN = {"再次派遣", "重新派遣", "一键再次派遣", "一键重新派遣", "再次探索", "重新探索"}
RUNNING = {
    "派遣中",
    "探索中",
    "正在派遣",
    "正在探索",
    "派遣成功",
    "已派遣",
    "探索派遣中",
}


def labels(lines, key, area, inks):
    # The L3 reader yields each connected label with its localized client box.
    for ink in inks:
        for text in lines.candidates(key + ink[0], area, ink):
            name = next(reversed(lines.lines))
            yield text.strip("「」 。…!！"), lines.box(name)


LIGHT = (("light", 184),)
BOTH = (("dark", 139), *LIGHT)


def button(lines, key, area, choices, inks=BOTH):
    hits = []
    for text, box in labels(lines, key, area, inks):
        if text in choices:
            if hits and max(abs(a - b) for a, b in zip(hits[0], box)) > 14:
                return None
            hits.append(box)
    if hits:
        return Cue(key, hits[0])


def dialogue(image):
    lines = for_image(image)
    if lines.line("speaker", (906, 844, 1024, 897), ("light", 176)) != "凯瑟琳":
        return None
    return button(
        lines, "EXPEDITION_OPTION", (1285, 136, 1840, 875), OPTIONS, LIGHT
    ) or guild_greeting(image)


def panel(lines, phase):
    # Re-dispatch lives on the reward overlay. The map title may be hidden.
    if phase == "claim_sent":
        return button(lines, "EXPEDITION_AGAIN", (360, 595, 1850, 1070), AGAIN)
    if phase not in ("map", "again_sent"):
        return None
    header = any(
        t in OPTIONS or t.startswith(("探索派遣限制", "派遣人数", "探索派遣上限"))
        for t, _ in labels(lines, "map", (0, 0, 820, 194), BOTH)
    )
    if not header:
        return None
    take = button(lines, "EXPEDITION_CLAIM", (0, 812, 678, 1080), CLAIM)
    if take:
        return take if phase == "map" else None
    # A still visible overlay or an unrecognized button is not a receipt.
    if button(lines, "againVisible", (360, 595, 1850, 1070), AGAIN):
        return None
    status = {t for t, _ in labels(lines, "status", (0, 90, 1920, 988), BOTH)}
    if any(t in ("已完成", "探索完成", "派遣完成", "可领取") for t in status):
        return None
    if status & RUNNING:
        return Cue("EXPEDITION_RUNNING")
    return Cue("EXPEDITION_MAP")


def read(image, phase, world):
    if world:
        if phase == "near" and interaction(for_image(image)) == "凯瑟琳":
            return Cue("RECEPTIONIST")
        return Cue("WORLD")
    if phase in ("near", "talk", "greeted"):
        return dialogue(image)
    return panel(for_image(image), phase)
