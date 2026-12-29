"""Local run status, verified daily progress and character information. No image history."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import time

from .policy import game_day
from .route import complete, completed_runs
from .planning import SOURCES, update_runs

PROJECT = Path(__file__).resolve().parents[2]
ROOT = PROJECT / "state" / "starrail"
STRATEGY = PROJECT / "strategies" / "starrail.json"
STATES = {
    "RUNNING": "运行中",
    "COMPLETE": "本轮完成",
    "REVIEW": "等待复核",
    "STOPPED": "已停止",
    "CANCELLED": "已取消",
    "INTERRUPTED": "进程中断",
}
ACTIVITY = {
    "ASSIGNMENT_STATE": "核对委托奖励与自动续派",
    "CHECK_SIGNIN": "核对活动签到",
    "OPEN_EVENTS": "从手机菜单打开旅情事记",
    "OPEN_GIFT_EVENT": "打开当期签到活动",
    "SIGNIN_LOOKUP": "核对活动公告与页面",
    "CLAIM_SIGNIN": "领取免费签到奖励",
    "DISMISS_SIGNIN": "关闭获得物品弹窗并复核签到",
    "CLOSE_EVENTS": "返回培养目标",
    "ACK_DISCONNECT": "核实断线后重新登录",
    "VACATE_LAST": "核实末位空缺",
    "PICK_FRIEND": "核实替补好友",
    "RESTART": "网络中断，重新启动",
    "NETWORK_FAILURE": "已确认网络故障",
    "FIND_ECHO": "查找历战余响",
    "ECHO_LIST": "核对周本次数",
    "BACK_BUILD": "返回培养页",
    "OPEN_ECHO": "检查周本与开拓力",
    "STARTING": "检查本地策略和模型",
    "LAUNCH": "核对版本并等待游戏窗口",
    "READY": "等待可识别的游戏界面",
    "CHECK_SUPPLY": "检查列车补给",
    "SUPPLY_CHECKED": "已通过入场检查",
    "CLAIM_SUPPLY": "等待列车补给结果",
    "CLOSE_SUPPLY": "返回游戏世界",
    "CONFIRM_SUPPLY": "列车补给第二步 · 等待奖励或世界",
    "SELF_CHECK": "状态自检异常",
    "TERRA_DECISION": "收到 Terra 恢复决策",
    "CLAUDE_DECISION": "收到 Claude 恢复决策",
    "CLAUDE_RESTART": "Claude 请求重启本轮实例",
    "ALTERNATE_HUD": "独立核对界面图标",
    "RECOVERY_VERIFIED": "已核实恢复目标",
    "RECOVER_WORLD": "退出手机菜单",
    "ENTER": "等待进入游戏",
    "ACK_NETWORK": "重新连接游戏",
    "OPEN_GUIDE": "打开指南",
    "BACK_TO_GUIDE": "返回指南",
    "BACK_TO_CHARACTER": "返回角色面板",
    "OPEN_DAILY_TAB": "核对每日实训",
    "RECHECK_DAILY": "复查每日实训",
    "CLAIM_TASK": "核对任务活跃度",
    "CLAIM_MILESTONES": "领取活跃度奖励",
    "CLOSE_DAILY_REWARD": "确认实训奖励",
    "CLOSE_DAILY": "实训核对结束",
    "OPEN_PHONE": "打开菜单",
    "OPEN_HONOR": "检查无名勋礼",
    "OPEN_MISSIONS": "检查勋礼任务",
    "OPEN_REWARDS": "检查勋礼奖励",
    "CLAIM_HONOR": "领取无名勋礼",
    "CLOSE_HONOR_REWARD": "确认勋礼奖励",
    "CLOSE_HONOR": "勋礼核对结束",
    "OPEN_BUILD": "核对培养目标",
    "READ_CHARACTER": "读取角色面板",
    "READ_EQUIPPED": "读取已装备遗器",
    "NEXT_EQUIPPED": "核对已装备遗器",
    "CLOSE_EQUIPPED": "复核角色面板",
    "CLOSE_CHARACTER": "复核培养目标",
    "OPEN_CAVERN": "核实副本与开拓力",
    "OPEN_TEAM": "检查编队",
    "INCREASE_RUNS": "增加挑战次数",
    "DECREASE_RUNS": "减少挑战次数",
    "OPEN_SUPPORT": "选择好友支援",
    "SWAP_FRIEND": "互换同名角色",
    "CONFIRM_SWAP": "确认好友支援",
    "START_BATTLE": "等待战斗结算",
    "OPEN_DROPS": "检查新掉落",
    "NEXT_DROP": "检查下一件遗器",
    "MARK_DISCARD": "核实弃置标记",
    "MARK_LOCK": "核实锁定标记",
    "CLOSE_DROPS": "复核结算标记",
    "REPEAT_ECHO": "历战余响再来一次",
    "EXIT_STAGE": "退出关卡",
    "RETURN_WORLD": "返回场景",
    "TIMEOUT": "等待核实超时",
}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".tmp", dir=path.parent, encoding="utf8", delete=False
    ) as f:
        temp = Path(f.name)
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
    try:
        # Windows can refuse a replace while the GUI has just opened the previous file.
        for attempt in range(4):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.015)
    finally:
        temp.unlink(missing_ok=True)


def load(path):
    try:
        item = json.loads(path.read_text(encoding="utf-8-sig"))
        return item if isinstance(item, dict) else {}
    except (ValueError, OSError):
        return {}


def honor_status(data):
    if data.get("honor_unlisted"):
        return "本轮未见入口"
    if data.get("honor_max"):
        return "已核对"

    def checked(key):
        tab = data.get(key, {})
        badge = "missions_badge" if key == "missions" else "rewards_badge"
        return tab.get("claim_all") is False and tab.get(badge) is False

    if checked("missions") and checked("honor"):
        return "已核对"
    if any(data.get(key, {}).get("claim_all") for key in ("missions", "honor")):
        return "有待领取"
    return "待核对"


def _remember(days, data):
    """Only game observations count. Starting, stopping or finishing a script proves nothing."""
    daily = data.get("daily") or {}
    day = data.get("game_day")
    value = daily.get("activity", {}).get("current")
    claimed = daily.get("milestones_claimed")
    if not day or type(value) is not int or not isinstance(claimed, list):
        return
    previous = days.get(day, {})
    if previous.get("complete") and not complete(daily):
        return
    summary = dict(
        activity=value,
        claimed=len(claimed),
        complete=complete(daily),
        trial=bool(data.get("trial")),
        honor=honor_status(data),
    )
    if data.get("rewards"):
        summary["signin"] = data["rewards"]["signin"]
        assignment = data["rewards"].get("assignments")
        if assignment:
            summary["assignments"] = {
                k: assignment.get(k)
                for k in (
                    "status",
                    "slots",
                    "phase",
                    "receipt_seen",
                    "hours_after",
                    "pending",
                    "trace",
                    "review",
                )
            }
    if data.get("allocation"):
        summary.update(allocation=data["allocation"], power_allocation=data.get("power_allocation"))
    if previous and summary["honor"] == "待核对" and not data.get("missions"):
        summary["honor"] = previous.get("honor", "待核对")
    days[day] = {**previous, **summary}


def publish(snapshot, status, message, root=ROOT, *, run_only=False):
    stamp = datetime.now(timezone.utc).isoformat()
    data = {**snapshot, "status": status, "message": message, "updated_at": stamp}
    run = {
        k: data[k]
        for k in (
            "game_day",
            "mode",
            "revision",
            "trial",
            "run_id",
            "worker_pid",
            "worker_started",
            "status",
            "message",
            "updated_at",
            "agent_review",
            "selection",
            "events",
            "restarts",
            "decisions",
            "version",
            "rewards",
            "supply",
            "supply_check",
            "self_check",
            "external_reviews",
            "disposition",
            "trace_point",
            "trace_error",
            "login_retries",
            "resource_retries",
            "incidents",
            "guide_search",
            "allocation",
            "power_allocation",
        )
        if k in data
    }
    run["target"] = data.get("build", {}).get("target")
    run["equipped_count"] = len(data.get("equipped", []))
    if not run_only:
        old = load(root / "build.json")
        from .growth import uncertain_alias

        if data.get("build_verified_at"):
            if data["build_verified_at"] != old.get("build_verified_at"):
                write(
                    root / "build.json",
                    {
                        k: data[k]
                        for k in (
                            "build_verified_at",
                            "game_day",
                            "build",
                            "character",
                            "equipped",
                            "account",
                        )
                        if k in data
                    },
                )
        elif (
            data.get("build_refresh") != "unverified"
            and run["target"]
            and (
                (
                    run["target"] != old.get("build", {}).get("target")
                    and not uncertain_alias(run["target"], old.get("build", {}).get("target"))
                )
                or data.get("account", "starrail") != old.get("account", "starrail")
            )
        ):
            # A newly seen target invalidates old equipment, even if reading the new panel fails.
            write(
                root / "build.json",
                {
                    "build": {"target": run["target"]},
                    "game_day": data["game_day"],
                    "account": data.get("account", "starrail"),
                },
            )
    if data.get("mode") != "build" and data.get("game_day"):
        days = load(root / "history.json")
        updated = dict(days)
        updated[data["game_day"]] = dict(days.get(data["game_day"], {}))
        if "runs" in updated[data["game_day"]]:
            updated[data["game_day"]]["runs"] = list(updated[data["game_day"]]["runs"])
        _remember(updated, load(root / "daily.json"))
        if not run_only:
            _remember(updated, data)
        update_runs(updated, data)
        earliest = (date.fromisoformat(data["game_day"]) - timedelta(days=7)).isoformat()
        updated = {k: v for k, v in updated.items() if earliest <= k <= data["game_day"] and v}
        if updated != days:
            write(root / "history.json", updated)
        if not run_only:
            write(root / "daily.json", data)
    write(root / "run.json", run)
    if data.get("incidents") and not data.get("trial") and root.resolve() == ROOT.resolve():
        from apps.screening_feedback import publish as publish_gaps

        publish_gaps(data["incidents"])
    if data.get("growth"):
        from .growth import mirror

        mirror(root, data)
    elif not run_only and data.get("mode") == "build" and data.get("build", {}).get("target"):
        from apps.growth import ProfileMonitor
        from .growth import snapshot_of

        version = (data.get("version") or {}).get("installed_version")
        if version:
            store = ProfileMonitor(root, "starrail", data.get("account", "starrail"), version)
            fresh = snapshot_of(data)
            if fresh.get("checked_at") or fresh["target"] != store.view()["snapshot"].get("target"):
                store.refresh_snapshot(fresh)


def read(root=ROOT):
    daily, build = load(root / "daily.json"), load(root / "build.json")
    return daily, build if build.get("build_verified_at") else {}


def current_run(root=ROOT):
    run = load(root / "run.json")
    if run.get("status") == "RUNNING" and run.get("worker_pid"):
        import psutil

        try:
            alive = psutil.Process(run["worker_pid"]).create_time() == run.get("worker_started")
        except psutil.NoSuchProcess:
            alive = False
        except psutil.AccessDenied:
            alive = True
        if not alive:
            run = dict(run, status="INTERRUPTED", message="未收到任务结束回执，请核对游戏状态")
    return run


def dashboard(root=ROOT, *, now=None):
    day = game_day(now or datetime.now(timezone.utc))
    today = day.isoformat()
    daily, build = read(root)
    run = current_run(root) or daily
    days = load(root / "history.json")
    _remember(days, daily)
    previous = [(day - timedelta(days=n)).isoformat() for n in range(7, 0, -1)]
    target = (build or load(root / "build.json")).get("build", {}).get("target") or run.get(
        "target"
    )
    return dict(
        game_day=today,
        today=days.get(today, {}),
        run=run,
        previous=[(d, days.get(d, {})) for d in previous],
        daily=daily if daily.get("game_day") == today else {},
        build=build,
        target=target,
        stale=build.get("game_day") != today,
    )


def progress_text(run):
    if not run:
        return "等待首次运行"
    mode = (
        "培养更新"
        if run.get("mode") == "build"
        else ("专项联测" if run.get("trial") else "每日任务")
    )
    message = run.get("message", "")
    detail = ACTIVITY.get(message, message)
    if message in ("READ_EQUIPPED", "NEXT_EQUIPPED"):
        detail += f"  {run.get('equipped_count', 0)} / 6"
    if not detail and run.get("agent_review"):
        detail = run["agent_review"].get("feedback", "")
    if run.get("selection", {}).get("source") == "skip":
        return "今日已完成，跳过启动"
    if run.get("incidents"):
        events = run["incidents"]
        detail += (
            f"  ·  异常记录 {len(events)}，已恢复 {sum(i['status'] == 'recovered' for i in events)}"
        )
    return "  ·  ".join(x for x in (mode, STATES.get(run.get("status")), detail) if x)


def daily_lines(data):
    if not data:
        return ["本游戏日尚无执行记录。运行每日后会显示实训、勋礼和副本结果。"]
    lines = []
    from .incidents import lines as incident_lines

    lines.extend(incident_lines(data))
    selection = data.get("selection", {})
    if data.get("version"):
        lines.append(f"启动前检查    {data['version']['message']}")
    if selection:
        lines.append(
            f"选本来源    {SOURCES.get(selection['source'], '—')}    {selection['reason']}"
        )
    for event in data.get("events", []):
        lines.append(f"{event['code']}    {event['message']}")
    point = data.get("trace_point")
    if point and data.get("status") in {"INTERRUPTED", "REVIEW", "STOPPED", "CANCELLED"}:
        frame = point.get("frame") or {}
        where = f"{frame['session_id']} / {frame['frame_id']}" if frame else "无新帧"
        lines.append(
            f"状态    {point.get('source_phase', '—')} → {point.get('requested_phase', '—')}"
            f"    实际画面 {point.get('observed', '未知')}    {where}"
        )
        if point.get("journal"):
            lines.append(f"状态证据    supervision/{point['journal']}")
    if data.get("trace_error"):
        lines.append(f"记录异常    {data['trace_error']}")
    if data.get("trial"):
        lines.append("这次记录来自专项联测。")
    if data.get("rewards"):
        from .planning import reward_line

        lines.append(reward_line(data["rewards"]))
    missions, honor = data.get("missions", {}), data.get("honor", {})
    if honor:
        xp = honor["weekly_xp"]
        lines.append(
            f"无名勋礼    等级 {honor['level']}    本周经验 {xp['current']} / {xp['target']}"
        )
    for key, label in (("spent_daily", "今日"), ("spent_week", "本周")):
        spent = missions.get(key)
        if spent:
            lines.append(f"{label}开拓力任务    {spent['current']} / {spent['target']}")
    claimed = data.get("claims", [])
    if claimed:
        names = {"task": "实训任务", "milestone": "活跃奖励", "honor": "勋礼"}
        lines.append("本轮已领取    " + "    ".join(f"{names[k]} {v}" for k, v in claimed))
    battles = data.get("battles", [])
    if data.get("build_skipped") == "demo_default":
        lines.append("本次演示使用默认方案，保留上次培养快照")
    if data.get("allocation") == "weekly_then_cavern":
        lines.append("分配方案    Ext Agent · 先历战余响，余量刷培养方案的侵蚀隧洞")
        if battles and type((battles[-1].get("after") or {}).get("current")) is int:
            lines.append(f"最近结算    剩余开拓力 {battles[-1]['after']['current']}")
    if data.get("run_selector"):
        count = data["run_selector"]
        lines.append(f"选择挑战次数    {count['current']} → {count['target']}")
    if "planned_runs" in data:
        planned = min(data["planned_runs"], data["run_limit"])
        lines.append(
            f"本轮副本    {completed_runs(battles)} / {planned} 次已核实"
            if planned
            else "本轮无需挑战或挑战预算为零"
        )
    for i, battle in enumerate(battles, 1):
        marks = battle.get("marks", [])
        lines.append(
            f"第 {i} 批    {battle['stage']} {battle['difficulty']} × {battle.get('runs', 1)}    支援位 {battle.get('support_slot', '—')}"
            f"    锁定 {marks.count('lock')}    弃置 {marks.count('discard')}    未标记 {marks.count('none')}"
        )
        lines.append(
            f"开拓力    {battle['before']['current']} → {battle['after']['current']}"
            f"    后备    {battle['before']['reserve']} → {battle['after']['reserve']}"
        )
    pending = data.get("pending_battle")
    if pending:
        lines.append(
            f"第 {len(battles) + 1} 批    {pending['stage']} × {pending.get('runs', 1)}    挑战或结算待核实"
        )
    for i, battle in enumerate([*battles, pending or {}], 1):
        for review in battle.get("reviews", []):
            lines.append(f"待复核    第 {i} 批第 {review['index']} 件    {review['reason']}")
    tasks = data.get("daily", {}).get("tasks", [])
    if tasks:
        lines.append("实训任务    仅列出画面中可读取的任务，满活跃无需逐项完成")
        for task in tasks:
            p = task.get("progress") or {}
            title = task.get("title") or "任务名称待核实"
            if title.count("「") > title.count("」"):
                title += "…"
            lines.append(f"{title}    {p.get('current', '—')} / {p.get('target', '—')}")
    if not lines and data.get("status") != "RUNNING":
        return ["本轮未获取新的任务明细"]
    return lines or ["正在等待游戏内进度"]


def build_lines(view):
    snap = view["build"]
    if not snap:
        return ["尚无已核实的完整培养快照。可单独更新培养信息。"]
    b, character = snap["build"], snap["character"]
    stats = character["stats"]
    lines = [
        f"{b['target']}  ·  {character['path']}    遗器 {b['relic_grade']}    有效副属性 {b['effective_substats']}"
        + ("    等级与行迹已完成" if b.get("level_traces_complete") else "    等级或行迹待核实"),
        f"生命 {stats['hp']}    攻击 {stats['atk']}    防御 {stats['def']}    速度 {stats['speed']}",
        f"暴击率 {stats['crit_rate_pct']}%    暴击伤害 {stats['crit_dmg_pct']}%    击破特攻 {stats['break_effect_pct']}%",
    ]
    for item in snap["equipped"]:
        lines.append(
            f"{item['slot']}    {item['name']}  +{item['level']}    {item['main']}    有效 {sum(item['hits'])}"
            + "\n        "
            + "    ".join(item["substats"])
        )
    return lines


def details(root=ROOT):
    view = dashboard(root)
    return "\n".join(
        [
            progress_text(view["run"]),
            *daily_lines(view["daily"]),
            f"培养目标    {view['target'] or '未知'}",
            *build_lines(view),
        ]
    )
