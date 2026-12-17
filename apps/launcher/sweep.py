"""Qt queue controller. Only the worker process imports the live game adapters."""

import json

from PyQt5 import QtCore as C
from PyQt5 import QtWidgets as W

from apps.sweep import DEFAULT_LINEUP, DEMO_LINEUPS, GAMES, LABELS, PREFIX, ROOT, VISION

from .art import icon
from .overlay import DemoOverlay
from .theme import Combo, label

PYTHON = ROOT / ".venv-capture" / "Scripts" / "python.exe"
COMMAND = ["-B", "-X", "utf8", "-u", "-m", "scripts.daily_sweep", "--execute", "--demo"]


def lineup_selector(job):
    selector = Combo()
    selector.setAccessibleName("Demo 录制范围")
    selector.setToolTip("选择录制范围，再点击上方按钮启动。运行中不可切换。")
    for key, games in DEMO_LINEUPS.items():
        title = "  →  ".join(GAMES[g] for g in games)
        selector.addItem(title + ("  ·  单独录制" if len(games) == 1 else ""), key)
    selector.setCurrentIndex(selector.findData(job.lineup))
    selector.currentIndexChanged.connect(lambda: job.select(selector.currentData()))
    return selector


class SweepJob(C.QObject):
    changed = C.pyqtSignal()
    note = C.pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.stopping = False
        self.lineup = DEFAULT_LINEUP
        self.rows = {}
        self.overlay = DemoOverlay()

    @property
    def busy(self):
        return self.process is not None

    @property
    def games(self):
        return DEMO_LINEUPS[self.lineup]

    def select(self, lineup):
        if not self.busy and lineup in DEMO_LINEUPS and lineup != self.lineup:
            self.lineup = lineup
            self.rows = {}
            self.note.emit("已选择录制范围  ·  " + " → ".join(GAMES[g] for g in self.games))
            self.changed.emit()

    def start(self):
        if self.busy:
            return
        if not PYTHON.is_file():
            self.note.emit("缺少本地执行环境 .venv-capture")
            return
        self.rows = {g: {"status": "waiting", "message": "等待启动"} for g in self.games}
        self.note.emit("Demo 已启动  ·  在目标屏幕显示识别区域，采样保存在本机。请把键鼠留给游戏。")
        self.buffer = self.errors = b""
        self.complete = False
        self.warning = ""
        p = self.process = C.QProcess(self)
        p.setWorkingDirectory(str(ROOT))
        p.readyReadStandardOutput.connect(self.read)
        p.readyReadStandardError.connect(self.read_errors)
        p.errorOccurred.connect(self.on_error)
        p.finished.connect(self.finish)
        p.start(str(PYTHON), [*COMMAND, "--lineup", self.lineup])
        self.changed.emit()

    def stop(self):
        if self.process and not self.stopping:
            self.stopping = True
            self.overlay.reset()
            self.process.closeWriteChannel()
            self.note.emit("已请求停止，等待当前操作结束和游戏退出。")
            self.changed.emit()

    def on_error(self, kind):
        if kind == C.QProcess.FailedToStart:
            self.errors = self.process.errorString().encode()
            self.finish(-1)

    def read_errors(self):
        self.errors = (self.errors + bytes(self.process.readAllStandardError()))[-2048:]

    def read(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for raw in lines:
            if raw.startswith(VISION.encode()) and not self.stopping:
                try:
                    view = json.loads(raw[len(VISION) :])
                    if self.rows[view["game"]]["status"] == "running":
                        self.overlay.present(dict(view, order=self.games))
                except (KeyError, TypeError, ValueError):
                    self.overlay.reset()
                continue
            if not raw.startswith(PREFIX.encode()):
                continue
            try:
                event = json.loads(raw[len(PREFIX) :])
                if "warning" in event:
                    self.warning = event["warning"]
                    continue
                rows = event["games"]
                if tuple(rows) != self.games or any(
                    row["status"] not in LABELS or not isinstance(row["message"], str)
                    for row in rows.values()
                ):
                    continue
                for g in self.games:
                    if self.rows[g] != rows[g]:
                        self.note.emit(
                            f"{GAMES[g]}  ·  {LABELS[rows[g]['status']]}  ·  {rows[g]['message']}"
                        )
                if self.overlay.view and rows[self.overlay.view["game"]]["status"] != "running":
                    self.overlay.reset()
                self.rows = rows
                self.complete = event["finished"] is True
                self.changed.emit()
            except (ValueError, KeyError, TypeError, AttributeError):
                continue

    def finish(self, code):
        if not self.process:
            return
        self.read()
        self.read_errors()
        if code or not self.complete:
            error = self.errors.decode("utf8", "replace").strip().splitlines()
            message = "扫荡进程异常结束，请检查游戏窗口  ·  " + (error[-1] if error else str(code))
            for row in self.rows.values():
                if row["status"] in ("running", "waiting"):
                    row.update(
                        status="failed" if row["status"] == "running" else "cancelled",
                        message=message,
                    )
        else:
            message = "扫荡结束    " + "    ".join(
                f"{GAMES[g]} {LABELS[self.rows[g]['status']]}" for g in self.games
            )
        self.overlay.reset()
        if self.warning:
            message += "  ·  " + self.warning
        self.process.deleteLater()
        self.process = None
        self.stopping = False
        self.note.emit(message)
        self.changed.emit()


class SweepPanel(W.QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("box")
        box = W.QHBoxLayout(self)
        box.setContentsMargins(16, 10, 16, 10)
        self.cells = {}
        self.segments = {}
        for g in GAMES:
            cell = W.QWidget()
            col = W.QVBoxLayout(cell)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(3)
            header, detail = label(), label("", "muted")
            for item in (header, detail):
                item.setTextFormat(C.Qt.PlainText)
                item.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
                col.addWidget(item)
            segment = self.segments[g] = W.QFrame()
            segment.setFixedHeight(3)
            col.addSpacing(3)
            col.addWidget(segment)
            box.addWidget(cell, 1)
            self.cells[g] = cell, header, detail
        self.hide()

    def render(self, job, button):
        colors = {
            "done": "#62dfbd",
            "failed": "#ff9aa8",
            "blocked": "#ff9aa8",
            "review": "#f6c37e",
            "running": "#c6bfff",
        }
        caption = "DEMO  原神单录" if job.lineup == "genshin" else "DEMO  一键扫荡"
        if job.process:
            caption = "正在停止…" if job.stopping else "停止扫荡"
        button.setIcon(icon("stop" if job.busy else "play", "#ffffff"))
        button.setText("  " + caption)
        button.setAccessibleName(caption)
        button.setToolTip(
            "停止后不再启动下一款"
            if job.busy
            else "录制专用 · 点击立即开始，每日与体力计划将实际执行。在目标屏幕显示识别框，保留本地 trace，跳过已打开的游戏。"
        )
        for g, (cell, _, _) in self.cells.items():
            cell.setVisible(g in job.rows)
        self.setVisible(bool(job.rows))
        for i, (g, row) in enumerate(job.rows.items(), 1):
            _, head, detail = self.cells[g]
            status, msg = row["status"], row["message"]
            tint = colors.get(status, "#52607d" if status != "waiting" else "#2c344a")
            self.segments[g].setStyleSheet(f"background-color:{tint};border:none;border-radius:1px")
            head.setText(f"{i:02}    {GAMES[g]}   ·   {LABELS[status]}")
            head.setStyleSheet(f"font-weight:bold;color:{colors.get(status, '#adb9d1')}")
            detail.setText(
                detail.fontMetrics().elidedText(
                    msg, C.Qt.ElideRight, max(150, (self.width() - 68) // len(job.rows))
                )
            )
            detail.setToolTip(msg)
