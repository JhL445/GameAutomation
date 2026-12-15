"""Start the profile-driven desktop launcher with python -m apps.launcher."""

import sys

from PyQt5.QtCore import Qt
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


if __name__ == "__main__":
    app = application()
    window = Launcher()
    window.show()
    sys.exit(app.exec_())
