"""Profile editor. Persist only after validation and an explicit save."""

from dataclasses import replace
from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ext_intf.launch import LaunchError, Profile, profile_path, save_profile
from .theme import Combo, button, display_options, label

MODES = {"direct": "直接启动", "steam": "Steam", "launcher": "官方启动器"}


class FileBox(QWidget):
    def __init__(self, path):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.text = QLineEdit(str(path or ""))
        self.text.setPlaceholderText("选择 .exe 文件")
        self.text.setCursorPosition(0)
        pick = button("", "folder", tip="浏览可执行文件")
        pick.setFixedWidth(44)
        pick.clicked.connect(self.browse)
        layout.addWidget(self.text)
        layout.addWidget(pick)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择程序", self.text.text(), "Windows 程序 (*.exe)"
        )
        if path:
            self.text.setText(str(Path(path)))

    def value(self):
        return Path(self.text.text().strip().strip('"'))


class ProfileDialog(QDialog):
    def __init__(self, parent, screens, profile=None):
        super().__init__(parent)
        self.original = profile
        p = profile or Profile("", Path(), "*", "secondary", "auto", 180, placement="window")
        title = "编辑游戏" if profile else "添加游戏"
        self.setWindowTitle(title)
        self.setMinimumWidth(545)
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 22)
        root.setSpacing(14)
        root.addWidget(label(title, "heading"))
        root.addWidget(label("主程序用于识别和关闭游戏，请选择实际运行的游戏 EXE。", "muted"))
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(20)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        root.addLayout(form)
        self.key = QLineEdit(p.game)
        self.key.setReadOnly(bool(profile))
        self.key.setPlaceholderText("唯一 ID，使用小写字母、数字和下划线")
        self.name = QLineEdit(p.name)
        self.subtitle = QLineEdit(p.subtitle)
        self.subtitle.setPlaceholderText("可选")
        self.game_file = FileBox(p.executable if profile else None)
        self.mode = Combo()
        for key, text in MODES.items():
            self.mode.addItem(text, key)
        self.mode.setCurrentIndex(self.mode.findData(p.mode))
        self.launcher = FileBox(p.launcher)
        self.steam = QLineEdit(str(p.steam_app_id or ""))
        self.monitor = Combo()
        display_options(self.monitor, screens, p.monitor)
        self.placement = Combo()
        self.placement.addItem("检测到游戏窗口后定位", "window")
        self.placement.addItem("Unity 启动参数（-monitor）", "unity")
        self.placement.setCurrentIndex(self.placement.findData(p.placement))
        self.window_class = QLineEdit(p.window_class)
        self.window_class.setPlaceholderText("自动识别请填 *")
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 600)
        self.timeout.setSuffix(" 秒")
        self.timeout.setValue(p.timeout_seconds)
        for text, field in [
            ("配置 ID", self.key),
            ("游戏名称", self.name),
            ("英文名称", self.subtitle),
            ("游戏主程序", self.game_file),
            ("启动方式", self.mode),
            ("启动器路径", self.launcher),
            ("Steam App ID", self.steam),
            ("目标显示器", self.monitor),
            ("定位方式", self.placement),
            ("窗口类名", self.window_class),
            ("等待时限", self.timeout),
        ]:
            form.addRow(text, field)

        def mode_changed():
            mode = self.mode.currentData()
            for widget, visible in (
                (self.steam, mode == "steam"),
                (self.launcher, mode == "launcher"),
            ):
                widget.setVisible(visible)
                form.labelForField(widget).setVisible(visible)
            if mode != "direct":
                self.placement.setCurrentIndex(0)
            self.placement.setEnabled(mode == "direct")

        self.mode.currentIndexChanged.connect(mode_changed)
        mode_changed()
        self.error = label()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #ffadbd")
        self.error.hide()
        root.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch()
        cancel, save = button("取消"), button("保存配置", kind="primary")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.save)
        row.addWidget(cancel)
        row.addWidget(save)
        root.addLayout(row)
        self.base = p

    def save(self):
        try:
            key = self.key.text().strip()
            path = profile_path(key)
            if not self.original and path.exists():
                raise ValueError("此配置 ID 已存在。")
            if not self.name.text().strip():
                raise ValueError("请输入游戏名称。")
            exe = self.game_file.value()
            if not exe.is_file():
                raise ValueError("找不到游戏主程序。")
            mode = self.mode.currentData()
            launcher = self.launcher.value() if mode == "launcher" else None
            if launcher and not launcher.is_file():
                raise ValueError("找不到官方启动器。")
            if mode == "steam" and not self.steam.text().strip().isascii():
                raise ValueError("请输入 Steam App ID。")
            steam_id = int(self.steam.text().strip() or "0") if mode == "steam" else None
            p = replace(
                self.base,
                game=key,
                name=self.name.text().strip(),
                subtitle=self.subtitle.text().strip(),
                executable=exe,
                mode=mode,
                monitor=self.monitor.currentData(),
                window_class=self.window_class.text().strip() or "*",
                placement=self.placement.currentData(),
                timeout_seconds=self.timeout.value(),
                launcher=launcher,
                steam_app_id=steam_id,
            )
            if p.monitor != self.base.monitor:
                p = replace(p, unity_monitor="auto")
            save_profile(p, create=self.original is None)
        except (LaunchError, ValueError, OSError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()
