"""Star Rail worker and read-only dashboard. The launcher never imports the vision models."""

from __future__ import annotations

from datetime import datetime
from html import escape
import json
from uuid import uuid4

from PyQt5 import QtCore as C, QtWidgets as W
from PyQt5.QtCore import Qt

from apps.starrail import monitor
from apps.starrail.planning import history_lines
from .art import icon
from .theme import button, label

BASE = monitor.PROJECT
PYTHON = BASE / ".venv-capture" / "Scripts" / "python.exe"
GUIDE = BASE / "models" / "starrail" / "guide-v2.npz"
RELIC = BASE / "models" / "starrail" / "relic-v1.npz"
MINT, AMBER, LILAC, MUTED = "#62dfbd", "#f6c37e", "#c6bfff", "#98a6c3"
DAILY_TIP = "在目标屏幕启动或复用星铁，领取奖励、按需挑战并标记新遗器。需要前台输入。"
BUILD_TIP = "启动或复用星铁，只读取培养目标、角色面板和六件装备，不领奖或消耗开拓力。"


def arguments(run_id, refresh_only):
    args = [
        "-B",
        "-X",
        "utf8",
        "-m",
        "apps.starrail.daily",
        "--launcher-run",
        run_id,
        "--guide-model",
        str(GUIDE),
        "--relic-model",
        str(RELIC),
        "--execute",
        "--launch-if-needed",
        "--allow-elevation",
    ]
    if refresh_only:
        args.extend(["--refresh-build", "--max-runs", "0"])
    return args


class StarRailJob(C.QObject):
    changed = C.pyqtSignal()
    note = C.pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.stopping = False
        self.problem = ""
        self.run_id = None
        self.external = False

    @property
    def active(self):
        return self.process is not None

    @property
    def busy(self):
        return self.active or self.external

    def sync_external(self):
        """Other launcher windows and CLI runs own their own cancellation pipes."""
        run = {} if self.active else monitor.current_run(monitor.ROOT)
        external = run.get("status") == "RUNNING" and bool(run.get("worker_pid"))
        if self.external != external:
            self.external = external
            self.problem = ""
            self.changed.emit()

    def start(self, refresh_only=False):
        self.sync_external()
        if self.busy:
            return
        self.problem = ""
        if not PYTHON.is_file():
            self.problem = f"找不到本地文件    {PYTHON}"
            self.note.emit(self.problem)
            self.changed.emit()
            return
        self.run_id = uuid4().hex
        proc = self.process = C.QProcess(self)
        proc.setWorkingDirectory(str(BASE))
        proc.finished.connect(self._finished)
        proc.errorOccurred.connect(self._error)
        self.note.emit("正在更新星铁培养信息" if refresh_only else "正在启动星铁每日任务")
        proc.start(str(PYTHON), arguments(self.run_id, refresh_only))
        self.changed.emit()

    def stop(self):
        if self.active and not self.stopping:
            self.stopping = True
            self.process.closeWriteChannel()
            self.changed.emit()

    def _error(self, error):
        if error == C.QProcess.FailedToStart:
            self.problem = "无法启动每日脚本    " + self.process.errorString()
            self._finished(-1)

    def _finished(self, code, *_):
        proc, self.process = self.process, None
        self.stopping = False
        run = monitor.load(monitor.ROOT / "run.json")
        if not self.problem and (
            run.get("run_id") != self.run_id or run.get("status") == "RUNNING"
        ):
            # A parser error, import error or refused second launch may precede the worker's first report.
            stderr = bytes(proc.readAllStandardError()).decode("utf8", "replace").strip()
            self.problem = (
                stderr.splitlines()[-1] if stderr else f"每日进程退出，未收到结束记录（{code}）"
            )
            for line in bytes(proc.readAllStandardOutput()).decode("utf8", "replace").splitlines():
                try:
                    self.problem = json.loads(line).get("error") or self.problem
                except (ValueError, AttributeError):
                    pass
        proc.deleteLater()
        self.note.emit("星铁  ·  " + (self.problem or monitor.progress_text(run)))
        self.changed.emit()


def stamp(value):
    return datetime.fromisoformat(value).astimezone().strftime("%m-%d %H:%M") if value else "—"


class Metric(W.QFrame):
    def __init__(self, title):
        super().__init__()
        self.setObjectName("box")
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 13)
        layout.setSpacing(5)
        layout.addWidget(label(title, "caption"))
        self.value = label()
        layout.addWidget(self.value)
        self.hint = label("", "metric")
        layout.addWidget(self.hint)

    def update_value(self, text, detail, color=LILAC):
        self.value.setText(text)
        self.value.setStyleSheet(f"font-size:21px;font-weight:bold;color:{color};")
        self.hint.setText(detail)


