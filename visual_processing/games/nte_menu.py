"""NTE daily cards, check-in tiles and modal text on the Chinese reference layout."""

import re

from .menu_ocr import menu

CENTERS = [(x, y) for y in (642, 920) for x in (1149, 1327, 1505)] + [(1736, 905)]

FIELDS = dict.fromkeys(
    (
        "login_prompt",
        "reward_prompt",
        "monthly_days",
        "claim_prompt",
        "dialog",
        "pass_level",
        "pass_xp",
        "pass_max",
        "pass_tab",
        "signin_tiles",
        "signin_ready",
        "daily_task",
        "task_progress",
        "payment_options",
    ),
    3,
)
PASSES = {
    "PASS",
    "TASKS_OPEN",
    "TASKS_READY",
    "TASKS_RETURN",
    "TASKS_FINAL",
    "PASS_DONE",
}
DAILY = {"LOGIN_TASK", "DAILY20", "TASKS_EARNED", "BOXES", "DAILY_DONE"}
RECEIPTS = {"MONTHLY_RECEIPT", "PRIZES", "GIFT_RECEIPT"}


def sign_in(lines):
    """Keep the day index. Receipt of an arbitrary item cannot confirm day N."""
    title = lines.line("event.title", (1557, 157, 1846, 245), ("light", 207), max_height=80)
    caption = lines.line("event.caption", (1622, 305, 1860, 363), ("light", 154))
    if title.replace("贈", "赠") != "环期赠礼" or caption != "签到领取奖励":
        return {}
    tiles = []
    for i, (x, y) in enumerate(CENTERS, 1):
        label = lines.line(
            f"event.day{i}", (x - 58, y - 23, x + 58, y + 23), ("light", 82), score=0.91
        )
        if label not in ("未解锁", "可领取", "已领取"):
            return {}
        tiles.append(label)
    claimed = tiles.count("已领取")
    ready = tiles.count("可领取")
    if ready > 1 or tiles != ["已领取"] * claimed + ["可领取"] * ready + ["未解锁"] * (
        7 - claimed - ready
    ):
        return {"signin_conflict": True}
    facts = {"signin_tiles": tiles}
    if ready:
        x, y = CENTERS[claimed]
        patch = lines.image[y - 10 : y + 10, x - 65 : x + 65, :3]
        yellow = (patch[:, :, 0] <= 155) & (patch[:, :, 1] >= 154) & (patch[:, :, 2] >= 193)
        box = lines.box(f"event.day{claimed + 1}")
        if (
            yellow.sum() > 900
            and abs(box[0] + box[2] - 2 * x) <= 26
            and abs(box[1] + box[3] - 2 * y) <= 24
        ):
            facts["signin_ready"] = claimed + 1
    return facts


def card(lines):
    title = lines.line("monthly.title", (758, 108, 1165, 182), ("light", 162))
    days = lines.line("monthly.days", (831, 174, 1096, 225), ("light", 166))
    cta = lines.line("monthly.prompt", (813, 943, 1118, 1005), ("light", 177))
    m = re.fullmatch(r"剩余天数:(\d{1,3})天", days)
    if title == "异晶开采凭证" and m and cta == "点击领取今日奖励":
        return {"monthly_days": int(m[1]), "claim_prompt": cta}
    return {}


def receipt(lines):
    title = lines.line("reward.title", (884, 437, 1037, 502), ("dark", 101))
    label = lines.line("reward.close", (797, 919, 1123, 989), ("light", 152))
    if title == "获得物品" and label == "点击空白区域关闭":
        return label


def free_prompt(lines, scene):
    """A label is valid only after the caller independently verifies its panel."""
    if scene == "ENTRY":
        text = lines.line("entry", (892, 906, 1031, 956), ("light", 166))
        return text if text == "进入游戏" else None
    if scene == "MONTHLY":
        return card(lines).get("claim_prompt")
    if scene in RECEIPTS:
        return receipt(lines)


