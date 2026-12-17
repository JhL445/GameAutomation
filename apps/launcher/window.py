"""Profile-driven game library. Blocking OS calls stay off the GUI thread."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from threading import Event

from PyQt5 import QtCore as C, QtWidgets as W
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon

import version_manager
from ext_intf import LaunchError, Manager, load_profile, windows
from ext_intf.launch import profile_ids, save_profile
from .art import Banner, icon, rounded_icon
from .editor import MODES, ProfileDialog
from .starrail import DAILY_TIP, StarRailJob, StarRailMonitor
from .sweep import SweepJob, SweepPanel, lineup_selector
from .theme import Combo, button, display_options, label

STATES = {
    "NOT_RUNNING": ("未运行", "#929db7"),
    "ON_TARGET": ("运行中", "#53d9b1"),
    "WAITING_WINDOW": ("加载中", "#c0b8ff"),
    "MINIMIZED": ("已最小化", "#a2baff"),
    "WRONG_DISPLAY": ("屏幕不符", "#f2bd75"),
    "OFFSCREEN": ("窗口偏移", "#f2bd75"),
    "DISPLAY_MISSING": ("缺少屏幕", "#f2bd75"),
    "AMBIGUOUS_DISPLAY": ("请选择屏幕", "#f2bd75"),
    "STARTING": ("启动中", "#b1a8ff"),
    "STOPPING": ("关闭中", "#f5bd80"),
    "SCANNING": ("检测中", "#929db7"),
    "EXE_MISSING": ("路径无效", "#ff9ea5"),
}


def strip(parent, margin=0, gap=8):
    layout = W.QHBoxLayout(parent)
    layout.setContentsMargins(margin, 0, margin, 0)
    layout.setSpacing(gap)
    return layout


def columns(frame, entries):
    row = strip(frame, 22, 12)
    for item, width in zip(entries, (0, 114, 114, 126, 190)):
        if width:
            item.setFixedWidth(width)
        row.addWidget(item, 0 if width else 1)


def games_status(profiles):
    results = {}
    for game, p in profiles.items():
        try:
            info = Manager(p).status(include_window=True)
            if game in version_manager.ADAPTERS:
                info["version"] = version_manager.latest_check(game)
            if not info.get("pid") and not p.executable.is_file():
                info = dict(state="EXE_MISSING", message=str(p.executable))
            results[game] = info
        except Exception as exc:
            results[game] = dict(state="ERROR", message=str(exc))
    return results


def status_tip(snapshot, fallback):
    info = snapshot.get("window")
    if not info:
        pid = snapshot.get("pid")
        return (
            snapshot.get("message")
            or snapshot.get("window_error")
            or (f"PID {pid}   {snapshot.get('actual', '')}" if pid else fallback)
        )
    mode = {
        "fullscreen_like": "覆盖全屏（推断）",
        "windowed": "窗口化",
        "borderless_windowed": "无边框窗口",
        "maximized": "最大化",
    }.get(info["window_mode"], "未知")
    focus = "前台" if info["is_foreground"] else "后台"
    size = info["client_size"]
    geometry = (
        f"{info['monitor'] or '跨屏'}  ·  客户区 {size[0]} × {size[1]}" if size else "已最小化"
    )
    return (
        f"PID {info['pid']}  ·  {info['title']}\n{geometry}\n"
        f"{mode}  ·  {focus}  ·  {info['dpi']} DPI（{info['dpi_scale']:.0%}）"
    )


class GameRow(W.QFrame):
    def __init__(self, owner, profile):
        super().__init__()
        self.setObjectName("row")
        self.setAttribute(Qt.WA_Hover)
        self.setFixedHeight(82)
        self.owner = owner
        self.p = profile
        self.snapshot = {}
        self.busy = None
        self.title = profile.name or profile.game
        name = W.QWidget()
        header = strip(name, 0, 13)
        art = label()
        art.setFixedSize(46, 46)
        art.setPixmap(owner.game_icon(profile))
        header.addWidget(art)
        names = W.QVBoxLayout()
        names.setSpacing(2)
        names.setAlignment(Qt.AlignVCenter)
        for value, kind in [(self.title, "game"), (profile.subtitle or profile.game, "small")]:
            text = label(value, kind)
            text.setMinimumWidth(0)
            text.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
            names.addWidget(text)
        name.setToolTip(str(profile.executable))
        header.addLayout(names, 1)
        self.status = label()
        mode = label(MODES[profile.mode], "mode")
        mode.setToolTip(
            str(profile.launcher or profile.executable)
            if profile.mode != "steam"
            else f"Steam App ID  {profile.steam_app_id}"
        )
        self.display = Combo()
        self.display.setAccessibleName(f"{self.title} · 自动化屏幕")
        display_options(self.display, owner.screens, profile.monitor)
        self.display.currentIndexChanged.connect(self.change_screen)
        controls = W.QWidget()
        actions = strip(controls, 0, 8)
        self.action = button("启动")
        self.action.setFixedSize(98, 35)
        self.action.clicked.connect(self.clicked)
        self.edit = button("", "sliders", "quiet", f"编辑 {self.title} 配置")
        self.edit.setFixedWidth(36)
        self.edit.clicked.connect(lambda: owner.edit(self.p))
        actions.addStretch()
        actions.addWidget(self.action)
        self.details = button("", "monitor", "quiet", f"查看 {self.title} 任务监控")
        self.details.setAccessibleName(f"{self.title} 任务监控")
        self.details.setFixedWidth(32)
        self.details.clicked.connect(lambda: owner.game_details(self.p.game, self.title))
        actions.addWidget(self.details)
        actions.addWidget(self.edit)
        columns(self, [name, self.status, mode, self.display, controls])
        self.update_state(dict(state="SCANNING"))

    def change_screen(self):
        p = replace(self.p, monitor=self.display.currentData(), unity_monitor="auto")
        try:
            save_profile(p)
        except (OSError, ValueError, LaunchError) as exc:
            display_options(self.display, self.owner.screens, self.p.monitor)
            W.QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.p = p
        self.owner.note(f"{self.title}  ·  已保存自动化屏幕：{self.display.currentText()}")
        self.owner.scan()

    def clicked(self):
        if self.owner.sweep.busy or (self.p.game == "starrail" and self.owner.daily_job.busy):
            return
        if self.busy:
            self.owner.cancel(self.p.game)
            return
        pid = self.snapshot.get("pid")
        if pid:
            box = W.QMessageBox(self)
            box.setWindowTitle("关闭游戏")
            box.setTextFormat(Qt.PlainText)
            box.setText(f"直接结束《{self.title}》？")
            box.setInformativeText(
                f"将终止 {self.p.executable.name}（PID {pid}）。未保存的进度可能丢失。"
            )
            stop = box.addButton("结束游戏", W.QMessageBox.DestructiveRole)
            cancel = box.addButton("取消", W.QMessageBox.RejectRole)
            box.setDefaultButton(cancel)
            box.exec_()
            if box.clickedButton() is not stop:
                return
        self.owner.run(self, pid)

    def update_state(self, snapshot):
        self.snapshot = snapshot
        state, pid = self.busy or snapshot["state"], snapshot.get("pid")
        caption, color = STATES.get(state, ("检查失败", "#ff9ea5"))
        if state == "WRONG_DISPLAY" and any(
            d.primary and d.device == snapshot.get("actual") for d in self.owner.screens
        ):
            caption, color = "主屏运行", STATES["ON_TARGET"][1]
        self.status.setText("●  " + caption)
        self.status.setStyleSheet(f"color:{color}; font-size:13px;")
        tip = status_tip(snapshot, caption)
        version = snapshot.get("version") or {}
        if version.get("message"):
            try:
                stamp = (
                    datetime.fromisoformat(version["checked_at"])
                    .astimezone()
                    .strftime("%Y-%m-%d %H:%M")
                )
            except (KeyError, TypeError, ValueError):
                stamp = ""
            tip += f"\n上次检查    {version['message']}    {stamp}"
        self.status.setToolTip(tip)
        daily = self.owner.sweep.busy or (self.p.game == "starrail" and self.owner.daily_job.busy)
        self.edit.setEnabled(not self.busy and not daily)
        self.display.setEnabled(not self.busy and not daily)
        self.display.setToolTip("仅用于自动化任务。手动启动游戏使用主屏")
        if state == "STARTING":
            title, glyph, kind = "停止等待", "", "quiet"
        elif pid:
            title, glyph, kind = "关闭", "stop", "stop"
        else:
            title, glyph, kind = "主屏启动", "play", "launch"
        self.action.setEnabled(
            bool(pid or state == "NOT_RUNNING" or state == "STARTING")
            and state != "STOPPING"
            and not daily
        )
        self.action.setText(" " + title if glyph else title)
        self.action.setAccessibleName(f"{title} {self.title}")
        self.action.setToolTip(
            "只停止等待，不结束游戏"
            if self.busy == "STARTING"
            else (self.status.toolTip() if not self.action.isEnabled() else f"{title} {self.title}")
        )
        if self.action.objectName() != kind:
            self.action.setObjectName(kind)
            self.action.setIcon(
                icon(glyph, "#ff9aa8" if pid else "#c2bbff", 14) if glyph else QIcon()
            )
            self.action.setIconSize(C.QSize(14, 14) if glyph else C.QSize(0, 0))
            self.action.style().unpolish(self.action)
            self.action.style().polish(self.action)


class Launcher(W.QMainWindow):
    completed = C.pyqtSignal(str, object)
    scanned = C.pyqtSignal(int, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("GameAutomation   ·   游戏启动器")
        self.setWindowIcon(icon("mark", "#9388ff", 48))
        self.setMinimumSize(868, 560)
        screen = W.QApplication.primaryScreen().availableGeometry()
        self.resize(min(1030, screen.width() - 40), min(807, screen.height() - 72))
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="launcher")
        self.jobs, self.rows, self.messages = {}, {}, []
        self.daily_job = StarRailJob(self)
        self.sweep = SweepJob(self)
        self.sweep.changed.connect(self.daily_changed)
        self.sweep.note.connect(self.note)
        self.close_after_sweep = False
        self.monitors = {}
        self.daily_view = None
        self.close_after_daily = False
        self.daily_job.changed.connect(self.daily_changed)
        self.daily_job.note.connect(self.note)
        self.icons = {}
        self.icon_provider = W.QFileIconProvider()
        self.generation, self.scanning, self.exiting = 0, False, False
        self.completed.connect(self.on_result)
        self.scanned.connect(self.on_scan)
        root = W.QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        main = W.QVBoxLayout(root)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        hero = Banner()
        hero.setFixedHeight(140)
        main.addWidget(hero)
        intro = W.QVBoxLayout(hero)
        intro.setContentsMargins(31, 18, 29, 20)
        intro.setSpacing(6)
        brand = W.QHBoxLayout()
        brand.setSpacing(10)
        mark = label()
        mark.setPixmap(icon("mark", "#a79fff", 39).pixmap(39, 39))
        brand.addWidget(mark)
        brand.addWidget(label("GameAutomation", "brand"))
        brand.addSpacing(4)
        brand.addWidget(label("LAUNCHER", "tag"))
        brand.addStretch()
        self.sweep_button = button("  DEMO  一键扫荡", "play", "primary")
        self.sweep_button.setFixedSize(184, 42)
        self.sweep_button.clicked.connect(self.toggle_sweep)
        brand.addWidget(self.sweep_button)
        intro.addLayout(brand)
        metrics = W.QHBoxLayout()
        metrics.setSpacing(9)
        monitor = label()
        monitor.setPixmap(icon("monitor", "#adbbff", 17).pixmap(17, 17))
        metrics.addWidget(monitor)
        self.screen_info = label("", "metric")
        metrics.addWidget(self.screen_info)
        metrics.addStretch()
        self.sweep_lineup = lineup_selector(self.sweep)
        metrics.addWidget(self.sweep_lineup, 0, Qt.AlignVCenter)
        intro.addLayout(metrics)

        body = W.QVBoxLayout()
        body.setContentsMargins(26, 0, 26, 0)
        body.setSpacing(0)
        main.addLayout(body, 1)
        toolbar = W.QHBoxLayout()
        toolbar.setSpacing(9)
        toolbar.addWidget(label("游戏库", "heading"))
        toolbar.addSpacing(9)
        self.filters = W.QButtonGroup(self)
        self.all = button("全部", kind="filter")
        self.active = button("运行中", kind="filter")
        for b in (self.all, self.active):
            b.setCheckable(True)
            self.filters.addButton(b)
            toolbar.addWidget(b)
        self.all.setChecked(True)
        self.active.toggled.connect(self.filter_rows)
        toolbar.addStretch()
        refresh = button("", "reload", "quiet", "刷新游戏和显示器")
        refresh.clicked.connect(self.reload)
        log = button("", "history", "quiet", "操作记录")
        log.clicked.connect(self.history)
        self.daily_button = button("  星铁每日", "play", "launch", DAILY_TIP)
        self.daily_button.clicked.connect(lambda: self.start_daily(False))
        daily = button("  任务监控", "monitor", "quiet", "查看星铁每日进度、过去七天与培养档案")
        daily.clicked.connect(self.starrail_details)
        add = self.add_button = button("  添加游戏", "add", "quiet")
        add.clicked.connect(lambda: self.edit())
        for b in (self.daily_button, daily, refresh, log, add):
            toolbar.addWidget(b)
        body.addSpacing(18)
        body.addLayout(toolbar)
        self.sweep_panel = SweepPanel()
        body.addSpacing(10)
        body.addWidget(self.sweep_panel)
        body.addSpacing(7)
        table = W.QFrame()
        table.setObjectName("box")
        grid = W.QVBoxLayout(table)
        grid.setContentsMargins(1, 1, 1, 8)
        grid.setSpacing(0)
        titles = W.QFrame()
        titles.setObjectName("top")
        titles.setFixedHeight(41)
        columns(
            titles,
            [
                label(t, "caption")
                for t in ("游戏名称", "运行状态", "启动方式", "自动化屏幕", "           操作")
            ],
        )
        grid.addWidget(titles)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = W.QWidget()
        self.listing = W.QVBoxLayout(content)
        self.listing.setContentsMargins(0, 0, 0, 0)
        self.listing.setSpacing(0)
        self.listing.setAlignment(Qt.AlignTop)
        self.listing.setSizeConstraint(W.QLayout.SetMinimumSize)
        scroll.setWidget(content)
        grid.addWidget(scroll)
        body.addWidget(table, 1)
        foot = W.QHBoxLayout()
        foot.setSpacing(7)
        note = label()
        note.setPixmap(icon("info", "#8998b7", 16).pixmap(16, 16))
        foot.addWidget(note)
        self.message = label("", "muted")
        self.message.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        foot.addWidget(self.message, 1)
        self.stamp = label("", "muted")
        foot.addWidget(self.stamp)
        body.addSpacing(12)
        body.addLayout(foot)
        body.addSpacing(13)
        self.reload()
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.scan)
        self.timer.start(3000)

    def game_icon(self, p):
        path = str(p.icon if p.icon and p.icon.is_file() else p.executable)
        if path not in self.icons:
            source = self.icon_provider.icon(C.QFileInfo(path))
            self.icons[path] = rounded_icon(source if not source.isNull() else self.windowIcon())
        return self.icons[path]

    def note(self, message):
        self.message.setText(message)
        self.message.setToolTip(message)
        self.messages.append(f"{datetime.now():%H:%M:%S}    {message}")
        self.messages = self.messages[-150:]

    def game_details(self, game, title):
        if game == "starrail":
            return self.starrail_details()
        from .monitor import GameMonitor

        if game not in self.monitors:
            self.monitors[game] = GameMonitor(self, game, title)
        self.monitors[game].showNormal()
        self.monitors[game].raise_()

    def starrail_details(self):
        if self.daily_view is None:
            self.daily_view = StarRailMonitor(self)
        self.daily_view.showNormal()
        self.daily_view.raise_()

    def toggle_sweep(self):
        if self.sweep.busy:
            self.sweep.stop()
            return
        self.daily_job.sync_external()
        if not self.jobs and not self.daily_job.busy:
            self.sweep.start()

    def can_start_daily(self):
        return (
            not self.sweep.busy
            and "starrail" in self.rows
            and "starrail" not in self.jobs
            and not self.daily_job.busy
        )

    def start_daily(self, refresh_only):
        if not self.can_start_daily():
            return
        self.starrail_details()
        self.daily_view.tabs.button(int(refresh_only)).setChecked(True)
        self.daily_job.start(refresh_only)

    def daily_changed(self):
        self.daily_button.setText("  任务执行中" if self.daily_job.busy else "  星铁每日")
        self.daily_button.setEnabled(self.can_start_daily())
        self.sweep_lineup.setEnabled(not self.sweep.busy)
        self.sweep_panel.render(self.sweep, self.sweep_button)
        available = not self.jobs and not self.daily_job.busy
        self.sweep_button.setEnabled(not self.sweep.stopping and (self.sweep.busy or available))
        self.add_button.setEnabled(not self.sweep.busy)
        for row in self.rows.values():
            row.update_state(row.snapshot)
        if self.close_after_sweep and not self.sweep.busy:
            self.close()
            return
        if self.daily_view and self.daily_view.isVisible():
            self.daily_view.refresh()
        if self.close_after_daily and not self.daily_job.active:
            self.close()

    def history(self):
        dialog = W.QDialog(self)
        dialog.setWindowTitle("本次操作记录")
        dialog.resize(630, 390)
        layout = W.QVBoxLayout(dialog)
        log = W.QPlainTextEdit()
        log.setReadOnly(True)
        log.setPlainText("\n\n".join(reversed(self.messages)))
        layout.addWidget(log)
        dialog.exec_()

    def edit(self, p=None):
        if ProfileDialog(self, self.screens, p).exec_():
            self.reload()
            self.all.setChecked(True)
            self.note("游戏配置已保存")

    def reload(self):
        self.generation += 1
        self.screens = windows.displays()
        info = []
        for d in self.screens:
            x, y, r, b = d.bounds
            info.append(f"{'主屏' if d.primary else '副屏'}   {r - x} × {b - y}")
        self.screen_info.setText("      /      ".join(info) or "找不到显示器")
        profiles, errors = [], []
        for game_id in profile_ids():
            try:
                profiles.append(load_profile(game_id))
            except (OSError, LaunchError) as exc:
                errors.append(f"{game_id}.yaml  {exc}")
        while self.listing.count():
            old = self.listing.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.rows.clear()
        for p in sorted(profiles, key=lambda item: (item.order, item.game)):
            row = GameRow(self, p)
            self.rows[p.game] = row
            if p.game in self.jobs:
                row.busy = self.jobs[p.game][1]
                row.update_state({})
            self.listing.addWidget(row)
        self.empty = label("", "muted")
        self.empty.setFixedHeight(140)
        self.empty.setAlignment(Qt.AlignCenter)
        self.listing.addWidget(self.empty)
        self.filter_rows()
        self.note(f"已加载 {len(profiles)} 款游戏，显示器偏好按游戏保存。")
        for err in errors:
            self.note(err)
        self.daily_changed()
        self.scan()

    def filter_rows(self):
        count = 0
        for row in self.rows.values():
            running = bool(row.snapshot.get("pid") or row.busy)
            count += int(running)
            row.setVisible(not self.active.isChecked() or running)
        self.all.setText(f"全部  {len(self.rows)}")
        self.active.setText(f"运行中  {count}")
        self.empty.setText("目前没有游戏运行" if self.rows else "点击「添加游戏」创建第一个配置")
        self.empty.setVisible(not self.rows or (self.active.isChecked() and not count))

    def scan(self):
        if self.scanning or self.exiting:
            return
        self.daily_job.sync_external()
        self.scanning = True
        version = self.generation
        future = self.pool.submit(
            games_status, {k: row.p for k, row in self.rows.items() if not row.busy}
        )
        future.add_done_callback(
            lambda f: self.scanned.emit(version, f.result()) if not self.exiting else None
        )

    def on_scan(self, version, data):
        self.scanning = False
        if version != self.generation:
            self.scan()
            return
        for key, info in data.items():
            if not self.rows[key].busy:
                self.rows[key].update_state(info)
        self.stamp.setText(f"状态更新   {datetime.now():%H:%M:%S}")
        self.filter_rows()

    def run(self, row, pid):
        game = row.p.game
        if game == "starrail":
            self.daily_job.sync_external()
        if self.sweep.busy or game in self.jobs or (game == "starrail" and self.daily_job.busy):
            return
        manager, cancel = Manager.for_display(row.p), Event()
        row.busy = "STOPPING" if pid else "STARTING"
        self.jobs[game] = cancel, row.busy
        self.daily_changed()
        row.update_state(row.snapshot)
        self.filter_rows()
        if pid:
            self.note(f"正在结束 {row.title}…")
            future = self.pool.submit(manager.close, expected_pid=pid)
        else:
            hint = (
                "正在等待游戏窗口"
                if row.p.mode == "direct"
                else "如出现官方启动器，请点「开始游戏」。正在等待游戏窗口"
            )
            if game == "zzz" and row.p.mode == "steam":
                hint = "正在核对绝区零启动器并等待游戏窗口"
            if game in version_manager.ADAPTERS:
                hint = "正在检查版本并等待游戏窗口"
            self.note(f"{row.title}  ·  {hint}…")
            future = self.pool.submit(manager.launch, cancel=cancel)

        def done(f):
            try:
                result = f.result()
            except Exception as exc:
                result = dict(state="ERROR", message=str(exc))
            if not self.exiting:
                self.completed.emit(game, result)

        future.add_done_callback(done)

    def cancel(self, key):
        self.jobs[key][0].set()

    def on_result(self, key, result):
        self.generation += 1
        self.jobs.pop(key, None)
        state = result["state"]
        row = self.rows.get(key)
        if row:
            row.busy = None
            row.update_state(result if state == "ON_TARGET" else dict(state="SCANNING"))
        self.daily_changed()
        text = {
            "ON_TARGET": f"游戏已运行  ·  {result.get('actual')}  ·  PID {result.get('pid')}",
            "CLOSED": "游戏进程已关闭",
            "NOT_RUNNING": "游戏已经退出",
            "WRONG_DISPLAY": "游戏仍在其他屏幕，请检查全屏模式或权限。",
            "WAIT_CANCELLED": "已停止等待，启动器和游戏保持原状。",
            "MINIMIZED": "窗口已最小化",
            "TIMEOUT": "等待超时，请检查启动器或游戏窗口。",
            "OFFSCREEN": "无法确定窗口所在的屏幕",
        }.get(state, result.get("message", state))
        if result.get("version"):
            text += "  ·  " + result["version"]["message"]
        self.note(f"{row.title if row else key}  ·  {text}")
        self.scan()

    def closeEvent(self, event):
        if self.sweep.process:
            self.close_after_sweep = True
            self.sweep.stop()
            event.ignore()
            return
        if self.daily_job.active:
            self.close_after_daily = True
            self.daily_job.stop()
            self.note("正在停止星铁任务，清理完成后退出启动器。")
            event.ignore()
            return
        self.exiting = True
        self.timer.stop()
        for cancel, _ in self.jobs.values():
            cancel.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        event.accept()
