"""Offline checks for the project register and its validation rules."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.lint_agents import lint


class AgentLintTest(TestCase):
    def test_repository(self):
        self.assertEqual(lint(), [])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        docs = self.root / "docs"
        docs.mkdir()
        (self.root / "AGENTS.md").write_text("[台账](docs/Components.md)", encoding="utf-8")
        (docs / "Ext-Intf.md").write_text(
            '<a id="acceptance"></a>\n'
            "| 编号 | 子模块 | 提供的能力 | 主要交付 |\n"
            "|---|---|---|---|\n"
            "| 03 | Visual Interface 图形采集 | 采集 | 单帧 |\n",
            encoding="utf-8",
        )
        self.header = (
            "| 编号 | 组件 | 阶段 | 责任边界 | 主要使用方 | 当前能力与验证 | 下一项验收 |\n"
            "|---|---|---|---|---|---|---|\n"
        )
        self.row = (
            "| 03 | Visual Interface | 阶段完成 | 采集 | 脚本 | "
            "[单帧](Ext-Intf.md#acceptance) | 文字定位 |\n"
        )

    def check_rows(self, rows):
        (self.root / "docs/Components.md").write_text(self.header + rows, encoding="utf-8")
        return "\n".join(lint(self.root))

    def test_can_reopen_an_accepted_component(self):
        self.assertEqual(self.check_rows(self.row), "")
        self.assertEqual(self.check_rows(self.row.replace("阶段完成", "迭代中")), "")

    def test_tracks_all_designed_components_once(self):
        self.assertIn("缺少 03", self.check_rows(""))
        self.assertIn("重复编号", self.check_rows(self.row * 2))
        self.assertIn("名称与设计不符", self.check_rows(self.row.replace(" Interface", "")))

    def test_requires_scope_evidence_and_next_check(self):
        for old, new, expected in (
            ("阶段完成", "永久冻结", "未知阶段"),
            ("采集", "", "责任边界"),
            ("脚本", "GU1", "找不到使用方"),
            ("[单帧](Ext-Intf.md#acceptance)", "口头确认", "验收依据"),
            ("文字定位", "", "下一项验收"),
            ("Ext-Intf.md", "missing.md", "本地链接失效"),
            ("#acceptance", "#unknown", "锚点"),
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.check_rows(self.row.replace(old, new)))
