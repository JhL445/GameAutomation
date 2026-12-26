import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.recovery import Supervisor
from apps.wuthering.supervision import Entry
from apps.wuthering.update import DownloadClock, UpdateGate, maintenance_window
from ext_intf import LaunchError, Profile
from ext_intf.wuthering_launch import REVIEWED_LAUNCHERS, launcher_profile
from visual_processing.games.wuthering_entry import download_amount


class PublisherTests(TestCase):
    def test_reviewed_steam_launcher_preference_and_native_gate(self):
        native = (Path(__file__).resolve().parents[1] / "ext_intf/native/InputOnce.cs").read_text(
            encoding="utf8"
        )
        with TemporaryDirectory() as temp:
            root = Path(temp) / "Wuthering Waves"
            game = root / "Wuthering Waves Game/Client/Binaries/Win64/Client-Win64-Shipping.exe"
            p = Profile("wuthering", game, "UnrealWindow", "primary", "auto", 240)
            newer = root / "9.9.9.9/launcher_main.exe"
            newer.parent.mkdir(parents=True)
            newer.touch()
            self.assertFalse(launcher_profile(p).executable.is_file())
            for version in reversed(REVIEWED_LAUNCHERS):
                path = root / version / "launcher_main.exe"
                path.parent.mkdir()
                path.touch()
                self.assertEqual(launcher_profile(p).executable, path)
                self.assertIn(rf"\Wuthering Waves\{version}\launcher_main.exe", native)
            self.assertEqual(launcher_profile(p).executable.parent.name, "3.2.0.3")


