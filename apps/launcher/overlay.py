"""Presentation only. The overlay receives compact metadata, never pixels or controls."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from PyQt5 import QtCore as C
from PyQt5 import QtGui as G
from PyQt5 import QtWidgets as W
from PyQt5.QtCore import Qt

from apps.sweep import GAMES

PALETTE = {"ROI": "#55e0ff", "OCR": "#ffce70", "UI": "#81f4b4", "ACT": "#d7b0ff"}
SCENES = {
    "UNKNOWN": "等待画面",
    "RANDOM_3": "随机三卡",
    "FIXED_4": "四波预设",
    "LOADING": "加载中",
    "WORLD": "大世界",
    "ENTRY": "进入游戏",
    "genshin": "进入游戏",
    "wuthering": "进入游戏",
    "DAILY_TRAINING": "每日实训",
    "BUILD_PLAN": "培养计划",
    "CHARACTER": "角色面板",
    "EQUIPPED_RELIC": "已装备遗器",
    "NAMELESS_HONOR": "无名勋礼",
    "BATTLE_RESULT": "战斗结算",
    "DAILY": "每日任务",
    "DAILY_200": "每日任务",
    "DAILY_300": "每日任务",
    "DAILY_FULL": "每日任务",
    "DAILY_START": "每日任务",
    "DAILY_REWARD": "活跃奖励",
    "TEAM": "队伍核对",
    "STAGE": "关卡信息",
    "TRAINING": "训练入口",
    "MATERIAL": "基础材料",
    "EXP_4": "调查专项 · 四波",
    "YIXUAN_TEAM": "三人配队",
    "FIGHT": "战斗",
    "START": "准备战斗",
    "CLEAR": "通关",
    "DONE": "活跃奖励",
    "MATERIAL_CLEAR": "材料结算",
    "DISC_DAILY": "每日活跃",
    "DISC_TRAINING": "训练计划",
    "DISC_LIST": "区域巡防",
    "DISC_TRANSFER": "传送确认",
    "DISC_STAGE": "扈从与私兵",
    "DISC_TEAM": "编队复核",
    "DISC_CHARGED": "充能就绪",
    "DISC_RESULT": "巡防结算",
    "DISC_DETAIL": "驱动盘筛选",
    "DOUBLE": "双倍领取",
    "YIXUAN": "仪玄",
    "LUCIA": "卢西娅",
    "FUFU": "橘福福",
    "REWARD": "奖励",
    "BALANCE": "体力余额",
}
DARK = G.QColor(11, 19, 35, 222)


def text(p, rect, value, size, color, *, bold=False, align=Qt.AlignCenter):
    font = G.QFont("Microsoft YaHei UI")
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(G.QColor(color))
    p.drawText(rect, align, p.fontMetrics().elidedText(str(value), Qt.ElideRight, rect.width()))


def tag(p, rect, color):
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(C.QRectF(rect), 6, 6)


def draw_region(p, item, labels):
    kind, x, y, r, b = item
    color = G.QColor(PALETTE[kind])
    # Thin corner strokes keep the glyphs and counters readable.
    if kind == "ACT":
        cx, cy = (x + r) // 2, (y + b) // 2
        p.setPen(G.QPen(color, 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(C.QPoint(cx, cy), 16, 16)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(C.QPoint(cx, cy), 3, 3)
        if r - x < 26 and b - y < 26:
            return
    span = max(3, min(15, (r - x) // 3, (b - y) // 3))
    p.setBrush(Qt.NoBrush)
    halo = G.QColor(color)
    halo.setAlpha(90)
    p.setPen(G.QPen(halo, 1))
    p.drawRect(x, y, r - x, b - y)
    for pen in (G.QPen(G.QColor(8, 15, 26, 170), 4), G.QPen(color, 2)):
        p.setPen(pen)
        for u, v, dx, dy in (
            (x, y, 1, 1),
            (r, y, -1, 1),
            (x, b, 1, -1),
            (r, b, -1, -1),
        ):
            p.drawLine(u, v, u + dx * span, v)
            p.drawLine(u, v, u, v + dy * span)
    badge = C.QRect(min(x, 1870), y - 24 if y >= 26 else b + 4, 44, 20)
    if badge.bottom() >= 1080 or any(badge.intersects(z) for z in labels):
        return
    labels.append(badge)
    tag(p, badge, DARK)
    text(p, badge, kind, 12, color, bold=True)


def paint_demo(p, view, *, ack=None):
    """All regions are in original 1920×1080 client coordinates."""
    p.setRenderHint(G.QPainter.Antialiasing)
    regions = view["boxes"]
    # Prefer the top centre. Leave observed UI clear when a dialog is centered.
    header = C.QRect(746, 15, 428, 62)
    if any(C.QRect(x, y, r - x, b - y).intersects(header) for _, x, y, r, b in regions):
        header.moveTop(997)
    labels = [header]
    for item in regions:
        draw_region(p, item, labels)
    if ack and ack.get("target"):
        draw_region(p, ack["target"], labels)
    p.save()
    p.translate(header.topLeft())
    tag(p, C.QRect(0, 0, 428, 62), DARK)
    order = view.get("order", tuple(GAMES))
    i = order.index(view["game"])
    count = len(order)
    for j in range(count):
        start = 404 * j // count
        p.fillRect(
            14 + start,
            54,
            404 * (j + 1) // count - start - 5,
            3,
            G.QColor("#63e8bf" if j < i else "#55e0ff" if j == i else "#39465d"),
        )
    tag(p, C.QRect(13, 9, 78, 37), G.QColor(36, 60, 78, 235))
    text(p, C.QRect(13, 9, 78, 37), f"{i + 1:02} / {count:02}", 15, "#90eaff", bold=True)
    left = Qt.AlignLeft | Qt.AlignVCenter
    text(
        p,
        C.QRect(104, 6, 210, 19),
        "LOCAL AGENT    /    " + GAMES[view["game"]],
        12,
        "#98b9d2",
        bold=True,
        align=left,
    )
    scene = view["scene"]
    text(
        p,
        C.QRect(104, 23, 209, 26),
        "  ·  ".join(
            filter(None, (SCENES.get(scene, scene.replace("_", " ")), view.get("metric")))
        ),
        16,
        "#f1f8ff",
        bold=True,
        align=left,
    )
    if ack:
        op = ack.get("operation", "")
        value = (
            "CLICK" if ack.get("target") else op.upper().removeprefix("FIELD_").removeprefix("ZZZ_")
        )
        text(p, C.QRect(310, 11, 105, 32), value, 13, PALETTE["ACT"], bold=True)
    else:
        text(p, C.QRect(322, 7, 91, 20), "●  TRACE", 12, "#63e8bf", bold=True)
        text(p, C.QRect(315, 25, 105, 21), f"F {view['frame']:04d}", 13, "#d4dfef")
    p.restore()


def matches_window(v):
    """Reject lost focus, a replaced process, or changed geometry even between frames."""
    user = ctypes.windll.user32
    hwnd = wintypes.HWND(v["hwnd"])
    user.GetForegroundWindow.restype = wintypes.HWND
    if user.GetForegroundWindow() != hwnd.value:
        return False
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    origin = wintypes.POINT()
    size = wintypes.RECT()
    if (
        pid.value != v["pid"]
        or not user.GetClientRect(hwnd, ctypes.byref(size))
        or not user.ClientToScreen(hwnd, ctypes.byref(origin))
    ):
        return False
    x, y = origin.x, origin.y
    return [x, y, x + size.right, y + size.bottom] == v["rect"]


def target_screen(view):
    x, y, r, b = view["rect"]
    size = (r - x, b - y)
    if size not in ((1920, 1080), (3840, 2160)):
        return None
    for screen in W.QApplication.screens():
        g = screen.geometry()
        scale = screen.devicePixelRatio()
        if (
            screen.name().split(chr(92))[-1] == view["monitor"]
            and (g.x(), g.y()) == (x, y)
            # At 175% DPI a logical Qt extent can round by one physical pixel.
            and abs(g.width() * scale - size[0]) <= 1
            and abs(g.height() * scale - size[1]) <= 1
        ):
            return screen
    return None


class DemoOverlay(W.QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus
            | Qt.NoDropShadowWindowHint,
        )
        for attr in (
            Qt.WA_TranslucentBackground,
            Qt.WA_TransparentForMouseEvents,
            Qt.WA_ShowWithoutActivating,
        ):
            self.setAttribute(attr)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.view = self.ack = None
        self.dirty = False
        self.timer = C.QTimer(self)
        self.timer.setInterval(85)
        self.timer.timeout.connect(self.refresh)

    def reset(self):
        self.timer.stop()
        self.hide()
        self.ack = self.view = None

    def present(self, v):
        if not v.get("foreground") or v.get("game") not in GAMES:
            self.reset()
            return
        if self.view and any(self.view[k] != v[k] for k in ("game", "hwnd", "pid")):
            self.reset()
        if self.view and v["scene"] != self.view["scene"]:
            self.ack = None
        self.view = v
        if v.get("sent"):
            self.ack = v
        if not self.timer.isActive():
            self.timer.start()
            self.refresh(force=True)
        else:
            self.dirty = True

    def refresh(self, force=False):
        v = self.view
        now = time.perf_counter_ns()
        if not v or not 0 <= now - v["at"] < 1_600_000_000:
            self.reset()
            return
        screen = target_screen(v)
        if not screen or not matches_window(v):
            self.reset()
            return
        if self.ack and now - self.ack["at"] > 470_000_000:
            self.ack = None
            force = True
        if not self.isVisible():
            self.winId()
            self.windowHandle().setScreen(screen)
            self.setGeometry(screen.geometry())
            self.show()
            # Windows can deliver the primary-to-secondary DPI change after show().
            # Recheck on the next event-loop turn before rendering any boxes.
            C.QTimer.singleShot(0, self.realign)
        if self.geometry() != screen.geometry():
            self.setGeometry(screen.geometry())
            force = True
        if force or self.dirty:
            self.update()
            self.dirty = False

    def realign(self):
        if self.view:
            self.refresh(force=True)

    def paintEvent(self, event):
        if not self.view:
            return
        x, y, r, b = self.view["rect"]
        if (
            abs(self.width() * self.devicePixelRatioF() - (r - x)) <= 1
            and abs(self.height() * self.devicePixelRatioF() - (b - y)) <= 1
        ):
            p = G.QPainter(self)
            p.scale(self.width() / 1920, self.height() / 1080)
            paint_demo(p, self.view, ack=self.ack)
            p.end()
