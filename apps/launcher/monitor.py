"""Read-only game details. Loading a profile never launches or changes a game."""

import re
from html import escape
from pathlib import Path

from PyQt5 import QtCore as C
from PyQt5 import QtWidgets as W

from apps.zzz.monitor import Monitor, read
from visual_processing.levels.zzz import VERSION

from .theme import Combo, label

ROOT = Path(__file__).resolve().parents[2] / "state"
NODES = {
    "routine": "日常复核",
    "select": "核对电量",
    "hia": "实战模拟",
    "patrol": "区域巡防",
    "balance": "复核结算",
    "refresh": "刷新培养目标",
    "A7": "流程结束",
    "D6": "需复核",
}
SOURCES = {"external": "外部养成方案", "history": "成功历史", "default_material": "默认素材本"}
STATUS = {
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


def zzz_html(state):
    run = state.get("current", {})
    goal = state.get("snapshot", {})
    attrs = goal.get("attributes", {})
    rewards = run.get("rewards", {})
    observed = run.get("observed", {})
    marks = observed.get("marks", run.get("marks", []))
    source = run.get("source")
    active = NODES.get(run.get("node"), "尚无完整任务记录")
    parts = [
        section(
            "本轮进度",
            [
                ("游戏日 · 阶段", f"{run.get('day', '—')}    {active}"),
                ("日常四档", "已核实" if run.get("daily") else "待核实"),
                (
                    "电量 · 已消耗",
                    f"{run.get('before', '—')} → {run.get('power', '—')}    /    {run.get('spent', '—')}",
                ),
                ("挑战 · 已结算", f"{run.get('rounds', 0)} / {run.get('planned', '—')}"),
                (
                    "签到 · 城募任务 · 奖励",
                    "   /   ".join(
                        STATUS.get(rewards.get(k), "待核实")
                        for k in ("signin", "battle_pass", "pass_rewards")
                    ),
                ),
                (
                    "未结批次",
                    f"已核对 {observed['rounds']} 次扣电 · 余额 {observed['power']}"
                    if observed
                    else None,
                ),
                ("异常", run.get("error")),
            ],
        ),
        section(
            "本轮冻结方案",
            [
                ("培养目标", run.get("target")),
                ("选本依据", SOURCES.get(source, source)),
                ("副本", run.get("stage")),
                ("分析", run.get("analysis")),
                ("筛选规则", run.get("rules")),
                ("驱动盘", f"锁定 {marks.count('lock')}    标弃 {marks.count('discard')}"),
            ],
        ),
        section(
            "下次规划 · 培养档案",
            [
                ("特训目标", goal.get("target")),
                ("状态", goal.get("training")),
                ("推荐副本", goal.get("stage")),
                ("本轮刷新", run.get("refresh")),
                ("目标采集", goal.get("checked_at")),
                ("面板与装备采集", goal.get("attributes_at")),
                (
                    "等级 · 影画 · 音擎",
                    "   /   ".join(
                        str(attrs.get(k, "—")) for k in ("level", "mindscape", "engine_level")
                    ),
                ),
                ("生命 · 防御", f"{attrs.get('hp', '—')}   /   {attrs.get('def', '—')}"),
                ("暴击率 · 暴击伤害", f"{attrs.get('cr', '—')}   /   {attrs.get('cd', '—')}"),
            ],
        ),
    ]
    gear = attrs.get("gear")
    if isinstance(gear, list):
        parts.append(
            section(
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
        )
    history = [
        (
            row["day"],
            "  ·  ".join(
                [
                    NODES.get(row["node"], "—"),
                    SOURCES.get(row.get("source"), "—"),
                    str(row.get("stage", "—")),
                    f"{row['spent']} 电量",
                ]
            ),
        )
        for row in state.get("days", [])
    ]
    parts.append(
        section("近七日与本日 · 每日末次记录", history or [("暂无记录", "完成任务后自动归档")])
    )
    for key, row in state.get("standalone", {}).items():
        parts.append(
            section(
                key,
                [
                    ("游戏日", row.get("sweep_day")),
                    ("日常四档", "已核实" if row.get("daily_verified") is True else "待核实"),
                    ("流程状态", row.get("state")),
                    ("副本", row.get("stage")),
                    ("已消耗", row.get("spent")),
                ],
            )
        )
    return "".join(parts)


def summary(root, game, alias):
    if game == "zzz":
        state = Monitor(root / game, alias, VERSION).view()
        if alias == "default":
            other = {}
            for filename, title in (("live-v2", "最近独立实验"), ("latest", "最近单独日常或演示")):
                row = read(root / game / (filename + ".json"))
                if (
                    row.get("game") == game
                    and row.get("version") == VERSION
                    and row.get("mode") != "production"
                ):
                    other[title] = row
            state["standalone"] = other
        return zzz_html(state)
    if game in ("genshin", "wuthering"):
        files = list((root / "field" / game).glob("*/daily.json"))
        records = [
            row
            for file in files
            for row in read(file).values()
            if isinstance(row, dict) and row.get("game") == game and row.get("mode") == "production"
        ]
        if records and len(files) == 1:
            last = records[-1]
            return section(
                "最近正式任务",
                [
                    ("游戏日", last.get("day")),
                    ("日常", "已核实" if last.get("daily") is True else "待核实"),
                    ("已消耗", last.get("spent")),
                    ("签到", last.get("signin")),
                    ("通行证任务", last.get("battle_pass")),
                    ("通行证奖励", last.get("pass_rewards")),
                    ("未决操作", "需复核" if last.get("pending") else "无"),
                ],
            )
    elif game == "nte":
        record = read(root / game / "dove" / "latest.json")
        if record.get("game") == game:
            return section(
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
                ],
            )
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
        if game == "zzz":
            for p in sorted((root / game / "monitor").glob("profile-*")):
                alias = p.name[8:]
                if alias != "default" and re.fullmatch("[a-z0-9_-]{1,32}", alias):
                    self.alias.addItem(alias, alias)
            header.addWidget(self.alias)
            self.alias.currentIndexChanged.connect(self.refresh)
        header.addWidget(label("本地只读  ·  3 秒刷新", "muted"))
        layout.addLayout(header)
        self.content = W.QTextBrowser()
        self.content.setStyleSheet("QTextBrowser{background:#0e111b; border:none; color:#e3e9ff;}")
        self.content.setOpenLinks(False)
        layout.addWidget(self.content)
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.previous = None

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