class UpdateTests(TestCase):
    def test_cn_maintenance_uses_server_clock(self):
        period = (12, 22, 4, 0, 11, 0)
        local = timezone(timedelta(hours=-6))
        now = datetime(2026, 12, 21, 16, 54, tzinfo=local)
        resumed = maintenance_window(period, now)
        self.assertEqual(resumed.astimezone(local), now.replace(hour=21, minute=0))
        self.assertIsNone(maintenance_window(period, resumed))
        self.assertIsNone(maintenance_window(period, now.replace(hour=13)))
        self.assertIsNone(maintenance_window((12, 32, 4, 0, 11, 0), now))

    @patch("apps.wuthering.update.progress")
    def test_shader_progress_after_resource_package(self, read):
        read.side_effect = [
            {"done": 90, "total": 1000, "label": "downloading"},
            {"done": 24, "total": 100, "label": "compiling", "phase": "COMPILING_SHADERS"},
        ]
        self.assertEqual(self.gate.check(self.frame(1), self.ctrl, self.guard), "extend")
        self.gate.probe_at = 0
        self.assertEqual(self.gate.check(self.frame(2), self.ctrl, self.guard), "extend")
        self.assertEqual(self.gate.phase, "COMPILING_SHADERS")
        self.assertEqual(self.gate.clock.high, 24)

    def test_download_progress_is_not_login(self):
        self.assertEqual(download_amount("正在下载：512M/1G"), (524288, 1048576))
        self.assertEqual(download_amount("正在下载:1.37G/10.88G"), (1436549, 11408507))
        for text in ("速度:1.2MB/s", "正在下载:12G/11G", "公告", "正在下载:0M/0M", "10/11"):
            self.assertIsNone(download_amount(text))

    @patch("apps.wuthering.update.restart_prompt", return_value=(1232, 664, 1289, 691))
    @patch("apps.wuthering.update.progress", return_value=None)
    def test_restart_occludes_progress_and_needs_fresh_admission(self, read, dialog):
        self.gate.clock.observe({"done": 12, "total": 80}, time.monotonic())
        review = Mock()
        review.gate.result = dict(choice="control", scene="UPDATE_RESTART")
        review.gate.delegation.completed = 0
        with patch.object(self.entry.owner, "window", return_value=review):
            for n in (1, 2, 3):
                self.assertEqual(self.gate.check(self.frame(n), self.ctrl, self.guard), "wait")
            self.assertFalse(self.gate.restart_requested)
            review.gate.delegation.completed = 100
            for n in (4, 5):
                self.assertEqual(self.gate.check(self.frame(n), self.ctrl, self.guard), "wait")
        self.assertTrue(self.gate.restart_requested)
        review.ask.assert_called_once()
        self.assertEqual(review.admit.call_count, 2)

    def test_stalled_progress_and_changing_total(self):
        clock = DownloadClock()
        first = {"done": 11, "total": 90}
        self.assertEqual(clock.observe(first, 10), "milestone")
        self.assertEqual(clock.observe(dict(first, done=16), 50), "progress")
        self.assertEqual(clock.observe(dict(first, done=15), 130), "waiting")
        self.assertEqual(clock.observe(dict(first, done=56, total=86), 215), "waiting")
        self.assertEqual(clock.observe(first, 231), "stalled")

    def setUp(self):
        self.advisor = Mock()
        self.trace = Mock()
        self.entry = Entry(Supervisor("wuthering", self.advisor), lambda: self.trace)
        self.gate = UpdateGate(self.entry)
        self.ctrl = Mock()
        self.guard = Mock()

    def frame(self, index, fg=True):
        return SimpleNamespace(
            window=SimpleNamespace(pid=4, hwnd=70, game="wuthering", is_foreground=fg),
            session_id="test",
            frame_id=index,
            origin="WGC",
            pixels=object(),
            captured_ns=time.perf_counter_ns(),
            input_ready=True,
        )

    @patch(
        "apps.wuthering.update.progress",
        return_value={"done": 12, "total": 80, "label": "download"},
    )
    def test_no_input_or_repeated_escalation_on_download(self, read):
        self.assertEqual(self.gate.check(self.frame(1, False), self.ctrl, self.guard), "extend")
        self.assertEqual(self.gate.check(self.frame(2, False), self.ctrl, self.guard), "wait")
        self.advisor.review.assert_not_called()
        self.trace.send.assert_not_called()
        self.ctrl.request_foreground.assert_not_called()

    @patch("apps.wuthering.update.progress", return_value=None)
    @patch("apps.wuthering.update.notice_title", return_value="游戏公告")
    def test_close_only_on_fresh_pair_after_external_approval(self, notice, read):
        self.advisor.review.return_value = dict(
            choice="recover", scene="ANNOUNCEMENT", reason="公告"
        )
        for i in range(1, 5):
            self.gate.check(self.frame(i), self.ctrl, self.guard)
        self.advisor.review.assert_called_once()
        self.trace.send.assert_not_called()
        self.gate.check(self.frame(5), self.ctrl, self.guard)
        self.trace.send.assert_called_once()
        cmd = self.trace.send.call_args.args[1]
        self.assertEqual((cmd.operation, cmd.frame_id), ("escape", 5))

    @patch("apps.wuthering.update.progress", return_value=None)
    @patch("apps.wuthering.update.notice_title", return_value="游戏公告")
    def test_hold_blocks_notice(self, notice, read):
        self.advisor.review.return_value = dict(choice="hold", scene="UNKNOWN", reason="不明确")
        with self.assertRaises(LaunchError):
            for i in range(1, 4):
                self.gate.check(self.frame(i), self.ctrl, self.guard)
        self.trace.send.assert_not_called()

    @patch("apps.wuthering.update.progress", return_value=None)
    @patch("apps.wuthering.update.notice_title", return_value="游戏公告")
    def test_changed_notice_voids_prior_approval(self, notice, read):
        self.advisor.review.return_value = dict(
            choice="recover", scene="ANNOUNCEMENT", reason="公告"
        )
        for i in range(1, 4):
            self.gate.check(self.frame(i), self.ctrl, self.guard)
        notice.return_value = "活动公告"
        for i in range(4, 7):
            self.gate.check(self.frame(i), self.ctrl, self.guard)
        self.trace.send.assert_not_called()
