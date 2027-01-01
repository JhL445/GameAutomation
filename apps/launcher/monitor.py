"""Read-only game details. Loading a profile never launches or changes a game."""

import re
from datetime import UTC
from hashlib import sha256
from html import escape
from pathlib import Path

from PyQt5 import QtCore as C
from PyQt5 import QtWidgets as W

from apps.screening_summary import action_rows, cassette_rows
from apps.growth import DEFAULTS, profile_id, read
from apps.zzz.monitor import Monitor
from visual_processing.levels.zzz import VERSION

from .theme import Combo, label

ROOT = Path(__file__).resolve().parents[2] / "state"
NODES = {
    "battle": "副本挑战",
    "routine": "日常复核",
    "select": "核对电量",
    "hia": "实战模拟",
    "patrol": "区域巡防",
    "balance": "复核结算",
    "refresh": "刷新培养目标",
    "A7": "流程结束",
    "D6": "需复核",
}
SOURCES = {
    "external": "外部养成方案",
    "history": "成功历史",
    "default_material": "默认素材本",
}
SOURCES.update(
    not_needed="本轮无需选本",
    skip="本轮无需选本",
    external_plan="外部养成方案",
    local_default="本地默认",
    daily_only="日常保底",
    manual="指定策略",
    planning="等待选本",
)
STATUS = {
    "legacy": "旧版记录",
    "checked": "已核对",
    "review": "保留待复核",
    "STARTING": "启动检查",
    "LAUNCH": "启动中",
    "READY": "已就绪",
    "disabled": "使用本地或指定方案",
    "timeout": "决策时尚未返回",
    "absent": "未收到本轮方案",
    "invalid": "方案校验失败",
    "ready": "已收到方案",
    "unused": "本轮无需选本",
    "reading": "读取中",
    "game_managed": "游戏内自动管理",
    "relic_rules": "按本轮遗器策略",
    "verified": "已核实",
    "unverified": "待复核",
    "unavailable": "无可领",
    "claimed": "已领",
    "incomplete": "未完成",
    "pending": "等待中",
    "unchecked": "未核实",
    "complete": "特训已完成",
    "active": "特训中",
    "perfect-v1": "仅锁定完美胚子",
    "none": "无需筛选",
}


def text(value):
    if value is None or value == "":
        return "—"
    return escape(str(STATUS.get(str(value), value)))


def section(title, rows):
    cells = "".join(
        f'<tr><td width="146" style="color:#a5b4d3">{escape(k)}</td><td>{text(v)}</td></tr>'
        for k, v in rows
    )
    return (
        f'<h3 style="color:#bcb7ff">{escape(title)}</h3>'
        f'<table width="100%" cellspacing="0" cellpadding="6" bgcolor="#191e2e">{cells}</table>'
    )


GAMES = {
    "starrail": ("开拓力", "每日实训", "勋礼", "遗器"),
    "wuthering": ("波片", "每日活跃", "电台", "声骸"),
    "zzz": ("电量", "日常四档", "城募", "驱动盘"),
}


def values(mapping, *keys):
    return "   /   ".join(str(mapping[k]) if mapping.get(k) is not None else "—" for k in keys)


