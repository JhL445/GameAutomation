"""Shared palette and widget helpers for the launcher."""

from PyQt5.QtCore import Qt, QSize
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import QComboBox, QLabel, QPushButton

from .art import icon

STYLE = """
QWidget {
    font-family: "Microsoft YaHei UI"; font-size: 13px;
    color: #eff2fc;
}
QDialog, QMainWindow, QWidget#root { background: #0e111b; }
QLabel { background: transparent; }
QLabel#brand { font-family: "Segoe UI"; font-size: 29px; font-weight: bold; color: #ffffff; }
QLabel#heading { font-size: 20px; font-weight: bold; }
QLabel#game { font-size: 15px; font-weight: bold; }
QLabel#small { font-family: "Segoe UI"; font-size: 13px; color: #96a0b9; }
QLabel#muted { color: #97a3bf; font-size: 12px; }
QLabel#metric { color: #d2dbf3; font-size: 13px; }
QLabel#tag { color: #bcc6ff; font-family: "Segoe UI"; font-weight: bold;
    font-size: 11px; letter-spacing: 2px; }
QLabel#caption { color: #8f9ab5; font-size: 12px; }
QLabel#mode { color: #bdc6dd; }
QFrame#box { background: #161a28; border: 1px solid #272d40; border-radius: 14px; }
QFrame#top { background: #1b2030; border-top-left-radius: 13px; border-top-right-radius: 13px; }
QFrame#row { border-top: 1px solid #262b3b; }
QFrame#row:hover { background: #1c2132; }
QPushButton {
    background: #1c2232; color: #dce3fc; border: 1px solid #30384e;
    padding: 0 13px; border-radius: 8px; font-weight: 500;
}
QPushButton:hover { background: #282f46; border-color: #455071; }
QPushButton:pressed { background: #313956; }
QPushButton#primary { background: #7167ee; border: none; color: white; font-weight: bold; }
QPushButton#primary:hover { background: #837af9; }
QPushButton#primary:pressed { background: #6256dc; }
QPushButton#quiet { background: transparent; border: 0; padding: 0 7px; color: #a9b4cb; }
QPushButton#quiet:hover { background: #2d354d; color: white; }
QPushButton#launch { background: #2c2b53; border: 1px solid #444174; color: #cbc7ff; font-weight: bold; }
QPushButton#launch:hover { background: #5247bb; color: white; }
QPushButton#stop { color: #ffa5b2; border: 1px solid #643644; background: #392432; }
QPushButton#stop:hover { background: #6a2b40; color: white; }
QPushButton#filter { background: transparent; color: #949fba; border: 0; font-size: 14px; }
QPushButton#filter:hover { background: #1d2133; }
QPushButton#filter:checked { background: #292944; color: #cfccff; font-weight: bold; }
QPushButton:disabled, QPushButton#launch:disabled { color: #69718b; background: #23283b; border: none; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border: 1px solid #938bff; }
QComboBox, QLineEdit, QSpinBox {
    border-radius: 7px; background: #141928; border: 1px solid #343b51;
    color: #dbe1f5; padding: 0 10px; min-height: 32px;
}
QComboBox { padding-right: 21px; }
QComboBox:hover { border: 1px solid #746fbb; }
QComboBox:disabled, QLineEdit:disabled { color: #8791ac; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: none; }
QComboBox QAbstractItemView, QListWidget, QPlainTextEdit {
    background: #1b2031; selection-background-color: #3c3972; color: #dfe6f8;
    outline: 0; border: 1px solid #363f55; padding: 4px;
}
QComboBox QAbstractItemView::item { min-height: 30px; padding: 1px 6px; }
QScrollArea, QScrollArea > QWidget > QWidget { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 7px; }
QScrollBar::handle:vertical { background: #363e58; min-height: 35px; border-radius: 3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { color: #edf1fc; background: #30364a; border: 1px solid #46506b; padding: 5px; }
QMessageBox { background-color: #151827; }
QMessageBox QPushButton { min-height: 32px; }
"""


def label(text="", kind=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(kind)
    return widget


def button(title, glyph="", kind="", tip=""):
    widget = QPushButton(title)
    widget.setObjectName(kind)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setFixedHeight(36)
    if glyph:
        widget.setIcon(icon(glyph, "#ffffff" if kind == "primary" else "#b8c2de"))
        widget.setIconSize(QSize(17, 17))
    if tip:
        widget.setToolTip(tip)
        widget.setAccessibleName(tip)
    widget.setAutoDefault(False)
    return widget


class Combo(QComboBox):
    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        icon("arrow", "#94a2bf", 15).paint(p, self.width() - 24, (self.height() - 15) // 2, 15, 15)
        p.end()


def display_options(combo, screens, selected):
    combo.blockSignals(True)
    combo.clear()
    combo.addItem("副屏", "secondary")
    combo.addItem("主屏", "primary")
    if len(screens) > 2 or selected.startswith("DISPLAY"):
        for s in screens:
            combo.addItem(s.device, s.device)
    if combo.findData(selected) < 0:
        combo.addItem(selected, selected)
    combo.setCurrentIndex(combo.findData(selected))
    combo.blockSignals(False)
