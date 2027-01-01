"""Read-only game-specific rule summaries. Count marks from receipts, never intentions."""

from collections import Counter


def action_rows(run):
    plan = run.get("screening") or {}
    if not plan:
        return []
    names = {"star": "星之碑", "wing": "赤翼夜曲"}
    rows = [
        (
            "标准来源",
            {
                "external": "Ext Agent",
                "Claude": "Ext Agent",
                "history": "历史",
                "local_preset": "本地预设",
            }.get(plan.get("source"), "未取得外部标准"),
        )
    ]
    for name, rule in plan.get("rules", {}).items():
        if not isinstance(rule, dict):
            rows.append((names.get(name, name), "本套暂留"))
            continue
        main = "  ".join(f"{k} {'/'.join(v)}" for k, v in rule["main"].items())
        text = f"{main} · 核心 {'/'.join(rule['core'])} · 有效 {'/'.join(rule['good'])}"
        text += " · 三条全有效 / 四条至少两有效且含核心 · 可变主属性匹配且两有效至少保留"
        if rule.get("hold_if"):
            text += " · 保护 " + "/".join(rule["hold_if"])
        rows.append((names.get(name, name), text))
    for name, lookup in plan.get("lookups", {}).items():
        rows.append((f"{name} 补查", lookup.get("source") or "未核实，保留"))
    recycle = run.get("disc_recycle")
    if recycle:
        text = (
            f"已核实拆解 {recycle['count']} 张已弃置盘"
            if recycle.get("state") == "verified"
            else "拆解未核实，禁止重发"
        )
        rows.append(("巡防满仓", text))
    items = list(run.get("disc_audit", []))
    for batch in run.get("artifact_audit", {}).values():
        items.extend(batch)
    counts = Counter()
    for item in items:
        confirmed = item.get("mark_after")
        if item.get("reason") == "leave_unlocked":
            counts["不锁定"] += 1
        elif confirmed in ("discard", "lock"):
            counts["核实标弃" if confirmed == "discard" else "核实锁定"] += 1
        else:
            counts[{"review": "暂留", "existing": "原有标记"}.get(item["decision"], "待核实")] += 1
    for spent, batch in run.get("artifact_batches", {}).items():
        total = batch.get("expected")
        if total is None:
            rows.append((f"累计 {spent} 树脂", "金色列表待核实"))
            continue
        visited = batch.get("visited", 0)
        read = batch.get("detail_pairs", 0)
        note = f"五星 {total} · 打开 {visited} · 读全 {read}"
        if batch.get("stop"):
            note += " · " + batch["stop"]
        rows.append((f"累计 {spent} 树脂", note))
    if counts:
        rows.append(("本轮核验", "  ".join(f"{k} {n}" for k, n in counts.items())))
    return rows


def cassette_rows(day):
    from apps.nte.strategy import TAPES

    plan = day.get("plan") or {}
    families = TAPES.get((plan.get("stage"), plan.get("level")))
    if not families:
        return []
    rules = (plan.get("advice") or {}).get("cards", {})
    source = {"external": "外部方案", "history": "同目标历史"}.get(plan.get("source"), "本地")
    rows = [("卡带方案", f"{source} · {plan.get('target') or '目标未定'} · {plan['stage']}")]
    for name in families:
        row = rules.get(name) or {}
        if not row.get("main"):
            rows.append((name, row.get("review") or "没有该套规则，保留待查"))
            continue
        core = "、".join(row.get("core", [])) or "未指定，四条暂留"
        hold = "、".join(row.get("hold_if", [])) or "无"
        rows.append(
            (
                name,
                (
                    f"主属性 {'、'.join(row['main'])} · 有效 {'、'.join(row['subs'])}"
                    f" · 三有效 / 四条至少两有效且含核心 {core} · 主属性匹配且两有效保留 · 额外保护 {hold}"
                ),
            )
        )
    counts = Counter()
    for i, batch in enumerate(day.get("ledger", []), 1):
        screening = batch.get("screening") or {}
        items = screening.get("items", [])
        if not items:
            rows.append((f"第 {i} 批", "无可核验的筛选记录"))
        for j, row in enumerate(items, 1):
            item = row.get("item") or {}
            action = row.get("decision")
            verified = row.get("mark_verified") is True and row.get("mark_after") == action
            tag = (
                "暂留"
                if action == "review"
                else {"lock": "已锁", "discard": "已标弃"}.get(action, "待核实")
                if verified
                else "未单列回执"
            )
            counts[tag] += 1
            label = f"{item.get('set') or '未知套装'} · {item.get('main') or '未知主属性'}"
            rows.append(
                (f"{i}–{j} · {tag}", f"{label} · {row.get('reason') or action or '待核实'}")
            )
    if counts:
        rows.insert(1, ("各批可见掉落", "   ".join(f"{tag} {n}" for tag, n in counts.items())))
    return rows


def relic_rows(data):
    plan = data.get("strategy") or {}
    rules = plan.get("relic_rules") or {}
    if not rules:
        return []
    sources = plan.get("screening", {}).get("sets", {})
    labels = {"confirmed_preset": "外部确认预设", "custom": "外部制定", "review": "外部待查"}
    rows = []
    for family, slots in rules.items():
        source = labels.get(sources.get(family), "随选本方案，未单独确认")
        rows.append((family, source))
        if not isinstance(slots, dict):
            continue
        for slot, mains in slots.items():
            if not isinstance(mains, dict):
                continue
            for main, spec in mains.items():
                if isinstance(spec, dict) and spec.get("effective"):
                    suffix = "仅初始 · 核心 " + "/".join(spec.get("core", []))
                    if slot not in ("头部", "手部"):
                        suffix += " · 主属性匹配且两有效保留"
                    rows.append(
                        (
                            f"{slot} · {main}",
                            (
                                f"三有效 / 四条至少两有效且含核心 · "
                                f"{'、'.join(spec['effective'])} · {suffix}"
                            ),
                        )
                    )
    for i, battle in enumerate(data.get("battles", []), 1):
        for j, row in enumerate(battle.get("screening", []), 1):
            item = row["item"]
            label = {"lock": "已锁", "discard": "已标弃", "none": "暂留"}.get(
                row.get("mark_after"), "待核实"
            )
            reason = {
                "known_type_unmatched": "主属性不匹配",
                "excluded_main": "排除主属性",
                "variable_main_keep": "可变主属性匹配且至少两条有效，保留",
                "weekly_outside_target": "周本非目标套",
                "off_main_keep": "副属性达标，主属性不符保留",
                "three_effective": "初始三条全有效",
                "priority_covered": "最高优先属性齐备",
                "priority_missing": "缺最高优先属性",
                "insufficient_effective": "有效词条不足",
            }.get(row["reason"], row["reason"])
            if row.get("hits") is not None:
                reason = f"{reason} · 命中 {row['hits']} 条"
            rows.append(
                (
                    f"{i}–{j} · {label}",
                    (
                        f"{item.get('set') or '套装待核'} · "
                        f"{item.get('slot')} · {item.get('main')} · {reason}"
                    ),
                )
            )
    return rows