def goal_html(game, goal, refresh):
    rows = [
        ("培养目标", goal.get("target")),
        ("本轮刷新", refresh),
        ("目标采集", goal.get("checked_at")),
    ]
    extra = ""
    if game == "starrail":
        build = goal.get("build", {})
        character = goal.get("character", {})
        stats = character.get("stats", {})
        rows.extend(
            [
                ("命途", character.get("path")),
                (
                    "遗器评级 · 有效词条",
                    values(build, "relic_grade", "effective_substats"),
                ),
                ("生命 · 攻击 · 防御", values(stats, "hp", "atk", "def")),
                (
                    "速度 · 暴击率 · 暴伤",
                    values(stats, "speed", "crit_rate_pct", "crit_dmg_pct"),
                ),
            ]
        )
        gear = goal.get("equipped", [])
        if gear:
            extra = section(
                "遗器 · 已装备",
                [
                    (
                        str(item.get("slot", "—")),
                        f"{item.get('name', '—')} +{item.get('level', '—')}    {item.get('main', '—')}",
                    )
                    for item in gear[:6]
                ],
            )
    elif game == "wuthering":
        t = goal.get("training", {})
        echo = t.get("echo") or {}
        rows.extend(
            [
                ("材料副本", t.get("domain")),
                ("金色材料 · 持有 / 需求", " / ".join(map(str, t.get("gold") or []))),
                (
                    "可填补",
                    "是"
                    if t.get("fillable") is True
                    else "否"
                    if t.get("fillable") is False
                    else None,
                ),
                ("声骸套装 · 来源", values(echo, "set", "domain")),
            ]
        )
    else:
        attrs = goal.get("attributes", {})
        rows.extend(
            [
                ("特训状态", goal.get("training")),
                ("推荐副本", goal.get("stage")),
                ("面板与装备采集", goal.get("attributes_at")),
                (
                    "等级 · 影画 · 音擎",
                    values(attrs, "level", "mindscape", "engine_level"),
                ),
                ("生命 · 防御", values(attrs, "hp", "def")),
                ("暴击率 · 暴击伤害", values(attrs, "cr", "cd")),
            ]
        )
        gear = attrs.get("gear")
        if isinstance(gear, list):
            extra = section(
                "驱动盘 · 最近一次面板记录",
                [
                    (
                        f"{i} 号位",
                        f"{g[0]}    {g[1]} +{g[2]}    "
                        + "  ".join(f"{k} +{v}" for k, v in g[3].items()),
                    )
                    for i, g in enumerate(gear[:6], 1)
                    if isinstance(g, list) and len(g) == 4 and isinstance(g[3], dict)
                ],
            )
    return section("下次规划 · 培养档案", rows) + extra


def diagnostic_rows(run):
    """A last observed frame may differ from the last image actually retained."""
    point = run.get("trace_point") or run.get("failure") or {}
    if not point:
        return []
    seen = point.get("last_observation") or point
    frame = seen.get("frame")
    info = frame if isinstance(frame, dict) else seen
    session = info.get("session_id") or info.get("session")
    number = info.get("frame_id") or info.get("frame")
    rows = []
    current = point.get("source_phase") or point.get("phase") or "—"
    target = point.get("requested_phase")
    if target:
        current += f" → {target}（预期）"
    rows.append(
        (
            "故障节点",
            f"{current} · {seen.get('node') or seen.get('observed') or seen.get('scene') or '未知'}",
        )
    )
    if session and number:
        rows.append(("最后观测", f"{session} / {number}"))
    kept = point.get("last_kept")
    if kept:
        rows.append(("已存证据", f"{kept['events']} · 行 {kept['line']} · 帧 {kept['frame']}"))
    elif point.get("journal"):
        rows.append(("状态日志", "supervision/" + point["journal"]))
    elif point.get("trace"):
        rows.append(("分段日志", f"{run.get('run_id') or ''}/{point['trace']}"))
    return rows


def incident_rows(row):
    from apps.incidents import lines

    return [("异常与恢复", note) for note in lines(row)]


def incident_history(rows):
    from apps.incidents import lines

    days = {}
    for row in rows:
        if row.get("day"):
            days.setdefault(row["day"], []).extend(lines(row))
    facts = [(day, note) for day in sorted(days, reverse=True)[:8] for note in days[day]]
    return section("异常历史", facts) if facts else ""


