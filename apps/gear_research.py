"""One set per data-only research ticket. The original scorer owns all marks."""

from copy import deepcopy
import re
from subprocess import SubprocessError
import time

from apps.farm_advice import MAINS, SUBS, label, public_source, valid_cards
from apps.gear_advice import _names, discs, valid_rule


GEAR = {"starrail": "relics", "zzz": "discs", "nte": "cards"}


def enabled(advisor, game, mode="live"):
    from apps.claude_control import ClaudeControl

    return (
        game in GEAR
        and mode in ("live", "replay")
        and isinstance(advisor, ClaudeControl)
        and advisor.mode == mode
        and advisor.bound_game == advisor.cfg.scope_game == game
        and advisor.cfg.transport == "channels"
        and advisor.cfg.tool_access == "full"
    )


def _offer(game, target, stage, key, name, **fields):
    if not (
        isinstance(target, str)
        and len(target) <= 40
        and label(target.replace("★", "星"))
        and all(map(label, (stage, key, name)))
    ):
        return None
    return dict(
        lookup=True, gear=GEAR[game], target=target, stage=stage, key=key, name=name, **fields
    )


def relic_offer(plan, view):
    from apps.starrail.policy import relic_step, _SUBSTATS, _stat
    from apps.starrail.screening import offer, SLOTS

    why = relic_step(plan, view).get("feedback")
    if (
        why not in ("尚未覆盖该套装或部位", "缺少可靠的优先组合")
        or view.get("origin") != "侵蚀隧洞"
    ):
        return None
    item = view["relic"]
    name, slot = item["set"], item["slot"]
    table = plan.get("relic_rules")
    if (
        slot not in SLOTS
        or not isinstance(table, dict)
        or (plan.get("screening") or {}).get("sets", {}).get(name) == "review"
    ):
        return None
    active = item.get("active_lines")
    stats = item.get("substats")
    if (
        type(active) is not int
        or active not in (3, 4)
        or not isinstance(stats, list)
        or len(stats) not in (active, 4)
        or not _names([_stat(x) for x in stats], _SUBSTATS - {_stat(item["main"])}, active)
    ):
        return None
    fields = offer({"relic_rules": {}})
    fields.pop("relics")
    rule = table.get(name)
    if rule:
        # Preserve every prior main and stat, including explicit negative rows.
        if not isinstance(rule, dict) or set(rule) != SLOTS:
            return None
        gaps = {}
        for part, mains in rule.items():
            if not isinstance(mains, dict):
                return None
            for main, spec in mains.items():
                if isinstance(spec, dict) and "core" not in spec:
                    if main not in fields["main"][part] or not _names(
                        spec.get("effective"), _SUBSTATS - {main}
                    ):
                        return None
                    gaps.setdefault(part, {})[main] = list(spec["effective"])
        if not gaps:
            return None
        fields = dict(effective=gaps)
    return _offer(
        "starrail",
        plan.get("target"),
        plan.get("stage"),
        name,
        name,
        role="目标套" if name in (plan.get("target_sets") or []) else "同本掉落",
        **fields,
    )


def disc_offer(plan, disc, attrs, rules):
    from apps.zzz.build import assess

    if (
        not isinstance(rules, dict)
        or not isinstance(attrs, dict)
        or set(attrs) != {"main", "slot", "subs"}
    ):
        return None
    _, why = assess(plan, disc, rules=rules, **attrs)
    if why not in ("no_criteria", "missing_priority"):
        return None
    data = discs()
    key = disc.series
    fields = dict(legal=data["legal"], subs=data["subs"])
    if key in rules:
        rule = rules[key]
        if (
            why != "missing_priority"
            or "core" in rule
            or not _names(rule.get("good"), data["subs"], 2)
        ):
            return None
        fields = dict(effective=list(rule["good"]))
    return _offer("zzz", plan.target, plan.stage, key, data["sets"][key], **fields)


