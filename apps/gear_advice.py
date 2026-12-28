"""Data-only screening rules. Offers never grant navigation, input or settlement authority."""

from copy import deepcopy


def discs():
    from apps.zzz.build import CORE, GOOD, KNOWN, MAINS, VARIABLE

    return dict(
        gear="discs",
        sets={"star": "星之碑", "wing": "赤翼夜曲"},
        legal={str(k): sorted(v) for k, v in VARIABLE.items()},
        subs=sorted(KNOWN),
        preset={
            name: dict(
                main={str(k): sorted(mains[k]) for k in VARIABLE},
                core=sorted(CORE[name]),
                good=sorted(GOOD[name]),
                three="discard",
            )
            for name, mains in MAINS.items()
        },
    )


def artifacts(facts):
    from apps.genshin.strategy import LEGAL, SLOTS, SUBS

    stages = {}
    for row in facts.get("artifact", {}).get("sets", []):
        if row.get("stage") and row.get("set"):
            stages.setdefault(row["stage"], []).append(row["set"])
    return dict(
        gear="artifacts",
        stages=stages,
        subs=sorted(SUBS),
        legal={slot: sorted(keys) for slot, keys in zip(SLOTS[2:], LEGAL[2:])},
    )


def instructions(farm):
    if farm["gear"] == "discs":
        return (
            '选择 disc 时须一并附 advice.discs，star 和 wing 逐套回答。每套可填 "preset" 确认展示的标准，'
            "或按 farm.preset 同格式自定，main 的键是字符串 4、5、6。ap 异常精通，pen 穿透值。"
            "素材本不附装备规则。"
        )
    return (
        "同一次为所选组合里的圣遗物候选制定 advice.artifacts。键用 farm.stages 对应的套装全名。"
        "即使优先刷材料也要为备选圣遗物给标准。查证一次即可，能查实伴生套时可加一套，未证实不猜，不为伴生套延迟主套。"
        '每套用 {"main":{"时之沙":[...],"空之杯":[...],"理之冠":[...]},"core":[...],"good":[...],"three":"review"}。'
        "er 充能，em 精通，cr 暴击率，cd 暴伤。"
    )


def criteria():
    return (
        "仅用 farm.legal 和 farm.subs 的代号。core 必含的 1 至 4 种副词条，good 至少 4 种并包含 core。"
        "四条全有效且命中全部核心才锁，主副同名不重复要求。three 仅指初始三条，填 discard 或 review。"
        "可另给 hold_if，副属性包含其中全部 2 至 4 项时非完美也暂留，否则已知不符标弃。"
        '整套无依据填 "review"。'
    )


def _names(value, allowed, minimum=1, maximum=12):
    return (
        isinstance(value, list)
        and minimum <= len(value) <= maximum
        and all(isinstance(x, str) and x in allowed for x in value)
        and len(value) == len(set(value))
    )


def valid_rule(rule, farm):
    if rule == "review":
        return True
    if not isinstance(rule, dict) or rule.keys() - {"hold_if"} != {"main", "core", "good", "three"}:
        return False
    main = rule["main"]
    return (
        rule["three"] in ("review", "discard")
        and isinstance(main, dict)
        and main.keys() == farm["legal"].keys()
        and all(_names(values, farm["legal"][slot]) for slot, values in main.items())
        and _names(rule["good"], farm["subs"], 4)
        and _names(rule["core"], rule["good"], 1, 4)
        and (
            "hold_if" not in rule
            or rule["hold_if"] == []
            or _names(rule["hold_if"], farm["subs"], 2, 4)
        )
    )


def valid_table(farm, table, stage=None):
    from apps.farm_advice import label

    if not isinstance(farm, dict) or not isinstance(table, dict) or not table:
        return False
    if not isinstance(farm.get("legal"), dict) or not isinstance(farm.get("subs"), list):
        return False
    if farm.get("gear") == "discs":
        return table.keys() == farm["sets"].keys() and all(
            v == "preset" or valid_rule(v, farm) for v in table.values()
        )
    if farm.get("gear") != "artifacts" or not isinstance(stage, str):
        return False
    expected = farm.get("stages", {}).get(stage)
    return (
        bool(expected)
        and set(expected) <= table.keys()
        and len(table) <= 2
        and all(label(k) and valid_rule(v, farm) for k, v in table.items())
    )


def freeze_discs(table):
    farm = discs()
    if table is None:
        return dict(source="local_preset", rules=farm["preset"])
    if not valid_table(farm, table):
        raise ValueError("invalid disc criteria")
    return dict(
        source="external",
        confirmed=[k for k, v in table.items() if v == "preset"],
        rules={k: deepcopy(farm["preset"][k] if v == "preset" else v) for k, v in table.items()},
    )


def score(rule, slot, main, stats, *, fixed):
    """Caller verifies item identity, stage, layout, substat count and vocabulary."""
    if not isinstance(rule, dict):
        return "review", "no_criteria"
    correct = fixed or main in rule["main"][slot]
    stats = set(stats)
    if len(stats) == 4 and correct and set(rule["core"]) - {main} <= stats <= set(rule["good"]):
        return "lock", "four_effective"
    if rule.get("hold_if") and set(rule["hold_if"]) <= stats:
        return "review", "policy_hold"
    if len(stats) == 3:
        return rule["three"], "three_initial_lines"
    return "discard", "not_perfect" if correct else "wrong_main"
