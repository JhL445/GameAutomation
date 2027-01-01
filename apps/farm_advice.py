"""Constrained supplements to a game-bound plan. No prices, commands or network I/O."""

import re
from urllib.parse import urlsplit


# Canonical VP stat names. Only the advisor chooses which ones matter to a build.
SUBS = frozenset(
    (
        "暴击率",
        "暴击伤害",
        "攻击力%",
        "伤害增加",
        "攻击力",
        "生命值",
        "生命值%",
        "防御力",
        "防御力%",
        "环合强度",
        "倾陷强度",
    )
)
MAINS = SUBS | set("光暗灵咒魂相") | {"治疗加成", "心灵伤害增强"}


def label(value):
    return isinstance(value, str) and bool(
        re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9·：:（）()「」\-]{1,40}", value)
    )


def valid_route(game, row):
    """A public source is provenance only. Never fetch model-supplied URLs here."""
    if (
        game not in ("wuthering", "nte")
        or not isinstance(row, dict)
        or set(row) != {"stage", "set", "source"}
        or not label(row["stage"])
        or not label(row["set"])
        or (game == "wuthering" and "无音区" not in row["stage"])
    ):
        return False
    return public_source(row["source"])


def public_source(url):
    """Check source format only. Never dereference a proposal here."""
    if not isinstance(url, str) or not re.fullmatch(r"https://[!-~]{4,384}", url):
        return False
    try:
        host = urlsplit(url).netloc
    except ValueError:
        return False
    return bool(re.fullmatch(r"(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,24}", host))


def _stats(names, vocabulary, minimum):
    return (
        isinstance(names, list)
        and minimum <= len(names) <= len(vocabulary)
        and all(isinstance(n, str) and n in vocabulary for n in names)
        and len(set(names)) == len(names)
    )


def valid_cards(cards, allowed):
    """Archive readers also accept pre-priority tables. Missing priority never authorizes guessing."""
    return (
        isinstance(cards, dict)
        and 0 < len(cards) <= 2
        and set(cards) <= set(allowed)
        and all(
            isinstance(rule, dict)
            and (
                (
                    set(rule) == {"review"}
                    and isinstance(rule["review"], str)
                    and 1 <= len(rule["review"].strip()) <= 80
                )
                or (
                    set(rule) - {"core", "hold_if"} == {"main", "subs"}
                    and _stats(rule["main"], MAINS, 1)
                    and _stats(rule["subs"], SUBS, 2)
                    and (
                        "core" not in rule
                        or (_stats(rule["core"], rule["subs"], 1) and len(rule["core"]) <= 3)
                    )
                    and (
                        "hold_if" not in rule
                        or rule["hold_if"] == []
                        or (_stats(rule["hold_if"], SUBS, 2) and len(rule["hold_if"]) <= 4)
                    )
                )
            )
            for rule in cards.values()
        )
    )


def valid_advice(req, choice, advice):
    farm = req.get("farm")
    if isinstance(farm, dict) and farm.get("lookup") is True and req.get("kind") == "plan":
        from apps.gear_research import valid_patch

        return choice == "supplement" and valid_patch(req.get("game"), farm, advice)
    if req.get("game") in ("zzz", "genshin"):
        from apps.gear_advice import valid_table

        if not isinstance(farm, dict) or not isinstance(advice, dict):
            return False
        if req["game"] == "zzz":
            return (
                req.get("kind") == "plan"
                and choice == "disc"
                and farm.get("gear") == "discs"
                and set(advice) == {"discs"}
                and valid_table(farm, advice["discs"])
            )
        options = req.get("choices", {})
        return (
            req.get("kind") == "training"
            and isinstance(choice, str)
            and choice in options
            and farm.get("gear") == "artifacts"
            and set(advice) == {"artifacts"}
            and valid_table(farm, advice["artifacts"], options[choice].get("artifact"))
        )
    if req.get("game") == "starrail":
        from apps.starrail.screening import valid_table

        return (
            req.get("kind") == "plan"
            and choice in ("adopt", "weekly_then_cavern")
            and isinstance(farm, dict)
            and isinstance(advice, dict)
            and set(advice) == {"relics"}
            and valid_table(advice["relics"], farm.get("relics"))
        )
    if (
        req.get("kind") != "plan"
        or req.get("game") not in ("wuthering", "nte")
        or not isinstance(farm, dict)
        or not isinstance(advice, dict)
        or not advice
        or set(advice) - {"route", "cards"}
        or choice == "stop"
    ):
        return False
    if "route" in advice and not valid_route(req["game"], advice["route"]):
        return False
    if "cards" in advice:
        return (
            req["game"] == "nte"
            and choice in ("clock", "gallery")
            and valid_cards(advice["cards"], farm.get("sets", {}).get(choice, ()))
            and all("review" in rule or "core" in rule for rule in advice["cards"].values())
        )
    return True


