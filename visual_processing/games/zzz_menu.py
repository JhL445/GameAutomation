"""ZZZ menu text supplements layout templates. No action or amount from a label alone."""

import re

from .menu_ocr import menu

DAILY = {"DAILY_START", "DAILY_200", "DAILY_300", "DAILY_FULL", "DONE"}
RECEIPTS = {"COFFEE_REWARD", "BOX_REWARD", "DAILY_REWARD", "FUND_PRIZE"}
FUND = {"FUND_TASKS", "FUND_LEVELS_READY", "CITY_FUND_LEVELS"}
FIELDS = dict.fromkeys(
    (
        "login_prompt",
        "monthly_days",
        "reward_prompt",
        "daily_limit",
        "pass_level",
        "pass_xp",
        "pass_week",
        "claim_prompt",
        "dialog",
    ),
    3,
)


def fund(lines):
    """Rank and XP are separate from the neon claim button and paid upgrade."""
    level = lines.line(
        "fund.level", (124, 665, 244, 772), ("light", 202), max_height=80, score=0.94
    )
    xp = lines.line("fund.xp", (85, 583, 303, 643), ("light", 115))
    week = lines.line("fund.week", (82, 832, 289, 874), ("light", 122))
    facts = {}
    if re.fullmatch(r"[1-9]\d?", level):
        facts["pass_level"] = int(level)
    for name, value, limit in (("pass_xp", xp, 1000), ("pass_week", week, 10000)):
        if (
            re.fullmatch(rf"(0|[1-9]\d{{0,4}})/{limit}", value)
            and int(value.split("/")[0]) <= limit
        ):
            facts[name] = value
    right = lines.line("fund.right", (1633, 994, 1820, 1060), ("light", 112), score=0.94)
    left = lines.line("fund.left", (1304, 996, 1454, 1060), ("light", 108), score=0.94)
    if [left, right].count("全部领取") == 1:
        facts["claim_prompt"] = "全部领取"
    return facts


def inspect_panel(reader):
    out = reader.result
    scene = out.scene
    if scene not in DAILY | RECEIPTS | FUND | {
        "ENTRY",
        "READY",
        "MONTHLY",
        "CONFIRM_STORE",
        "OPENED",
        "UNKNOWN",
    }:
        return
    lines = menu(reader)
    if not lines or not lines.model:
        return
    if scene in ("ENTRY", "READY"):
        # Both screens say the same thing. The TV/sidebar anchors select the phase.
        text = lines.line("entry", (860, 860, 1060, 914), ("light", 108))
        if text == "点击进入游戏":
            out.facts["login_prompt"] = text
    elif scene == "MONTHLY":
        notice = lines.line("monthly.arrival", (748, 407, 866, 462), ("light", 175))
        days = lines.line("monthly.days", (725, 580, 946, 639), ("dark", 121))
        match = re.fullmatch(r"月卡剩余([0-9]{1,3})天", days)
        if notice == "今日到账" and match:
            out.facts.update(reward_prompt=notice, monthly_days=int(match[1]))
    elif scene in DAILY:
        tab = lines.line("daily.tab", (939, 149, 1034, 210), ("dark", 75))
        cap = lines.line("daily.limit", (500, 293, 597, 347), ("light", 150))
        if tab == "日常" and cap == "400":
            # Today's maximum is visible at 100 too. Keep actual ticks from Vision.
            out.facts["daily_limit"] = int(cap)
    elif scene in RECEIPTS:
        title = lines.line("reward.title", (901, 389, 1018, 462))
        button = lines.line("reward.confirm", (929, 695, 1043, 764))
        if title == "获得" and button == "确认":
            out.facts["reward_prompt"] = button
    elif scene in FUND:
        out.facts.update(fund(lines))
        if out.facts.get("fund_claimable") and out.facts.get("claim_prompt") != "全部领取":
            out.facts.pop("fund_claimable")
            out.issues.append("fund_claim_unverified")
    elif scene in ("CONFIRM_STORE", "OPENED"):
        title = lines.line("store.message", (780, 492, 1140, 557))
        if scene == "CONFIRM_STORE" and title == "是否准备营业?":
            cancel = lines.line("store.cancel", (715, 577, 895, 646))
            confirm = lines.line("store.confirm", (1021, 597, 1203, 652))
            if (cancel, confirm) == ("取消", "确认"):
                out.facts["dialog"] = title
        elif (
            scene == "OPENED"
            and title == "丁尼广进,生意兴隆!"
            and lines.line("store.ack", (892, 578, 1078, 654)) == "确认"
        ):
            out.facts["dialog"] = title
    else:
        lines.flag_notice(out)