def card_offer(plan, item, batch):
    from apps.nte.strategy import evaluate

    _, why = evaluate(plan, item, batch)
    if why not in ("该套装缺规则", "缺少最高优先属性，暂留"):
        return None
    key = item["set"]
    rule = (plan.advice or {}).get("cards", {}).get(key)
    if rule and ("review" in rule or "core" in rule):
        return None
    fields = (
        dict(effective=list(rule["subs"])) if rule else dict(main=sorted(MAINS), subs=sorted(SUBS))
    )
    return _offer("nte", plan.target, plan.stage, key, key, **fields)


def instructions(farm):
    if "effective" in farm:
        shape = (
            "与 effective 完全同键的 {部位:{主属性:{core:[...]}}}，每行 core 只从该行已有列表选，必须覆盖所有行"
            if farm["gear"] == "relics"
            else "仅 {core:[...]}，从 effective 已有有效词条中选"
        )
    else:
        shape = {
            "relics": "{部位:{主属性:{good:[...],core:[...]}}}，四部位缺一不可，每部位选 farm.main 内适配主属性，good 不含该主属性",
            "discs": '{main:{"4":[...],"5":[...],"6":[...]},good:[...],core:[...],three:"score"}，'
            "主属性只选 legal 对应列表，用原编码。cr 暴击，cd 暴伤，ap 异常精通，mastery 异常掌控，pen 穿透值",
            "cards": "{main:[...],subs:[...],core:[...]}，main 从 farm.main 选，subs 填有效副属性",
        }[farm["gear"]]
    return (
        "仅补查已核实的新掉落套装 farm.name，不选本不改目标。必须本人本轮实际调用 WebSearch 或 WebFetch 查公开攻略，"
        "不复用旧答案、不委派 Agent、不读文件或操作游戏。双帧已确认掉落，查套装效果与适配角色，"
        "适合目标则按目标配装，伴生套按该套适配角色，允许依据查实的机制推导词条。"
        "scene=null，查实 choice=supplement，reason 用一句话说明适配并在末尾附本轮查询命中的一个完整 https 链接，"
        "不要 Markdown。无法核实 choice=defer 且无 advice。仅补一个键 advice."
        + farm["gear"]
        + '["'
        + farm["key"]
        + '"]，值为'
        + shape
        + "。完整表的 good 或 subs 从 farm.subs 选至少两个，core 是必须同时命中的最高优先组合，选有效副属性子集中的1到3项。"
        "禁止额外字段。最终一次性输出唯一一行合法 JSON 对象，只写收到的真实 ref，严禁占位符、解释、前后缀或第二个对象。"
    )


def valid_patch(game, farm, advice):
    if (
        game not in GEAR
        or not isinstance(farm, dict)
        or farm.get("lookup") is not True
        or not isinstance(advice, dict)
        or set(advice) != {GEAR[game]}
        or GEAR[game] != farm.get("gear")
    ):
        return False
    key = farm.get("key")
    table = advice[GEAR[game]]
    if (
        not label(key)
        or not isinstance(table, dict)
        or table.keys() != {key}
        or not isinstance(table[key], dict)
    ):
        return False
    row = table[key]
    if "effective" in farm:

        def priority(p, allowed):
            return (
                isinstance(p, dict)
                and set(p) == {"core"}
                and isinstance(allowed, list)
                and _names(p["core"], allowed, 1, 3)
            )

        allowed = farm["effective"]
        if game != "starrail":
            return priority(row, allowed)
        return (
            bool(row)
            and isinstance(allowed, dict)
            and row.keys() == allowed.keys()
            and all(
                isinstance(mains, dict)
                and isinstance(allowed[s], dict)
                and mains.keys() == allowed[s].keys()
                and all(priority(p, allowed[s][m]) for m, p in mains.items())
                for s, mains in row.items()
            )
        )
    if game == "starrail":
        from apps.starrail.screening import valid_table

        return valid_table(table, {key: {}})
    if game == "zzz":
        return (
            discs()["sets"].get(key) == farm.get("name")
            and row.get("three") == "score"
            and valid_rule(row, discs())
        )
    return "core" in row and valid_cards(table, [key])


