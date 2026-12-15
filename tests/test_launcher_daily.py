"""Offscreen Qt tests. Replace the game worker with a child that only watches stdin."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

try:
    import PyQt5
except ImportError:
    PyQt5 = None


@skipUnless(PyQt5, "需要启动器 PyQt5 环境")
class LauncherTest(TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from apps.launcher.__main__ import application
        from PyQt5.QtWidgets import QApplication

        cls.app = QApplication.instance() or application()

    def setUp(self):
        from apps.launcher import window, starrail
        from apps.starrail import monitor

        self.ui = starrail
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        fake = root / "dummy"
        fake.touch()
        dashboard = monitor.dashboard
        for obj, key, value in (
            (monitor, "ROOT", root),
            (monitor, "dashboard", lambda: dashboard(root)),
            (window.windows, "displays", lambda: []),
            (
                window,
                "games_status",
                lambda profiles: {k: {"state": "NOT_RUNNING"} for k in profiles},
            ),
            (starrail, "PYTHON", Path(sys.executable)),
            (starrail, "RELIC", fake),
            (starrail, "GUIDE", fake),
        ):
            stub = patch.object(obj, key, value)
            stub.start()
            self.addCleanup(stub.stop)
        self.w = window.Launcher()
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.w.close()
        if self.w.daily_job.active:
            self.w.daily_job.process.waitForFinished(6000)
        self.app.processEvents()

    def test_version_hint_is_separate_from_game_state(self):
        row = self.w.rows["starrail"]
        row.update_state(
            dict(
                state="NOT_RUNNING",
                version=dict(
                    message="已是正式版本 4.7.0，可预下载 4.8.0",
                    checked_at="2026-12-15T07:21:38+00:00",
                ),
            )
        )
        self.assertIn("上次检查", row.status.toolTip())
        self.assertIn("可预下载 4.8.0", row.status.toolTip())
        self.assertTrue(row.action.isEnabled())

    def test_command_is_real_daily_not_a_trial(self):
        args = self.ui.arguments("abc", False)
        self.assertIn("apps.starrail.daily", args)
        self.assertIn("--launch-if-needed", args)
        self.assertIn("--execute", args)
        self.assertNotIn("--trial", args)
        self.assertNotIn("--strategy", args)
        self.assertNotIn("--record", args)
        self.assertNotIn("--refresh-build", args)
        self.assertIn("--refresh-build", self.ui.arguments("abc", True))
        strategy = self.ui.monitor.load(self.ui.monitor.STRATEGY)
        self.assertTrue(strategy["relic_rules"])
        self.assertNotIn("view", strategy)
        self.assertNotIn("keep_min", str(strategy))

    def test_strategy_history_renders_source_and_recovery_without_progress(self):
        self.w.starrail_details()
        self.app.processEvents()
        panel = self.w.daily_view
        panel.tabs.button(2).click()
        view = self.ui.monitor.dashboard()
        view["today"] = dict(
            runs=[
                dict(
                    source="history",
                    reason="复用策略",
                    result="STOPPED",
                    events=[dict(code="RELIC_BAG_FULL", message="请清理背包")],
                )
            ]
        )
        panel.render(view, {})
        text = panel.body.toPlainText()
        self.assertIn("成功历史", text)
        self.assertIn("请清理背包", text)
        self.assertFalse(self.w.daily_job.active)

    def test_start_once_and_stop_closes_pipe_and_releases_controls(self):
        stub = (
            "import threading,sys; from apps.starrail.daily import watch_launcher; "
            "e=threading.Event(); threading.Thread(target=watch_launcher,args=(e,),daemon=True).start(); "
            "print('waiting',flush=True); sys.exit(0 if e.wait(5) else 1)"
        )
        with patch.object(self.ui, "arguments", return_value=["-B", "-c", stub]) as args:
            self.w.daily_button.click()
            view = self.w.daily_view
            proc = self.w.daily_job.process
            self.assertTrue(proc.waitForReadyRead(5000), bytes(proc.readAllStandardError()))
            self.assertEqual(bytes(proc.readAllStandardOutput()).strip(), b"waiting")
            self.assertFalse(self.w.rows["starrail"].action.isEnabled())
            self.assertFalse(view.refresh_build.isEnabled())
            self.assertTrue(view.stop.isVisible())
            self.w.start_daily(False)
            self.w.daily_button.click()
            self.assertEqual(args.call_count, 1)
            view.stop.click()
            self.assertTrue(proc.waitForFinished(5000))
            self.assertEqual(proc.exitCode(), 0)
            self.assertFalse(self.w.daily_job.active)
            self.assertTrue(self.w.daily_button.isEnabled())
            self.assertIn("未收到结束记录", view.progress.text())

    def test_empty_history_and_manual_refresh_button(self):
        self.w.starrail_details()
        view = self.w.daily_view
        self.assertTrue(all(label.text() == "无记录" for _, label in view.cells))
        self.assertIn("尚未核实", view.activity.hint.text())
        with patch.object(self.w.daily_job, "start") as start:
            view.refresh_build.click()
            start.assert_called_once_with(True)
            self.assertEqual(view.tabs.checkedId(), 1)

    def test_another_launcher_disables_controls_but_does_not_own_stop(self):
        with patch.object(
            self.ui.monitor, "current_run", return_value=dict(status="RUNNING", worker_pid=123)
        ):
            self.w.daily_job.sync_external()
            self.w.starrail_details()
            self.assertFalse(self.w.daily_button.isEnabled())
            self.assertFalse(self.w.rows["starrail"].edit.isEnabled())
            self.assertFalse(self.w.daily_view.stop.isVisible())
            self.assertTrue(self.w.close())
