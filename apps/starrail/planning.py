"""Offline inputs to one run. A plan is frozen until the next invocation."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path

from .policy import game_day

PROJECT = Path(__file__).resolve().parents[2]
LOCAL_PLAN = PROJECT / ".local" / "strategies" / "starrail.json"
DEFAULT = LOCAL_PLAN if LOCAL_PLAN.is_file() else PROJECT / "strategies" / "starrail.json"
SOURCES = {
    "external_plan": "外部方案",
    "history": "成功历史",
    "local_default": "本地默认",
    "manual": "指定策略",
    "skip": "已完成跳过",
    "build": "更新培养",
    "trial": "专项联测",
}


def obj(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def valid(plan):
    return (
        isinstance(plan, dict)
        and all(
            isinstance(plan.get(k), str) and plan[k].strip()
            for k in ("target", "stage", "difficulty", "revision")
        )
        and plan["stage"].endswith("侵蚀隧洞")
        and isinstance(plan.get("relic_rules"), dict)
        and bool(plan["relic_rules"])
    )


def records(days, day, account):
    for n in range(8):
        key = (day - timedelta(days=n)).isoformat()
        item = days.get(key)
        if not isinstance(item, dict) or not isinstance(item.get("runs"), list):
            continue
        for row in reversed(item["runs"]):
            if isinstance(row, dict) and row.get("account") == account and not row.get("trial"):
                yield key, row


def skip_today(days, day, account):
    """No cached skip for unscoped legacy data, trial observations or a pending action."""
    for key, row in records(days, day, account):
        if key != day.isoformat():
            break
        if row.get("source") == "skip":
            continue
        return (
            row.get("result") == "COMPLETE"
            and row.get("daily_complete") is True
            and row.get("honor_status") == "已核对"
            and not row.get("pending")
        )
    return False


def choose(
    root,
    now,
    account,
    *,
    override=None,
    local_only=False,
    provider=None,
    fallback=DEFAULT,
    default_only=False,
    prior=None,
    version=None,
):
    """An external agent may supply a dated file or an injected callable. Never execute code from JSON."""
    day = game_day(now)
    days = obj(root / "history.json")
    snapshot = obj(root / "build.json")
    if snapshot.get("account", "starrail") != account:
        snapshot = {}
    if prior is not None:
        snapshot = dict(
            build=prior.get("build") or {"target": prior.get("target")},
            character=prior.get("character"),
            equipped=prior.get("equipped"),
            build_verified_at=prior.get("checked_at"),
        )
    target = snapshot.get("build", {}).get("target")
    evidence = snapshot if snapshot.get("build_verified_at") else {}

    def freeze(plan, source, reason, reference=None):
        return deepcopy(plan), dict(
            source=source,
            reason=reason,
            source_run_id=reference,
            account=account,
            selected_for=target,
        )

    if override:
        plan = obj(override)
        plan = plan.get("strategy", plan)
        if not valid(plan):
            raise ValueError("指定策略缺少版本、角色、隧洞、难度或遗器规则")
        return freeze(plan, "manual", "命令行明确指定")
    if not local_only and not default_only:
        request = dict(game_day=day.isoformat(), account=account, target=target, snapshot=evidence)
        try:
            proposal = provider(deepcopy(request)) if provider else obj(root / "agent-plan.json")
        except Exception:
            # The optional provider is outside the local trust boundary.
            proposal = {}
        if (
            isinstance(proposal, dict)
            and proposal.get("game_day") == day.isoformat()
            and proposal.get("account") == account
            and valid(proposal.get("strategy"))
            and (not target or proposal["strategy"]["target"] == target)
        ):
            return freeze(proposal["strategy"], "external_plan", "当日外部方案匹配上次培养目标")
    candidates = () if default_only else records(days, day, account)
    for key, row in candidates:
        plan = row.get("strategy")
        if version is not None and row.get("game_version") != version:
            continue
        if (
            _verified(row)
            and type(row.get("verified_runs")) is int
            and row["verified_runs"] > 0
            and row.get("stage_verified")
            and not row.get("pending")
            and valid(plan)
            and (not target or target == plan["target"])
        ):
            return freeze(plan, "history", f"复用 {key} 已核实的成功副本", row.get("run_id"))
    plan = obj(fallback)
    if not valid(plan):
        # The reviewed ordinary cavern is independent of character-specific
        # relic rules. With no build file it can never authorize a mark.
        return freeze(
            dict(
                revision="daily-only-v1",
                target=target,
                relic_rules={},
                stage="密伶之径·侵蚀隧洞",
                difficulty="VI",
                target_sets_complete=False,
                needs_echo=None,
            ),
            "local_default",
            "无可用方案，使用固定隧洞，遗器留待复核",
        )
    if target and plan["target"] != target:
        plan.update(target=target, relic_rules={}, target_sets_complete=False, needs_echo=None)
        return freeze(plan, "local_default", "新目标暂无方案，沿用默认本，遗器留待复核")
    return freeze(
        plan,
        "local_default",
        "演示使用默认方案" if default_only else "无可用外部方案或成功历史，使用本地默认本",
    )


def _verified(row):
    # A missing optional event sample must not erase a proven farming strategy.
    return row.get("result") == "COMPLETE" or (
        row.get("result") == "REVIEW"
        and row.get("core_verified") is True
        and row.get("daily_complete") is True
        and row.get("honor_status") == "已核对"
        and not row.get("pending")
    )


def update_runs(days, data):
    """One upsert per run ID. Store verified rules for recovery even after the file changes."""
    run_id, key = data.get("run_id"), data["game_day"]
    if not run_id or data.get("mode") == "build":
        return
    from .monitor import honor_status
    from .route import complete, completed_runs

    rows = days.setdefault(key, {}).setdefault("runs", [])
    selection = data.get("selection", {})
    plan = data.get("strategy", {})
    battles = data.get("battles", [])
    record = dict(
        **selection,
        run_id=run_id,
        trial=bool(data.get("trial")),
        result=data["status"],
        updated_at=data["updated_at"],
        message=data.get("message"),
        revision=plan.get("revision"),
        stage=plan.get("stage"),
        difficulty=plan.get("difficulty"),
        verified_runs=completed_runs(battles),
        pending=bool(
            data.get("pending_battle")
            or data.get("pending_action")
            or data.get("rewards", {}).get("pending")
        ),
        rewards=data.get("rewards", {}),
        core_verified=bool(data.get("core_verified")),
        daily_complete=complete(data.get("daily", {})),
        honor_status=honor_status(data),
        events=data.get("events", []),
        restarts=data.get("restarts", 0),
        incidents=data.get("incidents", []),
        decisions=data.get("decisions", []),
    )
    record["game_version"] = data.get("growth", {}).get("version") or (
        data.get("version") or {}
    ).get("installed_version")
    record["stage_verified"] = any(
        b.get("stage") == plan.get("stage")
        and b.get("after")
        and b.get("difficulty") == plan.get("difficulty")
        for b in battles
    )
    if record["stage_verified"] and _verified(record) and not record["trial"]:
        record["strategy"] = plan
    rows[:] = [r for r in rows if r.get("run_id") != run_id] + [record]


def reward_line(report):
    names = {"claimed": "已领", "checked": "已核对", "absent": "无活动", "claimable": "可领取"}
    result = [
        label + " " + names.get(report.get(key), "待核对")
        for key, label in (
            ("signin", "活动签到"),
            ("battle_pass", "勋礼任务"),
            ("pass_rewards", "等级奖励"),
        )
    ]
    assignment = report.get("assignments")
    if assignment:
        status = {
            "claimed_running": "已领并自动续派",
            "already_running": "进行中，无待领",
            "running_unverified": "进行中，领取待核对",
        }.get(assignment.get("status"), "待核对")
        count = assignment.get("slots")
        result.append("委托 " + status + (f" {count}/4" if count else ""))
    if report.get("mission_xp"):
        result.append(f"经验 +{report['mission_xp']}")
    if report.get("pending"):
        result.append("待复核 " + report["pending"])
    return "    ".join(result)


def history_lines(item):
    from .incidents import lines as incident_lines

    lines = []
    for row in reversed(item.get("runs", [])):
        source = SOURCES.get(row.get("source"), "旧版")
        stage = (
            "无需开本" if not row.get("stage") else f"{row['stage']} {row.get('difficulty', '')}"
        )
        number = row.get("run_id", "")[:8]
        lines.append(
            f"{source}    {stage}    {row.get('revision') or '—'}    {row['result']}    {number}"
        )
        if row.get("rewards"):
            lines.append(reward_line(row["rewards"]))
        lines.extend(incident_lines(row))
        if row.get("reason"):
            lines.append(
                row["reason"]
                + ("    来源 " + row["source_run_id"][:8] if row.get("source_run_id") else "")
            )
        for d in row.get("decisions", []):
            lines.append(
                f"第 {d['index']} 次起    {d['stage']} × {d.get('runs', 1)}    {d['cost']} 点    {d['reason']}"
            )
        for e in row.get("events", []):
            lines.append(f"{e['code']}    {e['message']}")
        if row.get("message") and row["result"] in ("STOPPED", "REVIEW", "CANCELLED"):
            lines.append(row["message"])
    return lines