def proposals(game, farm, advice):
    """Merge new evidence into the shortlist without mutating executor capabilities."""
    rows = [dict(row) for row in farm["routes"]]
    extra = (advice or {}).get("route")
    if extra and valid_route(game, extra):
        for row in rows:
            if row["stage"] == extra["stage"] and row.get("set") == extra["set"]:
                row["source"] = extra["source"]
                break
        else:
            index = 1 if rows and rows[0].get("executable") and rows[0].get("set") else 0
            rows.insert(index, dict(extra, executable=False, status="verify_in_game"))
    return rows


def instructions(farm):
    if farm.get("gear") in ("discs", "artifacts"):
        from apps.gear_advice import instructions as gear, criteria

        return (
            gear(farm)
            + criteria()
            + (
                "缺套装策略时，有联网权限就查公开攻略逐套补齐，说明来源。"
                if farm["gear"] == "discs"
                else ""
            )
        )
    if farm.get("relics"):
        return (
            "同一次制定遗器筛选。advice.relics 必须含 farm.relics 的全部套装名。"
            '每套值可为 "preset" 确认该套展示的标准，或按同格式给完整四部位替换表，'
            '部位→允许的主词条→{"core":[最高优先组合1至3项],"good":[有效副属性含core]}。'
            "三条须三有效，四条至少两有效且覆盖core，+3预告不算。主副均符合锁，副达标主不符暂留。非固定主属性匹配且两有效至少保留。"
            "无主属性限制列出全部合法值。只用 farm.main/subs 规范名，主副不重复。"
            '主套按培养目标，伴生套按自身适配角色考虑完美胚。缺策略时有联网权限就查公开攻略补齐并说明来源。需要看到实物后再查填 "lookup"，明确暂留填 "review"。'
        )
    text = (
        "当 farm.needs_research 为真且有联网权限时，查公开资料补充对应套装和副本。可在回复中额外附 advice，"
        '例如 {"route":{"stage":"副本名","set":"套装名","source":"https://来源页"}}。'
        "只填写查实的公开链接，查不到留空缺，不得虚构。choice 仍选本轮可执行项，外部推荐由 LA 另核。"
    )
    if farm.get("sets"):
        text += (
            "选卡带本时同一次制定 advice.cards，必须逐一覆盖 farm.sets[choice]。"
            "主套按培养目标，伴生套按自身适配的通用完美胚，不能因非目标套而省略或全弃。缺策略时有联网权限就查公开攻略补齐并说明来源。"
            '每套给 {"main":[可用主属性],"subs":[至少两种有效副属性],"core":[其中最高优先组合1至3项]}。'
            "无主属性要求时列全 farm.main。仅用 farm.main 和 farm.subs。三条须三有效，四条至少两有效且覆盖core。"
            "主副均符合才锁，副达标主不符保留。主属性匹配且两有效至少保留。可给 hold_if 额外保护2至4项组合。"
            '尚未定标的套可省略，掉落实物后再补查。明确暂留用 {"review":"缺口原因"}。'
        )
    return text
