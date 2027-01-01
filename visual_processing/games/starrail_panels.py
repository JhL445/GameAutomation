"""Extract observable controls from the zh-CN drop, support and team panels."""

from __future__ import annotations

import re
from hashlib import sha256

SUPPORT_NAMES = (
    (715, 589, 903, 634),
    (1031, 665, 1232, 715),
    (1335, 600, 1552, 650),
    (1653, 668, 1858, 717),
)
TEAM_NAMES = (
    (168, 713, 368, 777),
    (617, 794, 829, 846),
    (1112, 751, 1322, 803),
    (1465, 796, 1660, 843),
)
SUPPORT_BUTTON = (989, 963, 1128, 1008)
CONFIRM = (1587, 954, 1783, 1023)
LOCK = (440, 338, 471, 370)
DISCARD = (440, 393, 471, 424)
NEXT = (1582, 502, 1653, 576)


def _element(result, key, name, rect):
    result.elements.append({"id": key, "label": name, "box_client": rect})


def _crop(p, rect):
    l, t, r, b = rect
    return p[t:b, l:r, :3]


def _mark(p):
    lock, discard = _crop(p, LOCK), _crop(p, DISCARD)
    locked = (lock[:, :, 2] < 99).sum() > 110
    red = (discard[:, :, 2].astype("int16") - discard[:, :, 0] > 90).sum() > 130
    if red and not locked:
        return "discard"
    if locked and not red:
        return "lock"
    if (
        not locked
        and not red
        and all(80 < (tile.min(axis=2) > 230).sum() < 275 for tile in (lock, discard))
    ):
        return "none"
    return None


async def drop(reader, brief):
    if reader.model is None:
        return False
    from .relic_model import layout

    result = reader.result
    p = result.frame.pixels
    shift = layout(p)
    if shift is None:
        return False
    facts, scores = reader.model.predict(p, shift)
    reader.note("relic", method="normalized_glyph_centroids", offset_y=shift, scores=scores)
    words = None
    conflicts = []
    if not brief and reader.line_ocr:
        from .relic_ocr import read_drop, reconcile

        words = read_drop(reader, shift)
        missing = [k for k in ("slot", "level", "main") if facts[k] is None]
        missing.extend(f"substat{i}" for i, value in enumerate(facts["substats"]) if value is None)
        conflicts = reconcile(facts, words, reader.model, p, shift)
        if words and missing:
            reader.note("relic_crosscheck", missing_glyphs=missing, conflicts=conflicts)
        if conflicts:
            result.issues.append("relic_ocr_conflict")
            reader.note("relic_disagreement", fields=conflicts)
    if facts["level"] is None or facts["slot"] is None:
        result.issues.append("unsupported_relic_layout")
        # Evidence for leaving a detail view only. Never expose mark controls
        # when the slot or enhancement level cannot be read.
        # OCR can prove a detail panel even when the glyph classifier missed
        # the slot. Expose no item actions or invented slot/set in that case.
        header = (
            words
            and not conflicts
            and facts.get("stars") == 5
            and words["set"]
            and words["scores"].get("set", 0) >= 0.92
            and words["slot_level"] in ("头部+0", "手部+0", "躯干+0", "脚部+0")
            and words["stats"][0] == facts["main"]
            and sum(bool(x) and x == y for x, y in zip(words["stats"][1:], facts["substats"])) >= 2
        )
        if (facts["set"] or header) and facts["main"] and _mark(p) == "none":
            result.scene = "RELIC"
            result.facts.update(detail_only=True, mark="none", **facts)
            if not brief and reader.record_evidence:
                # Text and boxes are diagnostic only. Do not expose any mark
                # action or promote an OCR guess into a verified equipment stat.
                await reader.lines("relic_slot_level", (535, 700, 655, 773), scale=4, threshold=165)
                await reader.lines("relic_stats", (829, 400 + shift, 1486, 587 + shift), scale=4)
        return True
    result.scene = "RELIC"
    if brief:
        return True
    facts["mark"] = _mark(p)
    text = words["set"] if words else ""
    if not text and words and not conflicts and facts["level"] == 0 and facts["stars"] == 5:
        from .relic_ocr import piece_set

        name = piece_set(words, facts["slot"])
        if name and facts["set"] in (None, name):
            facts["set"] = text = name
            reader.note(
                "set_identity",
                method="piece_slot_and_bonus",
                piece=words["piece"],
                bonus=words["bonus"],
            )
        elif name:
            conflicts.append("set")
            result.issues.append("relic_ocr_conflict")
    if not text and not conflicts:
        text = await reader.text("set_label", (780, 595 + shift, 1150, 645 + shift))
    facts["set_verified"] = bool(text and facts["set"] == text)
    if not facts["set_verified"]:
        result.issues.append("unverified_set")
        if words and words["set"] and facts["set"]:
            conflicts.append("set")
    if any(v is None for k, v in facts.items() if k not in ("active_lines", "substats")):
        result.issues.append("incomplete_relic")
    if facts.get("active_lines") is None or not facts.get("substats") or None in facts["substats"]:
        result.issues.append("incomplete_substats")
    result.facts.update(facts)
    if facts["mark"] == "none" and facts["set_verified"] and not conflicts:
        _element(result, "lock", "锁定", LOCK)
        _element(result, "discard", "弃置", DISCARD)
    arrow = _crop(p, NEXT).min(axis=2) > 210
    if 220 <= arrow.sum() <= 430 and arrow[27:49, :35].sum() > 40:
        _element(result, "next", "下一件", NEXT)
    reader.note("mark", method="padlock_and_bin", lock=LOCK, discard=DISCARD)
    return True