def profile_html(game, state):
    currency, daily, season, gear = GAMES[game]
    run = state.get("current", {})
    rewards = run.get("rewards", {})
    observed = run.get("observed", {})
    marks = observed.get("marks", run.get("marks", []))
    source = run.get("source")
    node = run.get("node")
    active = NODES.get(node, STATUS.get(node, node or "暂无任务记录"))
    progress = [
        ("游戏日 · 阶段", f"{run.get('day', '—')}    {active}"),
        (daily, "已核实" if run.get("daily") is True else "待核实"),
        (currency + " · 已消耗", values(run, "spent")),
        (
            "挑战 · 已结算",
            values(run, "rounds", "planned")
            if run.get("planned") is not None
            else run.get("rounds"),
        ),
        (
            f"签到 · {season}任务 · 奖励",
            "   /   ".join(
                STATUS.get(rewards.get(k), "待核实")
                for k in ("signin", "battle_pass", "pass_rewards")
            ),
        ),
    ]
    if type(run.get("activity")) is int:
        cap = {"starrail": 500, "zzz": 400}.get(game, 100)
        progress[1] = (daily, f"{run['activity']} / {cap}    ·    {progress[1][1]}")
    if run.get("power") is not None:
        progress.insert(3, ("起始 · 结余", values(run, "before", "power")))
    if game == "zzz" and run.get("farming"):
        progress.append(
            (
                "清电量",
                {
                    "checking": "等待电量核验",
                    "running": "按本轮方案执行",
                    "settled": "已核对扣电与产出",
                    "budget_low": "预算不足一场，跳过",
                    "power_low": "电量或预算不足所选副本，跳过",
                    "meter_unknown": "电量未核实，未进本",
                    "disc_review": "已核实扣电，新盘保留待复核，未再战",
                }.get(run["farming"], "待核实"),
            )
        )
    if observed:
        progress.append(
            (
                "未结批次",
                f"已核对 {observed.get('rounds', '—')} 次扣电 · 余额 {observed.get('power', '—')}",
            )
        )
    if run.get("restarts"):
        progress.append(("启动重试", f"{run['restarts']} / 3"))
    progress.extend(incident_rows(run))
    choices = {
        "observe": "仅复查新帧",
        "wait": "延长观察",
        "recover": "恢复核验",
        "retry": "重读证据",
        "relocate": "重新定位",
        "advance": "核对出口",
        "restart": "重启",
        "abort": "终止",
        "escalate": "上报",
        "hold": "保留现场",
    }
    for review in () if run.get("incidents") else run.get("external_reviews", []):
        choice = choices.get(review.get("choice"), "暂停")
        phase = review.get("phase") or ""
        if phase:
            choice = f"{phase} · {choice}"
        progress.append(
            (
                "外部复核",
                f"{choice} · {review.get('scene', 'UNKNOWN')} · {review.get('reason', '')}",
            )
        )
    if run.get("error"):
        progress.append(("异常", run["error"]))
        progress.extend(diagnostic_rows(run))
    if run.get("trace_error"):
        progress.append(("证据记录失败", run["trace_error"]))
    parts = [
        section("本轮进度" if not state.get("legacy") else "最近记录 · 旧版档案", progress),
        section(
            "本轮冻结方案",
            [
                ("培养目标", run.get("target")),
                (
                    "外部规划",
                    "服务不可用" if run.get("planner") == "unavailable" else run.get("planner"),
                ),
                ("选本依据", SOURCES.get(source, source)),
                ("实际副本" if game == "wuthering" else "副本", run.get("stage")),
                *(
                    [
                        ("推荐副本", run.get("preferred_stage")),
                        (
                            "用途",
                            {"training": "目标养成", "daily_only": "每日保底"}.get(
                                run.get("purpose")
                            ),
                        ),
                    ]
                    if game == "wuthering" and run.get("purpose")
                    else []
                ),
                *(
                    [
                        (
                            "推荐本入口",
                            {
                                "travel": "仅显示前往，需核实路线",
                                "direct": "可直接挑战",
                                "not_visible": "当前列表未显示",
                                "ambiguous": "名称不唯一",
                                "unknown_target_route": "目标本待核实",
                            }.get(run["route_status"], "待核实"),
                        )
                    ]
                    if game == "wuthering" and run.get("route_status")
                    else []
                ),
                *([("计划复用", "当日相同条件")] if run.get("plan_cache_hit") else []),
                *(
                    [
                        (
                            "进本前目标变化",
                            f"{run['target_check'].get('previous') or '未知'} → {run['target_check']['observed']}",
                        )
                    ]
                    if (run.get("target_check") or {}).get("status") == "changed"
                    else []
                ),
                ("分析", run.get("analysis")),
                ("声骸筛选" if game == "wuthering" else "筛选规则", run.get("rules")),
            ]
            + (
                [(gear, f"锁定 {marks.count('lock')}    标弃 {marks.count('discard')}")]
                if run and game != "wuthering"
                else []
            ),
        ),
        goal_html(game, state.get("snapshot", {}), run.get("refresh")),
    ]
    if game == "zzz" and run and action_rows(run):
        parts.append(section("驱动盘标准与标记", action_rows(run)))
    if game == "starrail" and run.get("screening_rows"):
        parts.append(section("遗器标准与标记", run["screening_rows"]))
    history = []
    for row in state.get("days", []):
        facts = [
            NODES.get(row.get("node"), "—"),
            "日常已核实" if row.get("daily") is True else "日常待核实",
            SOURCES.get(row.get("source")),
            row.get("stage"),
            f"{row.get('spent', '—')} {currency}",
            row.get("error"),
        ]
        history.append((row["day"], "  ·  ".join(str(s) for s in facts if s)))
        history.extend(incident_rows(row))
    parts.append(
        section(
            "近七日与本日 · 每日末次记录",
            history or [("暂无记录", "完成任务后自动归档")],
        )
    )
    for key, row in state.get("standalone", {}).items():
        parts.append(
            section(
                key,
                [
                    ("游戏日", row.get("sweep_day")),
                    (
                        "日常四档",
                        "已核实" if row.get("daily_verified") is True else "待核实",
                    ),
                    ("流程状态", row.get("state")),
                    *incident_rows(row),
                    ("副本", row.get("stage")),
                    ("已消耗", row.get("spent")),
                ],
            )
        )
    return "".join(parts)