class StarRailMonitor(W.QDialog):
    """Keep controls available while the game has the foreground. Refresh without taking focus."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.job = owner, owner.daily_job
        self.setWindowTitle("星铁  ·  任务监控")
        self.setWindowIcon(icon("monitor", LILAC, 32))
        self.setMinimumSize(740, 540)
        screen = W.QApplication.primaryScreen().availableGeometry()
        self.resize(min(840, screen.width() - 48), min(785, screen.height() - 90))
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(13)
        title = W.QHBoxLayout()
        title.addWidget(label("星铁  ·  任务监控", "heading"))
        title.addSpacing(6)
        self.day = label("", "muted")
        title.addWidget(self.day)
        title.addStretch()
        self.refresh_build = button("  更新培养", "reload", tip=BUILD_TIP)
        self.refresh_build.clicked.connect(lambda: owner.start_daily(True))
        self.start = button("  一键每日", "play", "primary", DAILY_TIP)
        self.start.clicked.connect(lambda: owner.start_daily(False))
        self.stop = button(
            "  停止任务", "stop", "stop", "停止后续输入，等待本轮清理。已提交的动作无法撤回。"
        )
        self.stop.clicked.connect(self.job.stop)
        for btn in (self.refresh_build, self.start, self.stop):
            title.addWidget(btn)
        layout.addLayout(title)
        status = W.QHBoxLayout()
        self.progress = label()
        self.progress.setWordWrap(True)
        self.progress.setMinimumWidth(0)
        self.updated = label("", "muted")
        status.addWidget(self.progress, 1)
        status.addWidget(self.updated)
        layout.addLayout(status)
        metrics = W.QHBoxLayout()
        metrics.setSpacing(12)
        self.activity, self.reward, self.honor = [
            Metric(t) for t in ("每日实训", "活跃度奖励", "无名勋礼")
        ]
        for tile in (self.activity, self.reward, self.honor):
            metrics.addWidget(tile, 1)
        layout.addLayout(metrics)
        history = W.QFrame()
        history.setObjectName("box")
        grid = W.QGridLayout(history)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setVerticalSpacing(5)
        grid.addWidget(label("过去七天", "metric"), 0, 0)
        reset = label("按国服 04:00 刷新  ·  不含今天", "muted")
        reset.setAlignment(Qt.AlignRight)
        grid.addWidget(reset, 0, 1, 1, 6)
        self.cells = []
        for i in range(7):
            date, state = label("", "caption"), label()
            for j, item in enumerate((date, state), 1):
                item.setAlignment(Qt.AlignCenter)
                grid.addWidget(item, j, i)
            grid.setColumnStretch(i, 1)
            self.cells.append((date, state))
        layout.addWidget(history)
        sub = W.QHBoxLayout()
        self.tabs = W.QButtonGroup(self)
        for i, title in enumerate(("执行明细", "培养档案", "策略历史")):
            tab = button(title, kind="filter")
            tab.setCheckable(True)
            self.tabs.addButton(tab, i)
            sub.addWidget(tab)
            tab.setChecked(not i)
        self.tabs.buttonClicked.connect(self.refresh)
        sub.addStretch()
        self.target = label("", "metric")
        sub.addWidget(self.target)
        layout.addLayout(sub)
        self.body = W.QTextBrowser()
        self.body.setOpenLinks(False)
        self.body.setStyleSheet(
            "QTextBrowser{background:#161a28;border:1px solid #272d40;"
            "border-radius:12px;padding:9px 13px;color:#dce3f8;}"
        )
        layout.addWidget(self.body, 1)
        self.plan = label("", "muted")
        self.plan.setWordWrap(True)
        layout.addWidget(self.plan)
        self.last_text = None
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start(1000)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        job = self.job
        self.stop.setVisible(job.active)
        self.stop.setEnabled(not job.stopping)
        self.stop.setText("  正在停止" if job.stopping else "  停止任务")
        self.start.setVisible(not job.active)
        self.start.setEnabled(self.owner.can_start_daily())
        self.refresh_build.setEnabled(self.owner.can_start_daily())
        try:
            self.render(monitor.dashboard(), monitor.load(monitor.STRATEGY))
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            self.progress.setText("无法读取完整记录，请检查本地状态文件")
            self.body.clear()
            self.last_text = None

    def render(self, view, strategy):
        run, today, daily, build = (view[k] for k in ("run", "today", "daily", "build"))
        job = self.job
        self.day.setText("游戏日  " + view["game_day"])
        message = monitor.progress_text(run)
        color = {"COMPLETE": MINT, "RUNNING": LILAC}.get(run.get("status"), AMBER if run else MUTED)
        if run and run.get("game_day") != view["game_day"]:
            message, color = "上次运行    " + message, MUTED
        if job.stopping:
            message, color = "已请求停止，等待当前操作结束并清理游戏实例", AMBER
        elif job.active and run.get("run_id") != job.run_id:
            message, color = "正在启动本地脚本…", LILAC
        elif job.problem:
            message, color = job.problem, AMBER
        elif job.external:
            message += "  ·  由其他窗口或脚本启动"
        self.progress.setText("●  " + message)
        self.progress.setStyleSheet(f"color:{color};font-weight:bold;")
        self.updated.setText("上次更新  " + stamp(run.get("updated_at")) if run else "")
        value = today.get("activity", "—")
        claimed = today.get("claimed", "—")
        self.activity.update_value(
            f"{value} / 500",
            "今日已完成"
            if today.get("complete")
            else "待完成"
            if "activity" in today
            else "尚未核实",
            MINT if today.get("complete") else LILAC,
        )
        self.reward.update_value(
            f"{claimed} / 5 档",
            "已全部领取" if claimed == 5 else "已核实领取" if "claimed" in today else "尚未核实",
            MINT if claimed == 5 else LILAC,
        )
        honor = today.get("honor", "待核对")
        level = daily.get("honor", {}).get("level")
        self.honor.update_value(
            honor,
            f"等级 {level}  ·  任务与奖励" if level else "任务与奖励",
            MINT if honor == "已核对" else LILAC,
        )
        for (date, state), (day, item) in zip(self.cells, view["previous"]):
            date.setText(day[5:].replace("-", "/"))
            ok = item.get("complete")
            state.setText(
                "已完成"
                if ok
                else "未完成"
                if "activity" in item
                else "未核实"
                if item
                else "无记录"
            )
            state.setStyleSheet(
                "font-weight:bold;color:" + (MINT if ok else AMBER if item else MUTED)
            )
            tip = (
                (
                    f"实训 {item['activity']} / 500    奖励 {item['claimed']} / 5    勋礼 {item['honor']}"
                    + ("    专项联测" if item.get("trial") else "")
                )
                if "activity" in item
                else "没有实训观测"
            )
            tip = "\n".join([tip, *history_lines(item)])
            state.setToolTip(tip)
            date.setToolTip(tip)
        target = view["target"] or "待核实"
        freshness = (
            ("待更新" if view["stale"] else "已更新") + "  " + stamp(build.get("build_verified_at"))
        )
        self.target.setText(f"目标  {target}    ·    {freshness}")
        if run.get("selection", {}).get("source"):
            self.plan.setText("本轮    " + run["selection"]["reason"] + "    ·    详情见策略历史")
        elif not strategy:
            self.plan.setText("未读取到培养策略，请检查 strategies/starrail.json")
        elif view["target"] and target != strategy.get("target"):
            self.plan.setText("培养目标与策略不符，需外部 Agent 更新方案。当前策略不会用于新角色。")
        else:
            self.plan.setText(
                f"策略  {strategy['stage']}  {strategy['difficulty']}    ·    只锁完美胚子    ·    "
                "未知类型待复核    ·    随每日任务更新培养"
            )
        self.plan.setToolTip(
            f"策略版本  {strategy.get('revision', '—')}    上次运行  {run.get('revision', '—')}"
        )
        if self.tabs.checkedId() == 2:
            lines = []
            for day, item in [(view["game_day"], today), *reversed(view["previous"])]:
                lines.extend([day, *(history_lines(item) or ["暂无策略记录"])])
        elif self.tabs.checkedId() == 1:
            lines = monitor.build_lines(view)
        else:
            lines = monitor.daily_lines(daily)
            if daily and (daily.get("run_id") != run.get("run_id") or run.get("mode") == "build"):
                lines.insert(0, "上次每日记录    " + stamp(daily.get("updated_at")))
        if self.last_text != (self.tabs.checkedId(), lines):
            scroll = self.body.verticalScrollBar()
            pos = (
                scroll.value()
                if self.last_text and self.last_text[0] == self.tabs.checkedId()
                else 0
            )
            self.last_text = (self.tabs.checkedId(), lines)
            self.body.setHtml("".join(self._line(line) for line in lines))
            scroll.setValue(pos)

    @staticmethod
    def _line(line):
        first, _, more = escape(line).replace("    ", "&nbsp;&nbsp;&nbsp;&nbsp;").partition("\n")
        color = AMBER if line.startswith("待复核") else "#dce3f8"
        text = f'<span style="color:{color}">{first}</span>'
        if more:
            text += f'<br><span style="color:{MUTED}">{more}</span>'
        return '<p style="margin:2px 0 7px">' + text + "</p>"
