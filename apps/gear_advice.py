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
                three="score",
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
            "没有资料的套填 lookup，在实际掉落时补查。明确要求暂留填 review。素材本不附装备规则。"
        )
    if farm.get("lookup"):
        task = (
            "本次只补缺套规则，目标和秘境不变。仅本人直接用 WebSearch 或 WebFetch 查公开套装效果、适配与配装，"
            "不委派 Agent，不读文件，不操作游戏。若 facts.verified_drop 存在，LA 已核实关卡与双帧掉落，"
            "关卡名可能与秘境入口名不同，不要求攻略复述关卡名。否则先核实掉落来源。"
            "主套按目标，伴生套按自身适配角色。可据查实的效果和角色机制自行推导词条优先级，不必找逐条现成答案。"
            "只为这个套装填 advice.artifacts，套装全名不改。reason 简述推导，附一个主要来源页 https 链接，尽量不超过 200 字。"
            "缺来源、仅有猜测、冲突或依据不足填 review 或 defer。"
        )
    else:
        task = (
            "同一次为所选组合里的圣遗物候选制定 advice.artifacts。键用 farm.stages 对应的套装全名。"
            "即使优先刷材料也给备选圣遗物标准。能联网时用 WebSearch 或 WebFetch 查证主套与伴生套、"
            "适配角色及词条，补齐两套全名和独立标准，理由注明来源域名。未证实填 review，不猜。"
        )
    return (
        task + "原神仅锁定，不弃置。"
        '每套用 {"main":{"时之沙":[...],"空之杯":[...],"理之冠":[...]},"core":[...],"good":[...],"three":"score"}。'
        "er 充能，em 精通，cr 暴击率，cd 暴伤。"
    )


def criteria():
    return (
        "按本次目标逐套给最高优先组合 core（1至3项）和有效集合 good（至少2项，包含core）。"
        "仅用 farm.legal 和 farm.subs。three 填 score。初始三条须三有效，四条至少两有效且覆盖全部core，"
        "与主属性同名的core免重复，不计预告。主副均达标锁，副达标主不符保留。非固定主属性匹配且至少两有效时，未达锁定线也保留。"
        '无主属性限制的部位列出全部合法值。hold_if 可额外保护2至4项组合。缺依据整套填 "review"。'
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
        rule["three"] in ("score", "review", "discard")
        and isinstance(main, dict)
        and main.keys() == farm["legal"].keys()
        and all(_names(values, farm["legal"][slot]) for slot, values in main.items())
        and _names(rule["good"], farm["subs"], 2)
        and _names(rule["core"], rule["good"], 1, 3)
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
            v in ("preset", "lookup") or valid_rule(v, farm) for v in table.values()
        )
    if farm.get("gear") != "artifacts" or not isinstance(stage, str):
        return False
    stages = farm.get("stages")
    expected = stages.get(stage) if isinstance(stages, dict) else None
    return (
        isinstance(expected, list)
        and bool(expected)
        and all(map(label, expected))
        and set(expected) <= table.keys()
        and len(table) <= 2
        and (not farm.get("lookup") or set(expected) == table.keys())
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
        rules={
            k: deepcopy(farm["preset"][k] if v == "preset" else v)
            for k, v in table.items()
            if v != "lookup"
        },
    )


def screen_initial(main, stats, *, matched, good, core, hold=(), distinct_main=True, fixed=True):
    """Only active initial rolls count. Missing priorities must not invent a preference."""
    if (
        not isinstance(stats, (list, tuple, set, frozenset))
        or len(stats) not in (3, 4)
        or not all(isinstance(x, str) and x for x in stats)
        or len(set(stats)) != len(stats)
        or not main
        or not good
        or (distinct_main and main in stats)
    ):
        return "review", "unverified_stats"
    rolls = set(stats)
    hits = len(rolls.intersection(good))
    if len(rolls) == 3:
        qualified = hits == 3
    elif not core:
        # A legacy unordered list cannot supply a priority tier.
        return "review", "missing_priority"
    elif not set(core) <= set(good):
        return "review", "invalid_priority"
    else:
        required = set(core) - ({main} if distinct_main else set())
        qualified = hits >= 2 and required <= rolls
    if qualified:
        if not matched:
            return "review", "off_main_keep"
        return "lock", "three_effective" if len(rolls) == 3 else "priority_covered"
    # A variable main is valuable in its own right. This is a retention
    # floor only, evaluated after the normal lock criteria.
    if not fixed and matched and hits >= 2:
        return "review", "variable_main_keep"
    if hold and set(hold) <= rolls:
        return "review", "policy_hold"
    return "discard", "insufficient_effective" if hits < (
        3 if len(rolls) == 3 else 2
    ) else "priority_missing"


def score(rule, slot, main, stats, *, fixed):
    """The caller verifies identity and legal stat names before applying the frozen plan."""
    if not isinstance(rule, dict):
        return "review", "no_criteria"
    if not isinstance(rule.get("main"), dict) or not (fixed or rule["main"].get(slot)):
        return "review", "no_main_criteria"
    # Ignore stale unconditional three-line directives in saved plans.
    # A whole-set "review" above remains a veto for unresearched sets.
    return screen_initial(
        main,
        stats,
        matched=fixed or main in rule["main"][slot],
        core=rule.get("core"),
        good=rule.get("good"),
        hold=rule.get("hold_if"),
        fixed=fixed,
    )