def pass_panel(lines):
    rank = lines.line("pass.level", (355, 151, 448, 226), ("light", 177), score=0.93)
    xp = lines.line("pass.xp", (452, 157, 635, 207), ("light", 150), score=0.93)
    if not re.fullmatch(r"[1-9]\d?", rank) or not re.fullmatch(r"(?:\d{1,3}|1000)/1000", xp):
        return {}
    facts = {"pass_level": int(rank), "pass_xp": xp}
    if (
        lines.line("pass.cap", (1617, 151, 1730, 218), ("light", 107)) == "MAX"
        and xp == "1000/1000"
    ):
        facts["pass_max"] = True
    # In NTE, even at MAX there can be free daily tasks left to collect.
    if lines.line("pass.tab", (417, 266, 646, 374), ("light", 144)) == "每日任务":
        facts["pass_tab"] = "每日任务"
        if lines.line("pass.claim", (1588, 865, 1754, 916), ("light", 104)) == "全部领取":
            facts["claim_prompt"] = "全部领取"
    return facts


def daily(lines, out):
    facts = out.facts
    score = lines.line("daily.activity", (379, 199, 483, 274), ("light", 173), score=0.93)
    if re.fullmatch(r"(?:0|[1-9]\d?|100)", score):
        n = int(score)
        if ("activity" in facts and facts["activity"] != n) or (out.scene == "BOXES" and n != 100):
            facts.clear()
            out.issues.append("conflicting_anchors")
            return
        facts["activity"] = n
    if out.scene in ("BOXES", "DAILY_DONE"):
        return
    # The energy task moves to the left when it becomes claimable.
    for i in range(4):
        x = 457 + 311 * i
        name = lines.line(f"task.{i}.title", (x - 147, 622, x + 147, 686), ("light", 165))
        target = {"登录游戏": 1, "累计消耗180点本性像素": 180}.get(name)
        if not target:
            continue
        value = lines.line(
            f"task.{i}.ratio", (x - 86, 706, x + 86, 764), ("light", 165), score=0.93
        )
        match = re.fullmatch(rf"(0|[1-9]\d{{0,2}})/{target}", value)
        if not match or int(match[1]) > target:
            continue
        facts.update(daily_task=name, task_progress=value)
        if (
            int(match[1]) == target
            and lines.line(f"task.{i}.claim", (x - 52, 794, x + 55, 862), ("light", 130)) == "领取"
        ):
            facts["claim_prompt"] = "领取"
        return


def inspect_panel(reader):
    out = reader.result
    scene = out.scene
    if scene not in PASSES | DAILY | RECEIPTS | {
        "ENTRY",
        "MONTHLY",
        "PAY",
        "RECONNECT",
        "FULL",
        "UNKNOWN",
        "GIFTS_DONE",
        "EVENT_UNKNOWN",
    }:
        return
    lines = menu(reader)
    if not lines or not lines.model:
        return
    facts = out.facts
    if scene in ("RECONNECT", "FULL", "UNKNOWN"):
        text = lines.line("dialog.message", (702, 517, 1201, 583), ("light", 150))
        if "网络不稳定" in text and "重新连接中" in text:
            out.scene = "RECONNECT"
            facts["dialog"] = text
        elif "背包" in text and "已满" in text and "清理背包" in text:
            out.scene = "FULL"
            facts["dialog"] = text
        elif scene == "UNKNOWN":
            lines.flag_notice(out)
    elif scene == "ENTRY":
        prompt = free_prompt(lines, scene)
        if prompt:
            facts["login_prompt"] = prompt
    elif scene == "MONTHLY":
        facts.update(card(lines))
    elif scene in RECEIPTS:
        label = receipt(lines)
        if label:
            facts["reward_prompt"] = label
    elif scene in ("GIFTS_DONE", "EVENT_UNKNOWN"):
        gift = sign_in(lines)
        if gift.get("signin_conflict") or (
            scene == "GIFTS_DONE" and gift and gift["signin_tiles"] != ["已领取"] * 7
        ):
            facts.clear()
            out.issues.append("conflicting_anchors")
        else:
            facts.update(gift)
    elif scene in PASSES:
        facts.update(pass_panel(lines))
    elif scene in DAILY:
        daily(lines, out)
    elif scene == "PAY":
        # These two buttons spend energy. Never expose a normal free claim CTA here.
        title = lines.line("payment.title", (859, 319, 1066, 410), ("light", 152))
        single = lines.line("payment.single", (646, 656, 857, 736), ("dark", 126))
        double = lines.line("payment.double", (1092, 656, 1365, 736), ("dark", 126))
        if (title, single, double) == ("领取奖励", "领取", "双倍领取"):
            facts["payment_options"] = [single, double]
