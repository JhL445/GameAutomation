"""No game, UI, live privileges or training data required."""

from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch, AsyncMock

from apps.zzz.agent import Decision, Policy, LIMITS
from ext_intf import Manager, LaunchError, load_profile
from ext_intf.control import InputController, Command
from ext_intf.launch import Display, Window
from ext_intf.zzz_launch import start_button
from tests.test_visual_control import frame
from visual_processing.demonstration import Trace, events, load_image
from visual_processing.games.zzz import CUES, Reading, Vision

try:
    import numpy as np
    import cv2  # noqa: F401 - optional replay dependency probe
except ImportError:
    np = None


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        parent = Path(self.folder.name)
        self.game = parent / "games" / "ZenlessZoneZero Game" / "ZenlessZoneZero.exe"
        self.game.parent.mkdir(parents=True)
        self.game.touch()
        self.launcher = parent / "steam.exe"
        self.launcher.touch()
        self.profile = replace(load_profile("zzz"), executable=self.game, monitor="secondary")
        self.os = Mock()
        self.os.launch_lock.return_value = nullcontext()
        self.os.steam_executable.return_value = self.launcher
        self.os.find_pid.return_value = None
        self.main = Display("DISPLAY1", True, (0, 0, 3840, 2160), 1)
        self.side = Display("DISPLAY2", False, (-1920, 600, 0, 1680), 2)
        self.os.displays.return_value = [self.main, self.side]
        self.manager = Manager(self.profile, self.os)

    @patch("ext_intf.zzz_launch.advance")
    @patch("ext_intf.zzz_launch.manage")
    def test_steam_hyp_once_then_secondary(self, manage, advance):
        def find(path):
            if path.name == "HYP.exe":
                return 88 if self.os.start.called else None
            return 55 if advance.called else None

        self.os.find_pid.side_effect = find
        self.os.find_window.side_effect = lambda pid, cls: Window(
            pid, self.side.bounds if manage.called else self.main.bounds
        )
        self.os.move_to_display.side_effect = LaunchError("MOVE_FAILED", "denied")
        with patch("ext_intf.launch.time") as clock:
            clock.monotonic.side_effect = range(80)
            status = self.manager.launch()
        self.assertEqual(status["state"], "ON_TARGET")
        self.os.start.assert_called_once_with(self.launcher, ["-applaunch", "4162040"])
        advance.assert_called_once()
        manage.assert_called_once_with(self.profile, 55, "place_zzz")

    @patch("ext_intf.zzz_launch.advance")
    def test_tray_launcher_wakes_once_and_waits_for_unique_window(self, advance):
        from ext_intf.zzz_launch import launcher_profile

        hyp = launcher_profile(self.profile)
        observations = iter((88, None, 88, 88, 88, 88))

        def find(path):
            if path == hyp.executable:
                pid = next(observations)
                if pid is None:
                    raise LaunchError("MULTIPLE_INSTANCES", "tray handoff")
                return pid
            return 55 if advance.called else None

        self.os.find_pid.side_effect = find
        self.os.find_window.side_effect = lambda pid, cls: (
            Window(pid, self.side.bounds) if self.os.start.called else None
        )
        with patch("ext_intf.launch.time") as clock:
            clock.monotonic.side_effect = range(80)
            status = self.manager.launch()
        self.assertEqual(status["state"], "ON_TARGET")
        self.os.start.assert_called_once_with(hyp.executable, [])
        advance.assert_called_once()

    @patch("ext_intf.zzz_launch.manage")
    def test_close_requires_matching_pid(self, manage):
        self.os.find_pid.return_value = 55
        self.os.terminate.side_effect = LaunchError("ACCESS_DENIED", "denied")
        with self.assertRaises(LaunchError):
            self.manager.close(expected_pid=1)
        manage.assert_not_called()
        self.assertEqual(self.manager.close(expected_pid=55)["state"], "CLOSED")
        manage.assert_called_once_with(self.profile, 55, "close_zzz")

    def test_hyp_only_exact_start(self):
        ocr = Mock()
        for size in ((1280, 720), (2240, 1260)):
            f = replace(frame(client_size=size), pixels=Mock(shape=(*size[::-1], 4)))
            ocr.read = AsyncMock(return_value=[Mock(text="开 始 游 戏")])
            self.assertTrue(start_button(f, ocr))
            ocr.read = AsyncMock(return_value=[Mock(text="立即更新")])
            self.assertFalse(start_button(f, ocr))
        self.assertFalse(start_button(frame(), ocr))