def zzz_html(state):
    return profile_html("zzz", state)


def legacy(root, game, alias):
    """Read old-format records for this profile only. Never migrate from the UI."""
    state = {"legacy": True}
    if game == "starrail":
        from apps.starrail.growth import record, snapshot_of

        for key in ("build", "daily"):
            item = read(root / game / (key + ".json"))
            if not item or profile_id(game, item.get("account", DEFAULTS[game])) != alias:
                continue
            if key == "build":
                state["snapshot"] = snapshot_of(item)
            elif not item.get("trial") and item.get("mode") == "daily":
                state["current"] = record(item)
    else:
        from apps.wuthering.growth import record
        from apps.wuthering.strategy import VERSION as wave_version

        folder = sha256(DEFAULTS[game].encode()).hexdigest()[:24] if alias == "default" else alias
        old = read(root / "field" / game / folder / "daily.json")
        rows = [
            record(r)
            for r in old.values()
            if isinstance(r, dict)
            and r.get("game") == game
            and r.get("version") == wave_version
            and r.get("mode") == "production"
            and r.get("account")
            and profile_id(game, r["account"]) == alias
        ]
        if rows:
            state["current"] = max(rows, key=lambda r: r["day"])
    return state if len(state) > 1 else {}


def genshin_training(root, alias):
    from datetime import datetime

    from apps.genshin.growth import POLICY, VERSION, day_of

    state = read(root / "genshin" / "monitor" / ("profile-" + alias) / "summary.json")
    if not state:
        return section("培养计划", [("首位目标", "暂无记录")])
    if state.get("schema") != "genshin-monitor/v1" or state.get("game") != "genshin":
        raise ValueError("invalid training monitor")
    update = state.get("refresh") or {}
    facts = state.get("snapshot")
    if not facts:
        return section("培养计划", [("首位目标", "待核实"), ("上次检查", update.get("reason"))])

    def ratio(pair):
        return f"{pair[0]}/{pair[1]}" if pair else "未核实"

    def when(stamp):
        return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")

    fresh = (
        update.get("status") == "verified"
        and state.get("version") == VERSION
        and facts.get("policy") == POLICY
        and facts.get("origin") != "replay"
        and facts["day"] == day_of(datetime.now(UTC).isoformat())
    )
    plan = facts["suggestion"]
    talents = facts["talent"]
    weapon = facts.get("weapon") or {}
    weapon_label = weapon.get("name") or "未核实"
    if weapon.get("level"):
        weapon_label += " · " + weapon["level"]
    if weapon.get("goal"):
        weapon_label += f" → Lv.{weapon['goal']}"

    def rotation(kind):
        if kind == "weapon" and not weapon.get("verified"):
            return "武器页未核实"
        domains = plan.get(kind) or []
        if not domains:
            return "暂无已核实的秘境材料缺口"
        return "，".join(
            stage + (" · 已确认开放" if stage in plan.get("open_" + kind, []) else " · 未确认可刷")
            for stage in domains
        )

    source = {
        "history": "复用历史方案",
        "Claude": "Claude 选本",
        "local": "本地规则",
        "replay": "历史帧离线复算",
    }.get(facts.get("origin"), "待核实")
    levels = facts.get("ascension", {})
    mat = facts.get("material", {}).get("item", "突破材料")
    gear = facts["artifact"]
    domain = plan["stage"] or "待核实"
    status = "本轮已核实" if fresh else "仅显示上次记录，待重新核实"
    if facts.get("policy") != POLICY:
        status += " · 旧策略"
    if update.get("reason"):
        status += " · " + update["reason"]
    details = section(
        "提升指南 · 培养计划",
        [
            (
                "首位目标",
                f"{facts['name']}  {facts['level']} · 列表共 {facts['count']} 人",
            ),
            ("采集时间", when(facts["observed"]) + " · " + state["version"]),
            ("核实状态", status),
            (
                "等级突破",
                mat + " " + ratio(levels.get("amount"))
                if levels.get("missing")
                else "未见明确缺口",
            ),
            ("武器", weapon_label),
            *[
                ("武器材料", f"{ratio(r['amount'])} · {r['stage']} · {r['status']}")
                for r in weapon.get("rows", ())
            ],
            *[
                (
                    r["skill"] or "天赋",
                    f"{ratio(r['amount'])} · {r['stage']} · {r['status']}",
                )
                for r in talents["rows"]
            ],
            ("突破条件", talents.get("gate")),
            ("圣遗物", "已达可观水准" if gear.get("sufficient") else "待核实"),
        ],
    )
    details += section(
        "副本建议 · 仅供规划",
        [
            ("本次建议" if fresh else "上次建议", domain + " · " + source),
            ("① 武器", rotation("weapon")),
            ("② 天赋", rotation("talent")),
            (
                "③ 圣遗物",
                "，".join(s["stage"] + " · " + s["set"] + " ×4" for s in gear["sets"]) or "待核实",
            ),
            (
                "选本依据",
                {
                    "weapon": "武器材料不足，炼武秘境已确认开放",
                    "talent": "武器本不满足条件，天赋材料不足且精通秘境已确认开放",
                    "artifact": "武器、天赋均未同时确认材料缺口与当日开放",
                }.get(plan["kind"], "没有已核实的可用秘境")
                if facts.get("policy") == POLICY
                else "上次记录尚未按新优先级核实",
            ),
            (
                "外部选本",
                "本次未取得有效回复，使用本地规则" if update.get("advice_error") else source,
            ),
        ],
    )
    history = state.get("training_history", [])
    if history:
        details += section(
            "近期培养记录",
            [
                (
                    when(r["observed"])[:16],
                    f"{r['name']} · {r['level']} · {r.get('stage') or '待核实'}",
                )
                for r in history
            ],
        )
    return details


