"""CN menu text. Keep receipt, progress, buttons and earned tiers independent."""

import re

from .menu_ocr import exception_hint, menu


def active_health(image):
    """L3 on a validated 1080p world/combat HUD. A zero numerator is meaningful."""
    from .menu_ocr import for_image

    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    text = for_image(image).read("party.hp", (876, 1026, 1024, 1047), pad=3, min_score=0.95)
    match = re.fullmatch(r"(0|[1-9][0-9]{0,5})/([1-9][0-9]{3,5})", text or "")
    if match:
        hp, maximum = map(int, match.groups())
        if hp <= maximum:
            return hp, maximum
    return None


def combat_health(image):
    """Estimate only the unoccluded part of the active bar. No OCR in the hot loop.

    The number in the middle hides the fill boundary between about 30 and
    70 percent. Abstain there. Recovery still needs the original numeric proof.
    """
    import numpy as np

    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    pixels = image[1033:1039, 805:1097, :3]
    bright = (pixels.min(2) >= 200).sum(0) >= 4
    if not bright[:12].all():
        return None

    def filled(part):
        stop = np.flatnonzero(~part)
        n = int(stop[0]) if stop.size else len(part)
        return n if part[n:].sum() <= 2 else None

    left, right = filled(bright[:88]), filled(bright[207:])
    if left is None or right is None:
        return None
    if left == 88 and right >= 5:
        return round(100 * (207 + right) / len(bright))
    if left < 84 and not right:
        return round(100 * left / len(bright))


def zero_health(image):
    """Do not put OCR on the normal combat path. A dark bar alone proves nothing."""
    if (
        getattr(image, "shape", ())[:2] == (1080, 1920)
        and image[1033:1040, 817:828, :3].mean() < 150
    ):
        hp = active_health(image)
        if hp and hp[0] == 0:
            return hp
    return None


def material_count(image, counter):
    """Called only after target, material family and price anchors have matched."""
    from .menu_ocr import for_image

    lines = for_image(image)
    if lines.model:
        text = lines.line("target.gold", (1440, 300, 1520, 339), ("light", 155), score=0.94)
        if re.fullmatch(r"(0|[1-9][0-9]{0,2})/46", text):
            return int(text[:-3])
        if "/" in text and not text.endswith("/46"):
            return None
    return counter.read(image, (728, 152, 758, 169), r"([0-9]{1,3})/46")


WAVE = "累计消耗180点结晶波片"


def progress(value):
    match = re.fullmatch(r"(0|[1-9]\d{0,3})/([1-9]\d{0,3})", value)
    if match and int(match[1]) <= int(match[2]):
        return int(match[1]), int(match[2])


def daily_rows(lines):
    """Locate the waveplate objective by title, never by its position yesterday."""
    rows = []
    for i in range(5):
        dy = i * 140
        title = lines.line(f"daily.{i}.title", (439, 222 + dy, 935, 267 + dy), ("dark", 125))
        if i and title != WAVE:
            continue
        ratio = lines.line(
            f"daily.{i}.ratio",
            (439, 271 + dy, 567, 308 + dy),
            ("dark", 151),
            score=0.94,
        )
        if title == WAVE and not progress(ratio) and hasattr(lines, "read"):
            ratio = lines.read(f"daily.{i}.wide", (439, 264 + dy, 605, 310 + dy))
        box = (1636, 239 + dy, 1736, 293 + dy)
        light_button = lines.image[253 + dy : 280 + dy, 1600:1630, 1].mean() > 180
        ink = ("dark", 94) if light_button else ("light", 154)
        label = lines.line(f"daily.{i}.button", box, ink, score=0.94)
        rows.append({"row": i, "title": title, "ratio": ratio, "button": label})
        if title == WAVE:
            break
    return rows


def wave_remaining(rows):
    for row in rows:
        amount = progress(row["ratio"])
        if row["title"] == WAVE and amount and amount[1] == 180:
            return 180 - amount[0]


def radio(lines):
    title = lines.line("radio.tab", (101, 44, 230, 100))
    if title not in ("先约电台", "电台任务"):
        return None
    value = lines.line("radio.xp", (436, 180, 628, 232), ("light", 79), score=0.94)
    cap = lines.line("radio.cap", (1610, 181, 1805, 251), ("light", 125), score=0.94)
    level = lines.line("radio.level", (259, 200, 347, 265), score=0.94)
    if not progress(value) or not re.fullmatch(r"[1-9]\d{0,2}", level):
        return None
    facts = {"pass_tab": title, "pass_level": int(level), "pass_xp": value}
    if cap == "已满级" and value == "1000/1000":
        facts["pass_max"] = True
        toast = lines.line("radio.toast", (640, 184, 1305, 229), ("light", 163))
        if toast.startswith("先约电台已达满级") and "无法继续获得" in toast:
            facts["dialog"] = toast
    return facts


def receipt(lines):
    if lines.line("reward.title", (871, 230, 1050, 317)) == "获得":
        hint = lines.line("reward.hint", (842, 926, 1077, 981), ("light", 163))
        if hint == "点击空白处继续":
            return hint


def revival(lines):
    """A consumable picker interrupts a fight. Its confirmation is never a retry."""
    return (
        lines.line("revive.title", (300, 173, 650, 256), ("dark", 120), score=0.94)
        == "选择复苏物品"
        and lines.line("revive.use", (1250, 749, 1408, 818), ("light", 184), score=0.94) == "确认"
    )


def revive_prompt(image):
    from .menu_ocr import for_image

    return image.shape[:2] == (1080, 1920) and revival(for_image(image))


def defeat(lines):
    """Require three independently located labels before offering the retry proof."""
    proof = []
    for key, box, ink, expected in (
        ("failure.title", (806, 265, 1110, 350), ("red", 197), "挑战失败"),
        ("failure.leave", (615, 894, 800, 955), ("dark", 100), "退出副本"),
        ("failure.retry", (1110, 895, 1290, 954), ("dark", 100), "重新挑战"),
    ):
        if lines.line(key, box, ink, score=0.94) != expected:
            return None
        proof.append({"text": expected, "box": lines.box(key)})
    return proof


def inspect_panel(reader):
    """Read-only refinement. A generic receipt does not certify any daily reward."""
    out = reader.result
    lines = menu(reader)
    if not lines or not lines.model:
        return
    if out.scene in ("UNKNOWN", "PASS", "MENU"):
        facts = radio(lines)
        if facts:
            out.scene = "PASS"
            if facts.get("pass_max"):
                # Old page templates describe optional buttons even at the cap.
                out.facts.pop("battle_pass", None)
                out.facts.pop("pass_rewards", None)
            out.facts.update(facts)
            return
    if out.scene in ("UNKNOWN", "MENU"):
        if revival(lines):
            out.scene = "REVIVE_PROMPT"
            out.facts["dialog"] = "选择复苏物品"
            return
        hint = receipt(lines)
        if hint:
            out.scene = "REWARDS"
            out.facts["reward_prompt"] = hint
            return
        if defeat(lines):
            out.scene = "CHALLENGE_FAILED"
            out.facts["dialog"] = "挑战失败"
            return
        if out.scene == "UNKNOWN":
            notice = exception_hint(lines)
            if notice:
                out.facts["dialog"] = notice
                out.issues.append("unverified_modal")