def merge(game, farm, advice, rules):
    """Pure merge of a single validated patch. No replacing an existing priority."""
    if not valid_patch(game, farm, advice):
        raise ValueError("invalid supplement")
    key = farm["key"]
    incoming = deepcopy(advice[GEAR[game]][key])
    prior = deepcopy(rules.get(key))
    if "effective" not in farm:
        if prior is not None and not (game == "starrail" and prior == {}):
            raise ValueError("rule already present")
        if game == "starrail":
            from apps.starrail.screening import freeze

            return freeze({"relic_rules": {key: {}}}, advice)["relic_rules"][key]
        return incoming
    if game == "starrail":
        for slot, mains in incoming.items():
            for main, patch in mains.items():
                entry = prior[slot][main]
                if "core" in entry or entry["effective"] != farm["effective"][slot][main]:
                    raise ValueError("changed priority scope")
                entry.update(patch)
    else:
        if "core" in prior or prior["subs" if game == "nte" else "good"] != farm["effective"]:
            raise ValueError("changed priority scope")
        prior.update(incoming)
    return prior


def evidence(game, mode, ref, session, source, advice):
    """Tie the source to successful tool output for this ticket, not an old conversation."""
    from apps.claude_context import transcript
    from apps.claude_channel import BASE, REF
    from apps.growth import read
    from scripts.claude_channel_usage import measure

    if not REF.fullmatch(ref) or not re.fullmatch("[a-fA-F0-9-]{36}", session):
        raise ValueError("invalid ticket")
    (path,) = BASE.glob(f"*/{ref}.json")
    receipt = read(path)
    response = receipt["response"]
    if (
        response["ref"] != ref
        or response["choice"] != "supplement"
        or response.get("advice") != advice
        or source not in response["reason"]
        or not public_source(source)
    ):
        raise ValueError("unbound citation")
    with transcript(session).open(encoding="utf8") as file:
        stats = measure(file, session, {ref: receipt}, mode=mode, citations={ref: source})[ref]
    if stats["game"] != game or stats["kind"] != "plan" or not stats["source_matched"]:
        raise ValueError("unverified web lookup")
    return stats


def lookup(advisor, game, farm, rules, ledger, save, *, mode="live", current=None):
    """True means a round trip was attempted. Invalidate old frames even on failure."""
    if not farm or not enabled(advisor, game, mode):
        return False
    key = farm["key"]
    scope = "|".join((game, farm["target"], farm["stage"], key))
    if scope in ledger:
        return False
    original = deepcopy(rules)
    record = dict(
        state="requested", name=farm["name"], gap="core" if "effective" in farm else "set"
    )
    ledger[scope] = record
    save()
    start = time.monotonic()
    index = len(advisor.records)
    try:
        answer = advisor.research_gear(game, farm)
        request = advisor.records[index]
        record.update(
            request=request["id"], ref=request.get("channel_ref"), elapsed_ms=request.get("cli_ms")
        )
        if (
            not answer
            or answer.get("choice") != "supplement"
            or answer.get("id") != request["id"]
            or request.get("transport") != "channels"
            or not request.get("session_verified")
        ):
            record.update(
                state="unresolved", error=(answer or {}).get("choice") or request["status"]
            )
            return True
        source = next(
            (s for s in re.findall(r"https://[!-~]+", answer["reason"]) if public_source(s)), None
        )
        if not source:
            raise ValueError("missing source")
        advice = answer["advice"]
        patch = merge(game, farm, advice, original)
        usage = evidence(game, mode, record["ref"], advisor.cfg.resume, source, advice)
        if (
            original != rules
            or (current and not current())
            or (mode == "live" and time.monotonic() - start >= 35)
        ):
            raise ValueError("stale lookup")
        rules[key] = patch
        record.update(
            state="accepted", source=source, research=usage["research_tools"], advice=advice
        )
    except InterruptedError:
        raise
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        RuntimeError,
        SubprocessError,
    ) as exc:
        record.update(state="unresolved", error=type(exc).__name__)
        if index < len(advisor.records):
            detail = advisor.records[index]
            record.update(
                request=detail.get("id"), status=detail.get("status"), failure=detail.get("failure")
            )
    finally:
        record["total_ms"] = round((time.monotonic() - start) * 1000)
        save()
    return True