def summary(root, game, alias):
    if not re.fullmatch("[a-z0-9_-]{1,32}", alias):
        raise ValueError("invalid profile")
    if game in ("starrail", "wuthering"):
        path = root / game / "monitor" / ("profile-" + alias) / "summary.json"
        state = read(path) if path.exists() else legacy(root, game, alias)
        if path.exists() and (
            state.get("schema") != game + "-monitor/v1" or state.get("game") != game
        ):
            raise ValueError("invalid monitor")
        return profile_html(game, state)
    if game == "zzz":
        state = Monitor(root / game, alias, VERSION).view()
        if alias == "default":
            other = {}
            for filename, title in (
                ("live-v2", "最近独立实验"),
                ("latest", "最近单独日常或演示"),
            ):
                row = read(root / game / (filename + ".json"))
                if (
                    row.get("game") == game
                    and row.get("version") == VERSION
                    and row.get("mode") != "production"
                ):
                    other[title] = row
            state["standalone"] = other
        return zzz_html(state)
    if game == "genshin":
        training = genshin_training(root, alias)
        journal_id = (
            sha256(DEFAULTS[game].encode()).hexdigest()[:24] if alias == "default" else alias
        )
        files = [root / "field" / game / journal_id / "daily.json"]
        records = [
            row
            for file in files
            for row in read(file).values()
            if isinstance(row, dict) and row.get("game") == game and row.get("mode") == "production"
        ]
        if records and len(files) == 1:
            last = records[-1]
            if action_rows(last):
                training += section("圣遗物标准与标记", action_rows(last))
            return (
                training
                + section(
                    "最近正式任务",
                    [
                        ("游戏日", last.get("day")),
                        ("日常", "已核实" if last.get("daily") is True else "待核实"),
                        ("节点", last.get("node")),
                        ("秘境", (last.get("selection") or {}).get("stage")),
                        ("证据片段", last.get("segment")),
                        ("依据帧", (last.get("frame") or {}).get("frame_id")),
                        ("已消耗", last.get("spent")),
                        ("签到", last.get("signin")),
                        (
                            "探索派遣",
                            {
                                "EXPEDITION_DONE": "已领取并再次派遣",
                                "EXPEDITION_EMPTY": "派遣中，无待领",
                                "EXPEDITION_UNCERTAIN": "未核实，已留待复盘",
                            }.get(
                                last.get("expedition_result"),
                                "待核实" if last.get("expedition") else "本轮未检查",
                            ),
                        ),
                        ("通行证任务", last.get("battle_pass")),
                        ("通行证奖励", last.get("pass_rewards")),
                        ("未决操作", "需复核" if last.get("pending") else "无"),
                        ("状态", last.get("stop")),
                        *incident_rows(last),
                    ],
                )
                + incident_history(records[:-1])
            )
        return training + section("最近正式任务", [("日常", "暂无已核实记录")])
    elif game == "nte":
        daily = read(root / game / "latest.json")
        result = ""
        if daily.get("game") == game and daily.get("mode") == "production":
            result = section(
                "最近正式任务",
                [
                    ("游戏日", daily.get("day")),
                    ("状态", daily.get("status")),
                    ("节点", daily.get("node")),
                    ("消耗", daily.get("spent")),
                    ("启动重试", f"{daily.get('restarts', 0)} / 3"),
                    ("签到", daily.get("signin")),
                    ("未决操作", daily.get("pending") or "无"),
                    *incident_rows(daily),
                ],
            ) + incident_history(daily.get("incident_history", []))
            screening = cassette_rows(daily)
            if screening:
                result += section("卡带标准与标记", screening)
        record = read(root / game / "dove" / "latest.json")
        if record.get("game") == game:
            return result + section(
                "最近副本记录",
                [
                    (key, record.get(k))
                    for key, k in (
                        ("游戏日", "day"),
                        ("副本", "stage"),
                        ("状态", "status"),
                        ("消耗", "spent"),
                        ("余额", "balance"),
                    )
                ]
                + incident_rows(record),
            )
        if result:
            return result
    return section("任务记录", [("状态", "暂无可单独确认的本地任务档案")])


