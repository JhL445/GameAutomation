"""Start the profile-driven desktop launcher with python -m apps.launcher."""

import sys

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication

from .theme import STYLE
from .window import Launcher


def application():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setApplicationName("GameAutomation")
    return app


def position_for_demo(app, window):
    """Put the initial click and subsequent games on the same recorded display."""
    for screen in app.screens():
        if screen != app.primaryScreen() and screen.name().endswith("DISPLAY2"):
            area = screen.availableGeometry()
            window.resize(min(1030, area.width() - 40), min(870, area.height() - 72))
            window.move(area.center() - window.rect().center())
            return


if __name__ == "__main__":
    app = application()
    window = Launcher()
    # GameAutomation is the operator console. The profile selects the game and HUD display.
    window.move(app.primaryScreen().availableGeometry().center() - window.rect().center())
    if "--demo-screen" in sys.argv:
        position_for_demo(app, window)
        QTimer.singleShot(120, lambda: position_for_demo(app, window))
    window.show()
    sys.exit(app.exec_())