class AgentTest(unittest.TestCase):
    def test_trained_rules_reject_unapproved_commands(self):
        self.assertEqual(set(LIMITS), set(CUES))
        for action in (Decision("bad", "click_element", (300, 310)), Decision("bad", "f4", None)):
            with self.assertRaises(ValueError):
                Policy.fit([("DAILY_START", action, "WORLD")])

    def test_direct_complete_no_duplicate_claim(self):
        policy = Policy(
            Policy.fit(
                [
                    ("WORLD", Decision("open_daily", "f2", None), "DAILY_START"),
                    ("DONE", Decision("finish", "finish", None), None),
                ]
            )
        )
        world = Reading("WORLD", 1, {})
        policy.advance(world)
        self.assertIsNone(policy.decide(world))
        self.assertIsNone(policy.decide(Reading("DONE", 1, {"engagement": 400})))
        completed = Reading("DONE", 1, {"engagement": 400, "rewards_claimed": True})
        self.assertEqual(policy.decide(completed).operation, "finish")
        with self.assertRaises(LaunchError):
            policy.decide(completed).bind(frame(game="zzz"))

    def test_no_shortcut_for_starrail(self):
        ctrl = InputController(load_profile("starrail"))
        source = frame()
        for key in (
            "interact",
            "f1",
            "f2",
            "f3",
            "zzz_hold_attack",
            "zzz_ultimate",
            "zzz_hold_dodge",
            "zzz_next",
            "zzz_special",
            "zzz_tap_attack",
        ):
            with self.assertRaises(LaunchError):
                ctrl.perform(source, Command.for_frame(source, key))

    @unittest.skipIf(np is None, "capture interpreter only")
    def test_unknown_is_not_an_action(self):
        blank = np.zeros((1080, 1920, 3), np.uint8)
        self.assertEqual(Vision({}).read(blank).scene, "UNKNOWN")
        with self.assertRaises(ValueError):
            Vision({}).read(blank[:600])

    @unittest.skipIf(np is None, "capture interpreter only")
    def test_identical_frames_keep_both_times_and_allow_non_link_storage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "case"
            capture = Trace(root, "zzz", source="local")
            first = replace(frame(game="zzz"), pixels=np.zeros((1080, 1920, 4), np.uint8))
            capture.record(first)
            capture.record(replace(first, frame_id=2, captured_ns=first.captured_ns + 1))
            with patch.object(Path, "hardlink_to", side_effect=OSError("unsupported")) as link:
                capture.record(replace(first, frame_id=3, captured_ns=first.captured_ns + 2))
                link.assert_called_once()
            history = events(root)[1:]
            self.assertEqual([r["frame"]["frame_id"] for r in history], [1, 2, 3])
            self.assertEqual(len({r["file"] for r in history}), 3)
            self.assertEqual(len({r["sha256"] for r in history}), 1)
            for row in history:
                self.assertEqual(load_image(root, row).shape[:2], (1080, 1920))

    def test_record_integrity_and_replay_exclusion(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "case"
            capture = Trace(root, "zzz", source="test")
            pixels = np.ones((1080, 1920, 4), np.uint8)
            f = replace(frame(game="zzz"), pixels=pixels)
            for bad in (replace(f, origin="REPLAY"), replace(f, window=frame().window)):
                with self.assertRaises(LaunchError):
                    capture.record(bad)
            capture.record(f)
            item = events(root)[1]
            self.assertEqual(load_image(root, item).shape[:2], (1080, 1920))
            with self.assertRaises(LaunchError):
                capture.record(f)
            (root / item["file"]).write_bytes(b"test")
            with self.assertRaises(ValueError):
                load_image(root, item)