class GameMonitor(W.QDialog):
    def __init__(self, owner, game, name, root=ROOT):
        super().__init__(owner)
        self.game, self.root = game, root
        self.setWindowTitle(f"{name}  ·  任务监控")
        self.resize(705, 718)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 20)
        header = W.QHBoxLayout()
        header.addWidget(label(name + "  ·  任务监控", "heading"))
        header.addStretch()
        self.alias = Combo()
        self.alias.addItem("默认档案", "default")
        if game in DEFAULTS:
            for p in sorted((root / game / "monitor").glob("profile-*")):
                alias = p.name[8:]
                if alias != "default" and re.fullmatch("[a-z0-9_-]{1,32}", alias):
                    self.alias.addItem(alias, alias)
            header.addWidget(self.alias)
            self.alias.currentIndexChanged.connect(self.refresh)
        if game == "starrail" and owner is not None:
            controls = W.QPushButton("星铁任务控制")
            controls.clicked.connect(owner.starrail_details)
            header.addWidget(controls)
        if game == "genshin":
            self.training_job = None
            self.update_button = W.QPushButton("启动原神并更新培养")
            self.update_button.setToolTip(
                "仅刷新默认培养档案，不进本或花树脂。再次点击可请求停止。"
            )
            self.update_button.clicked.connect(self.update_training)
            self.alias.currentIndexChanged.connect(self.training_controls)
            header.addWidget(self.update_button)
        header.addWidget(label("本地记录  ·  3 秒刷新", "muted"))
        layout.addLayout(header)
        if game == "genshin":
            toolbar = W.QHBoxLayout()
            self.training_claude = W.QCheckBox("需要选本或处理登录异常时使用 Claude")
            self.training_claude.setToolTip(
                "启用后会向已绑定的 Claude 会话发送培养读数或异常预览，可能产生调用费用。"
            )
            self.training_message = label("", "muted")
            toolbar.addWidget(self.training_claude)
            toolbar.addStretch()
            toolbar.addWidget(self.training_message)
            layout.addLayout(toolbar)
        self.content = W.QTextBrowser()
        self.content.setStyleSheet("QTextBrowser{background:#0e111b; border:none; color:#e3e9ff;}")
        self.content.setOpenLinks(False)
        layout.addWidget(self.content)
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.previous = None

    def training_controls(self):
        active = self.training_job is not None
        self.alias.setEnabled(not active)
        self.training_claude.setEnabled(not active and self.alias.currentData() == "default")
        self.update_button.setEnabled(self.alias.currentData() == "default")
        self.update_button.setText("停止培养检查" if active else "启动原神并更新培养")

    def update_training(self):
        if self.training_job:
            self.training_job.closeWriteChannel()
            self.training_message.setText("正在停止")
            return
        if self.alias.currentData() != "default":
            return
        python = self.root.parent / ".venv-capture" / "Scripts" / "python.exe"
        if not python.is_file():
            self.training_message.setText("缺少本地采集环境")
            return
        args = [
            "-B",
            "-X",
            "utf8",
            "-m",
            "scripts.probe_genshin_training",
            "--execute",
            "--launcher",
        ]
        if self.training_claude.isChecked():
            args.append("--claude")
        job = C.QProcess(self)
        self.training_job = job
        job.setWorkingDirectory(str(self.root.parent))

        def finish(code):
            if self.training_job is not job:
                return
            self.training_job = None
            self.training_controls()
            self.training_message.setText(
                "已更新" if code == 0 else "未完成，请检查游戏窗口及档案状态"
            )
            self.refresh()
            job.deleteLater()

        job.finished.connect(finish)
        job.errorOccurred.connect(
            lambda error: finish(-1) if error == C.QProcess.FailedToStart else None
        )
        self.training_controls()
        self.training_message.setText("正在检查培养目标")
        job.start(str(python), args)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start(3000)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        try:
            html = summary(self.root, self.game, self.alias.currentData())
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            html = section("档案异常", [("状态", "读取失败，等待下一次刷新")])
        if self.previous != html:
            pos = self.content.verticalScrollBar().value()
            self.content.setHtml(html)
            self.content.verticalScrollBar().setValue(pos)
            self.previous = html