def swap_icon(tile):
    """Require gold fill and both dark arrow shafts, not the avatar's hue alone."""
    b, g, r = (tile[:, :, i] for i in range(3))
    gold = (r > 210) & (b < 125) & (g > 115) & (g < 200)
    return bool(
        0.55 < gold.mean() < 0.86
        and (r[10:14, 6:23] < 100).mean() > 0.28
        and (r[15:19, 6:23] < 100).mean() > 0.28
        and gold[14, 6:23].mean() > 0.80
    )


async def _members(reader, rects):
    p = reader.result.frame.pixels
    members, slots = [], []
    for n, rect in enumerate(rects, 1):
        l, _t, r, b = rect
        name = await reader.text(f"member{n}", rect, scale=3, invert=True)
        if not re.fullmatch(r"[\u4e00-\u9fff★*·]{1,10}", name):
            name = await reader.text(f"member{n}_bright", rect, scale=3, invert=True, threshold=192)
        if not name:
            name = await reader.text(f"member{n}_retry", rect)
        name = name.replace("*", "★")
        members.append(name if re.fullmatch(r"[\u4e00-\u9fff★·]{1,10}", name) else None)
        blue, green, red = _crop(p, rect).astype("int16").transpose(2, 0, 1)
        if ((green - red > 40) & (green - blue > 25)).sum() > 800:
            tag = await reader.text(f"support{n}", (l - 40, b + 4, r, b + 59))
            if "支援" in tag:
                slots.append(n)
            else:
                reader.result.issues.append("unverified_support_tag")
    facts = reader.result.facts
    facts.update(members=members, support=bool(slots))
    if len(slots) == 1:
        facts.update(support_slot=slots[0], support_name=members[slots[0] - 1])
    if len(slots) > 1 or not all(members) or len(set(members)) != 4:
        reader.result.issues.append("incomplete_party")


async def _support(reader):
    result = reader.result
    facts, p = result.facts, result.frame.pixels
    await _members(reader, SUPPORT_NAMES)
    selected, friends, swaps = [], [], []
    for n in range(1, 7):
        y = 195 + (n - 1) * 138
        badge = (123, y, 152, y + 30)
        arrow = swap_icon(_crop(p, badge))
        border = _crop(p, (80, y - 7, 515, y)).min(axis=2)
        if (border > 225).sum() > 950:
            selected.append(n)
        for left, right in ((490, 554), (493, 564), (460, 570)):
            word = await reader.text(
                f"friend{n}_{left}", (left, y, right, y + 48), scale=3, invert=True
            )
            if word.strip(";,《》“”") == "好友":
                friends.append(n)
                break
        if arrow and n in friends:
            swaps.append(n)
            _element(result, f"swap_{n}", "好友互换", (53, y + 3, 148, y + 100))
        reader.note(f"swap{n}", method="gold_double_arrow", roi_client=badge, detected=arrow)
    facts.update(friend_visible=bool(friends), friend_rows=friends, swap_rows=swaps)
    if friends:
        n = min(friends)
        y = 195 + (n - 1) * 138
        if y + 101 <= 950:
            # Compare the inside of the same portrait before and after freeing the slot.
            tile = _crop(p, (74, y + 37, 123, y + 84))
            if tile.std() > 18:
                facts["first_friend_portrait"] = sha256(tile.tobytes()).hexdigest()[:16]
                _element(result, f"friend_{n}", "首位好友", (53, y + 3, 148, y + 100))
    if facts["members"][-1] is None and all(facts["members"][:3]):
        # A missing OCR label alone is not evidence of a vacancy.
        plus = _crop(p, (1680, 538, 1732, 590)).min(axis=2) > 145
        if (
            plus[23:29, :].sum() >= 110
            and plus[:, 23:29].sum() >= 110
            and 220 < plus.sum() < 600
            and not facts["support"]
        ):
            facts["empty_slot"] = 4
            if "incomplete_party" in result.issues:
                result.issues.remove("incomplete_party")
    elif all(facts["members"]) and not facts["support"] and friends and not swaps:
        _element(result, "remove_last", "换下末位", (1660, 520, 1750, 610))
    if len(selected) == 1:
        facts["selected_row"] = selected[0]
    if len(selected) > 1:
        result.issues.append("ambiguous_selection")
    message = await reader.text("swap_notice", (745, 257, 1280, 338), scale=3, invert=True)
    if message in ("已替换重复角色", "队伍角色已满"):
        facts["message"] = message
    _element(result, "confirm", "确认", CONFIRM)


async def party_panel(reader, brief):
    result = reader.result
    title = await reader.text("panel_title", (84, 20, 330, 111), scale=3, invert=True)
    team = re.search(r"队伍([0-9]{1,2})$", title)
    if team and await reader.text("start_button", (1529, 957, 1831, 1016)) == "开始挑战":
        result.scene = "TEAM"
        if not brief:
            _element(result, "start", "开始挑战", (1529, 957, 1831, 1016))
            result.facts["team"] = int(team[1])
            await _members(reader, TEAM_NAMES)
            label = await reader.text(
                "support_button", (920, 949, 1144, 1021), scale=3, invert=True
            )
            if label == "支援" and not result.facts["support"]:
                _element(result, "open_support", label, SUPPORT_BUTTON)
            elif label != "解除支援" or not result.facts["support"]:
                result.issues.append("conflicting_support_state")
        return True
    if (
        await reader.text("support_title", (280, 55, 590, 114), scale=3, invert=True) == "支援角色"
        and await reader.text("confirm", CONFIRM) == "确认"
    ):
        result.scene = "SUPPORT"
        if not brief:
            await _support(reader)
        return True
    return False
