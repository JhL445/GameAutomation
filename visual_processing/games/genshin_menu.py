"""Chinese handbook, resin and login cues. Never convert progress to a spendable balance."""

import re

from .menu_ocr import menu

FIELDS = dict.fromkeys(
    (
        "login_prompt",
        "monthly_days",
        "claim_prompt",
        "reward_prompt",
        "dialog",
        "commission_counter",
        "resin_counter",
        "bonus_prompt",
        "pass_tab",
        "pass_prompt",
    ),
    3,
)
ENTRY = ("b03", (449, 500, 512, 520), (898, 17, 935, 53), (896, 414, 930, 464))


def login_anchors(image, entry):
    import cv2

    from .field import patch

    (button, glyph), (badge, age) = entry[:2]
    return (
        cv2.matchTemplate(patch(image, button), glyph, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.80
        and cv2.matchTemplate(
            patch(image, badge)[20:70, :60], age[20:70, :60], cv2.TM_CCOEFF_NORMED
        )[0, 0]
        >= 0.92
    )


def login(lines, entry):
    if not entry or not login_anchors(lines.image, entry):
        return None
    if lines.line("entry", (870, 997, 1049, 1040), ("light", 192), score=0.93) == "点击进入":
        return {"text": "点击进入", "box_client": lines.box("entry")}


def blessing(lines):
    action = lines.line("blessing.prompt", (736, 820, 1188, 879), ("light", 155), score=0.92)
    if action != "点击领取今日空月祝福奖励":
        return None
    duration = lines.line("blessing.duration", (873, 880, 1053, 927), ("light", 155), score=0.94)
    if re.fullmatch(r"剩余[0-9]{1,3}天", duration):
        return {
            "text": action,
            "box_client": lines.box("blessing.prompt"),
            "duration": duration,
            "duration_box": lines.box("blessing.duration"),
        }


def reconcile(out, key, value):
    old = out.facts.get(key)
    if old is not None and old != value:
        out.facts.pop(key)
        if key != "resin_balance":
            out.facts.pop("complete", None)
            out.facts.pop("claimable", None)
        out.issues.append("conflicting_anchors")
    else:
        out.facts[key] = value


def welkin_receipt(lines):
    """The free 90-gem receipt is a separate overlay from the claim prompt."""
    if (
        lines.line("welkin.title", (900, 293, 1020, 381), ("light", 175)) != "获得"
        or lines.line("welkin.amount", (916, 518, 1016, 573), ("light", 175)) != "90"
    ):
        return False
    # The segmented footer can lose the final 续 against a bright background.
    # Keep both positive anchors and re-read the unsegmented text before acting.
    footer = lines.line("welkin.continue", (786, 892, 1132, 968), ("light", 125))
    captions = {
        "点击空白区域继续",
        "点击空白处继续",
        "点击继续",
        "点击任意位置继续",
        "点击任意位置关闭",
    }
    if footer in captions:
        return True
    read = getattr(lines, "read", None)
    return bool(read and read("welkin.footer", (850, 911, 1072, 961), min_score=0.94) in captions)


def revive_prompt(image):
    """This modal leaves the active domain timer visible behind it."""
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(image)
    return (
        lines.read("revive.title", (783, 224, 1139, 279)) == "使用道具复苏角色"
        and lines.read("revive.cancel", (679, 779, 805, 833)) == "取消"
    )


def inactive_gifts(image):
    """All four neutral gift glyphs must be present. Blank slots do not count."""
    import numpy as np

    if image.shape[:2] != (1080, 1920):
        return False
    for x in (811, 907, 1003, 1099):
        glyph = image[736:769, x - 16 : x + 16, :3].astype(np.int16)
        grey = np.max(np.abs(glyph - (165, 176, 190)), axis=2) < 20
        if (
            not 410 <= grey.sum() <= 600
            or not 230 <= (glyph.min(axis=2) > 230).sum() <= 440
            or (np.ptp(glyph, axis=2) > 65).sum() > 10
        ):
            return False
    return True


def handbook(lines, out):
    """Titles and fractions belong to one row. Reject 414 even at high confidence."""
    if lines.line("daily.commissions", (418, 345, 593, 382), ("dark", 151)) == "每日委托奖励":
        box = (632, 336, 729, 390)
        ratio = lines.line("daily.done", box, ("dark", 137), pad=2)
        # The zero on the unclaimed 7.3 page can join the slash. Never
        # insert a slash in a digit string or turn a missing glyph into 4/4.
        if not re.fullmatch(r"[0-4]/4", ratio):
            readings = {
                lines.line(f"daily.done.{t}", box, ("dark", t), score=0.92) for t in (151, 173)
            }
            ratio = readings.pop() if len(readings) == 1 else ""
        if re.fullmatch(r"[0-4]/4", ratio):
            out.facts["commission_counter"] = ratio
            reconcile(out, "commission_rewards", int(ratio[0]))
    if lines.line("daily.resin", (431, 397, 592, 441), ("dark", 158)) == "原粹树脂消耗":
        value = lines.line("daily.spent", (637, 401, 728, 437), ("dark", 140), score=0.93)
        if re.fullmatch(r"(0|[1-9]\d?|1[01]\d|120)/120", value):
            out.facts["resin_counter"] = value
            reconcile(out, "resin_progress", int(value.split("/")[0]))
    status = lines.line("daily.bonus", (485, 834, 680, 877), ("dark", 151))
    # On a fresh page the left button is a map pin for the guild. It does
    # not make the four encounter-point gifts on the right claimable.
    if (
        status == "领取奖励"
        and not out.issues
        and out.facts.get("commission_counter") == "0/4"
        and out.facts.get("resin_counter") == "0/120"
        and lines.line("daily.gifts", (748, 639, 970, 686), ("dark", 170), score=0.92)
        == "历练点阶段奖励"
        and inactive_gifts(lines.image)
        and (lines.image[831:869, 446:475, :3].max(axis=2) < 125).sum() >= 250
    ):
        if any(out.facts.get(k) for k in ("bonus_claimed", "claimable", "complete")):
            out.issues.append("conflicting_anchors")
        else:
            out.facts.update(bonus_claimed=False, claimable=False)
    if status == "今日奖励已领取":
        out.facts["bonus_prompt"] = status
        # Corroborate the green tick, never infer all commissions from this phrase.
        tick = lines.image[840:869, 464:492, :3]
        if ((tick[:, :, 1] > 145) & (tick[:, :, 2] < 170) & (tick[:, :, 0] < 120)).sum() > 120:
            reconcile(out, "bonus_claimed", True)
    points = lines.line("daily.points", (909, 811, 1014, 866), ("dark", 200), score=0.94)
    if re.fullmatch(r"×(0|[1-9]\d{0,4})\.\d", points):
        reconcile(out, "long_term_points", float(points[1:]))


def pass_candidate(lines, out):
    """Uncalibrated pass text is evidence for review, never an input target."""
    tabs = set(lines.centered("pass.tab", (538, 12, 1382, 194), ("light", 184)))
    titles = tabs & {"纪行任务", "纪行奖励", "纪行等级"}
    if not titles:
        return
    out.issues.append("unverified_pass_layout")
    if len(titles) != 1:
        return
    out.facts["pass_tab"] = titles.pop()
    actions = [
        text
        for text in lines.candidates("pass.button", (1344, 864, 1920, 1080), ("dark", 120))
        if text in ("一键领取", "领取全部", "全部领取")
    ]
    if len(actions) == 1:
        out.facts["pass_prompt"] = actions[0]


def inspect_panel(reader, model):
    out = reader.result
    if out.issues or out.scene not in ("UNKNOWN", "DAILY", "PASS", "RESIN", "LOOT"):
        return
    lines = menu(reader)
    if not lines or not lines.model:
        return
    if out.scene == "UNKNOWN":
        entry = login(lines, model.templates.get("LOGIN"))
        if entry:
            out.scene = "ENTRY"
            out.facts["login_prompt"] = entry["text"]
            return
        card = blessing(lines)
        if card:
            out.scene = "BLESSING"
            out.facts.update(claim_prompt=card["text"], monthly_days=int(card["duration"][2:-1]))
            return
        lines.flag_notice(out)
        if out.issues:
            return
    if out.scene in ("PASS", "UNKNOWN"):
        pass_candidate(lines, out)
    elif out.scene == "DAILY":
        handbook(lines, out)
    elif out.scene in ("RESIN", "LOOT"):
        if out.scene == "LOOT":
            title = lines.line("reward.title", (880, 326, 1031, 409))
            leave = lines.line("reward.leave", (688, 976, 838, 1025), ("dark", 135))
            again = lines.line("reward.again", (1112, 976, 1248, 1025), ("dark", 135))
            if (title, leave, again) != ("获得", "退出秘境", "继续挑战"):
                return
            out.facts["reward_prompt"] = title
            rect = (1547, 21, 1682, 73)
        else:
            if lines.line("payment.title", (833, 240, 1090, 307), ("dark", 135)) != "石化古树":
                return
            rect = (1389, 25, 1514, 77)
        value = lines.line("resin.balance", rect, ("light", 166), score=0.93)
        if re.fullmatch(r"(0|[1-9]\d{0,2})/200", value) and int(value[:-4]) <= 200:
            reconcile(out, "resin_balance", int(value[:-4]))
