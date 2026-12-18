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

    def test_all_growth_rows_share_one_read_only_profile_view(self):
        from apps.launcher.monitor import GameMonitor, profile_html

        with patch("apps.launcher.monitor.summary", return_value="已核实") as summary:
            for game in ("starrail", "wuthering", "zzz"):
                self.w.rows[game].details.click()
                self.app.processEvents()
                dialog = self.w.monitors[game]
                self.assertIsInstance(dialog, GameMonitor)
                self.assertEqual(summary.call_args.args[1:], (game, "default"))
                self.assertTrue(dialog.timer.isActive())
                dialog.hide()
                self.assertFalse(dialog.timer.isActive())
                html = profile_html(
                    game,
                    {
                        "current": {
                            "analysis": "<script>bad</script>",
                            "target": "目标甲",
                        },
                        "snapshot": {"target": "目标乙"},
                    },
                )
                self.assertNotIn("<script>", html)
                for label in (
                    "本轮进度",
                    "本轮冻结方案",
                    "下次规划",
                    "近七日",
                    "目标甲",
                    "目标乙",
                ):
                    self.assertIn(label, html)
            self.assertFalse(self.w.jobs)
            self.assertIsNone(self.w.daily_view)

    def test_row_monitor_is_read_only_and_escapes_plan_text(self):
        from apps.launcher.monitor import GameMonitor, zzz_html

        row = self.w.rows["zzz"]
        with patch("apps.launcher.monitor.summary", return_value="已核实") as summary:
            row.details.click()
            self.app.processEvents()
            dialog = self.w.monitors["zzz"]
            self.assertIsInstance(dialog, GameMonitor)
            self.assertTrue(dialog.timer.isActive())
            self.assertEqual(dialog.content.toPlainText(), "已核实")
            self.assertEqual(summary.call_args.args[1:], ("zzz", "default"))
            self.assertFalse(self.w.jobs)
            dialog.hide()
            self.assertFalse(dialog.timer.isActive())
        html = zzz_html({"current": {"analysis": "<img src=bad>", "daily": True}})
        self.assertNotIn("<img", html)
        self.assertIn("已核实", html)

    def test_worker_can_import_numerical_dlls_before_stdin_closes(self):
        from apps.launcher import sweep
        from PyQt5.QtCore import QProcess

        child = """
import threading, time
from scripts.daily_sweep import watch_launcher
cancel = threading.Event()
threading.Thread(target=watch_launcher,args=(cancel,),daemon=True).start()
time.sleep(.1)
import numpy, cv2
assert not cancel.is_set()
print("ready",flush=True)
assert cancel.wait(10)
"""
        p = QProcess()
        p.setWorkingDirectory(str(sweep.ROOT))
        exe = sweep.PYTHON if sweep.PYTHON.exists() else Path(sys.executable)
        p.start(str(exe), ["-B", "-X", "utf8", "-u", "-c", child])
        try:
            self.assertTrue(p.waitForReadyRead(8000))
            self.assertEqual(bytes(p.readAllStandardOutput()).strip(), b"ready")
        finally:
            p.closeWriteChannel()
            p.waitForFinished(6000)
        self.assertEqual(p.exitCode(), 0)

    def test_sweep_immediate_start_and_worker_stop(self):
        from apps.launcher import sweep
        from PyQt5.QtTest import QTest

        w = self.w
        child = "import sys; sys.stdin.buffer.read(1)"
        with (
            patch.object(sweep, "PYTHON", Path(sys.executable)),
            patch.object(sweep, "COMMAND", ["-c", child]),
        ):
            w.sweep_button.click()
            self.assertIsNotNone(w.sweep.process)
            self.assertFalse(w.sweep_lineup.isEnabled())
            w.sweep.select("genshin")
            self.assertEqual(w.sweep.games, ("starrail", "zzz", "wuthering"))
            self.assertFalse(w.can_start_daily())
            self.assertFalse(any(row.action.isEnabled() for row in w.rows.values()))
            p = w.sweep.process
            self.assertTrue(p.waitForStarted(4000))
            w.sweep_button.click()
            self.assertTrue(w.sweep.stopping)
            self.assertTrue(p.waitForFinished(4000))
            QTest.qWait(5)
            self.assertFalse(w.sweep.busy)
            self.assertTrue(w.can_start_daily())
            self.assertIn("异常", w.message.text())

    def test_demo_isolated_from_routine_and_focus_loss(self):
        from apps.launcher import overlay, sweep
        from PyQt5.QtCore import Qt
        import time

        self.assertIn("--demo", sweep.COMMAND)
        self.assertNotIn("--demo", self.ui.arguments("demo", False))
        hud = self.w.sweep.overlay
        self.assertTrue(hud.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(hud.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(hud.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(hud.testAttribute(Qt.WA_TransparentForMouseEvents))
        event = dict(game="zzz", foreground=True, at=time.perf_counter_ns(), scene="WORLD")
        with (
            patch.object(overlay, "target_screen", return_value=object()),
            patch.object(overlay, "matches_window", return_value=False),
        ):
            hud.present(event)
            self.assertFalse(hud.isVisible())
            self.assertIsNone(hud.view)
        hud.present(dict(event, at=1))
        self.assertIsNone(hud.view)

    def test_sweep_report_from_dummy_worker(self):
        from apps.launcher import sweep
        import json

        w = self.w
        self.assertEqual(w.sweep_lineup.currentData(), "trio")
        for key, games in (("trio", ("starrail", "zzz", "wuthering")), ("genshin", ("genshin",))):
            w.sweep_lineup.setCurrentIndex(w.sweep_lineup.findData(key))
            self.assertFalse(w.sweep.busy)
            self.assertFalse(w.sweep_panel.isVisible())
            report = {
                "finished": True,
                "games": {g: dict(status="done", message="已验证") for g in games},
            }
            child = (
                "import sys; assert sys.argv[1:] == ['--lineup', "
                + repr(key)
                + "]; print("
                + repr(sweep.PREFIX + json.dumps(report))
                + ")"
            )
            with (
                patch.object(sweep, "PYTHON", Path(sys.executable)),
                patch.object(sweep, "COMMAND", ["-c", child]),
            ):
                w.sweep_button.click()
                self.assertTrue(w.sweep.process.waitForFinished(5000))
            self.assertFalse(w.sweep.busy)
            self.assertTrue(w.sweep_lineup.isEnabled())
            self.assertTrue(w.sweep_panel.isVisible())
            for g, segment in w.sweep_panel.segments.items():
                self.assertEqual(segment.isVisible(), g in games)
                self.assertEqual(sweep.GAMES[g] + " 完成" in w.message.text(), g in games)

    def test_demo_overlay_shows_only_selected_segments(self):
        from apps.launcher import overlay, sweep
        from unittest.mock import Mock

        for key, game, caption in (
            ("trio", "wuthering", "03 / 03"),
            ("genshin", "genshin", "01 / 01"),
        ):
            order = sweep.DEMO_LINEUPS[key]
            view = dict(order=order, game=game, frame=42, scene="WORLD", boxes=[])
            painter = Mock()
            with patch.object(overlay, "text") as text:
                overlay.paint_demo(painter, view)
            self.assertEqual(painter.fillRect.call_count, len(order))
            self.assertEqual(text.call_args_list[0].args[2], caption)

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
