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


def handbook(lines, out):
    """Titles and fractions belong to one row. Reject 414 even at high confidence."""
    if lines.line("daily.commissions", (418, 345, 593, 382), ("dark", 151)) == "每日委托奖励":
        ratio = lines.line("daily.done", (632, 336, 729, 390), ("dark", 137), pad=2)
        if re.fullmatch(r"[0-4]/4", ratio):
            out.facts["commission_counter"] = ratio
            reconcile(out, "commission_rewards", int(ratio[0]))
    if lines.line("daily.resin", (431, 397, 592, 441), ("dark", 158)) == "原粹树脂消耗":
        value = lines.line("daily.spent", (637, 401, 728, 437), ("dark", 140), score=0.93)
        if re.fullmatch(r"(0|[1-9]\d?|1[01]\d|120)/120", value):
            out.facts["resin_counter"] = value
            reconcile(out, "resin_progress", int(value.split("/")[0]))
    status = lines.line("daily.bonus", (485, 834, 680, 877), ("dark", 151))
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
