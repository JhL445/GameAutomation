"""One decision per verified observation. No timers, screenshots or GUI actions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

CN = timezone(timedelta(hours=8))
ECHO = "历战余响"
WEEKLY_LIMIT = 3
ECHO_COST = 30
FUEL_POWER = 60


def _count(value):
    return type(value) is int and value >= 0


def _name(value):
    return (
        isinstance(value, str)
        and value.strip() == value
        and value not in ("", "未知", "UNKNOWN", "?")
    )


def _review(reason, *, keep=False):
    return dict(decision="KEEP" if keep else "REVIEW", feedback=reason)


def power_step(cost, power, payment=None):
    """Match the complete cost breakdown before approving any expenditure."""
    if not isinstance(power, dict) or not _count(cost) or not 0 < cost <= 300:
        return _review("开拓力消耗或余额不明")
    current = power.get("current")
    if not _count(current):
        return _review("当前开拓力不明")
    expected = {}
    if current:
        expected["开拓力"] = min(cost, current)
    gap = max(cost - current, 0)
    if gap:
        reserve = power.get("reserve")
        if not _count(reserve):
            return _review("后备开拓力数量不明")
        if reserve:
            expected["后备开拓力"] = min(gap, reserve)
            gap -= expected["后备开拓力"]
    if gap:
        fuel = power.get("fuel")
        if not _count(fuel):
            return _review("背包燃料数量不明")
        needed = (gap + FUEL_POWER - 1) // FUEL_POWER
        if fuel < needed:
            return dict(decision="INSUFFICIENT_POWER")
        expected["燃料"] = needed
    if payment is None:
        return dict(decision="CHECK_PAYMENT", expected=expected)
    # Exact allowlist also rejects mixed payments, unknown sources and booleans.
    if (
        not isinstance(payment, dict)
        or payment != expected
        or not all(_count(value) for value in payment.values())
    ):
        return _review("补充来源或数量不符，禁止使用星琼")
    return dict(decision="PAYMENT_VERIFIED", payment=expected)


def game_day(now: datetime):
    if now.utcoffset() is None:
        raise ValueError("需要带时区的时间。")
    return (now.astimezone(CN) - timedelta(hours=4)).date()


def weekly_step(strategy, view, now: datetime):
    """Use the account-wide remaining reward count, including manual clears."""
    day = game_day(now)
    if day.weekday() != 0:
        return dict(decision="SKIP_ECHO")
    if not view:
        return dict(decision="READ_ECHO", game_day=day.isoformat())
    if view.get("game_day") != day.isoformat() or view.get("origin") != ECHO:
        return _review("请重读本游戏日的历战余响页面")
    left = view.get("remaining")
    if not _count(left) or left > WEEKLY_LIMIT:
        return _review("共享剩余领奖次数不明")
    if "before_battle" in view:
        before = view["before_battle"]
        if not _count(before) or before > WEEKLY_LIMIT or before != left + 1:
            return _review("结算后未确认领奖次数减少一次，停止重试")
    if not left:
        return dict(decision="ECHO_COMPLETE", remaining=0)
    if not _name(strategy.get("target")) or strategy["target"] != view.get("target"):
        return _review("需要当前培养目标的策略")
    need = strategy.get("needs_echo")
    if need is True:
        stage = strategy.get("echo_stage")
        if not _name(stage):
            return _review("需要培养材料对应的历战余响名称")
        reason = "target_material"
    elif need is False:
        if view.get("at_top") is not True:
            return dict(decision="READ_FIRST_ROW")
        stage = view.get("first_row")
        if not _name(stage):
            return _review("未确认周本第一行")
        reason = "first_row"
    else:
        return _review("未确认培养目标是否仍需周本材料")
    selected = view.get("stage")
    if selected != stage:
        available = view.get("available")
        if view.get("list_complete") is True and (
            not isinstance(available, list) or stage not in available
        ):
            return _review("指定周本不可用，保留原选择")
        return dict(decision="SELECT_ECHO", stage=stage, reason=reason)
    if view.get("available_now") is not True or view.get("cost") != ECHO_COST:
        return _review("请确认周本可挑战且单次消耗为 30")
    check = power_step(ECHO_COST, view.get("power"), view.get("payment"))
    if check["decision"] != "PAYMENT_VERIFIED":
        return check
    return dict(
        decision="RUN_ECHO_ONCE",
        stage=stage,
        reason=reason,
        payment=check["payment"],
        remaining=left,
        expect_remaining=left - 1,
        game_day=day.isoformat(),
    )


_STAT = re.compile(
    r"(攻击力|生命值|防御力|速度|暴击率|暴击伤害|治疗量加成|效果命中|效果抵抗|击破特攻|能量恢复效率|"
    r"(?:物理|火|冰|雷|风|量子|虚数)属性伤害提高)([0-9]+(?:\.[0-9]+)?)(%?)"
)
_SUBSTATS = {
    "生命值",
    "攻击力",
    "防御力",
    "生命值百分比",
    "攻击力百分比",
    "防御力百分比",
    "暴击率",
    "暴击伤害",
    "速度",
    "效果命中",
    "效果抵抗",
    "击破特攻",
}
_PERCENT = {"攻击力百分比", "生命值百分比", "防御力百分比"}
_KNOWN_MAINS = {
    "头部": {"生命值"},
    "手部": {"攻击力"},
    "躯干": _PERCENT | {"暴击率", "暴击伤害", "治疗量加成", "效果命中"},
    "脚部": _PERCENT | {"速度"},
    "位面球": _PERCENT
    | {k + "属性伤害提高" for k in ("物理", "火", "冰", "雷", "风", "量子", "虚数")},
    "连结绳": _PERCENT | {"击破特攻", "能量恢复效率"},
}


def _stat(value):
    """Keep flat ATK/HP/DEF distinct from the corresponding percentage."""
    match = _STAT.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    name, _, pct = match.groups()
    if name in ("攻击力", "生命值", "防御力"):
        return name + ("百分比" if pct else "")
    if bool(pct) != (name != "速度"):
        return None
    return name


def relic_step(strategy, view):
    """Classify only new items. A weekly off-target set is an explicit policy."""

    def unknown(why):
        return _review(why, keep=True)

    relic = view.get("relic")
    if not isinstance(relic, dict):
        return unknown("缺少遗器信息")
    if relic.get("mark") in ("lock", "locked", "discard") or view.get("new_drop") is False:
        return dict(decision="KEEP", reason="existing")
    if (
        view.get("new_drop") is not True
        or relic.get("mark") != "none"
        or type(relic.get("level")) is not int
        or relic["level"] != 0
        or relic.get("stars") != 5
    ):
        return unknown("未确认是本轮未标记的五星 +0 掉落")
    if not _name(strategy.get("target")) or strategy["target"] != view.get("target"):
        return unknown("培养目标缺失或已变化")
    origin, name = view.get("origin"), relic.get("set")
    if (
        origin not in (ECHO, "侵蚀隧洞", "饰品提取")
        or not _name(name)
        or view.get("set_verified") is not True
    ):
        return unknown("掉落来源或套装未确认")
    if origin == ECHO:
        targets = strategy.get("target_sets")
        if (
            strategy.get("target_sets_complete") is not True
            or not isinstance(targets, list)
            or not targets
            or not all(_name(entry) for entry in targets)
        ):
            return unknown("需要完整的培养目标套装清单")
        if name not in targets:
            return dict(decision="MARK_DISCARD", reason="weekly_outside_target")

    # A recognized main can miss the positive rules. A new type cannot.
    main = _stat(relic.get("main"))
    slot = relic.get("slot")
    if not _name(slot) or main not in _KNOWN_MAINS.get(slot, set()):
        return unknown("新部位、主词条未知或两者冲突")
    rules = strategy.get("relic_rules")
    for key in (name, slot):
        if not _name(key) or not isinstance(rules, dict) or key not in rules:
            return unknown("尚未覆盖该套装或部位")
        rules = rules[key]
    if not isinstance(rules, dict) or not rules or not rules.keys() <= _KNOWN_MAINS[slot]:
        return unknown("部位筛选规则无效")
    # An off-main is evaluated against each accepted build for this slot.
    matched = isinstance(rules.get(main), dict)
    options = [rules[main]] if matched else [v for v in rules.values() if isinstance(v, dict)]
    if not options:
        return unknown("该部位缺少可核对的副属性标准")
    stats, active = relic.get("substats"), relic.get("active_lines")
    if (
        not isinstance(stats, list)
        or type(active) is not int
        or active not in (3, 4)
        or len(stats) not in (active, 4)
    ):
        return unknown("请复核副词条和预告")
    names = [_stat(stat) for stat in stats]
    if not set(names) <= _SUBSTATS or len(set(names)) != len(names) or main in names:
        return unknown("副词条不明或冲突")
    from apps.gear_advice import screen_initial, _names

    candidates = []
    for spec in options:
        effective, priority = spec.get("effective"), spec.get("core")
        if (
            not _names(effective, _SUBSTATS)
            or type(spec.get("include_preview")) is not bool
            or set(spec) - {"keep_min", "core"} != {"effective", "lock_min", "include_preview"}
            or not _count(spec.get("lock_min"))
            or not 1 <= spec["lock_min"] <= min(4, len(effective))
            or ("core" in spec and not _names(priority, effective, 1, 3))
        ):
            return unknown("有效词条或优先级不明")
        hits = len(set(names[:active]).intersection(effective))
        choice, why = screen_initial(
            main,
            names[:active],
            matched=matched,
            good=effective,
            core=priority,
            fixed=slot in ("头部", "手部"),
        )
        if choice == "review" and why not in ("off_main_keep", "variable_main_keep"):
            return unknown("缺少可靠的优先组合")
        candidates.append((choice, why, hits))
    choice, why, hits = max(candidates, key=lambda r: (r[0] != "discard", r[2]))
    return dict(
        decision={"lock": "MARK_LOCK", "review": "KEEP", "discard": "MARK_DISCARD"}[choice],
        reason=why,
        hits=hits,
    )
