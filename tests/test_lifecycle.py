"""Lifecycle tests with stub processes. Never spawn or stop actual games."""

from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from ext_intf import LaunchError, Manager, Profile, load_profile, save_profile
from ext_intf.launch import Display, Window
from ext_intf import windows

MAIN = Display("DISPLAY1", True, (0, 0, 2560, 1440), 1)
LEFT = Display("DISPLAY2", False, (-1920, 180, 0, 1260), 2)


class LifecycleTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        profiles = patch("ext_intf.launch.PROFILES", self.folder)
        profiles.start()
        self.addCleanup(profiles.stop)
        self.game = self.folder / "Example.exe"
        self.launcher = self.folder / "Game Center.exe"
        self.game.touch()
        self.launcher.touch()
        self.profile = Profile("sample", self.game, "*", "secondary", "auto", 30, name="示例游戏")
        self.os = Mock()
        self.os.launch_lock.return_value = nullcontext()
        self.os.displays.return_value = [MAIN, LEFT]
        self.os.find_pid.return_value = None
        self.os.find_window.return_value = Window(1, LEFT.bounds)
        self.os.steam_executable.return_value = self.launcher
        self.os.start.return_value = 27
        self.manager = Manager(self.profile, self.os)

    def test_close_no_game(self):
        self.assertEqual(self.manager.close()["state"], "NOT_RUNNING")
        self.os.terminate.assert_not_called()

    def test_close_only_selected_process_even_if_monitor_missing(self):
        self.os.displays.return_value = [MAIN]
        self.os.find_pid.return_value = 53
        self.assertEqual(self.manager.status()["pid"], 53)
        self.assertEqual(self.manager.close(expected_pid=53)["state"], "CLOSED")
        self.os.terminate.assert_called_once_with(53, self.game)

    def test_changed_pid_is_not_terminated(self):
        self.os.find_pid.return_value = 38
        with self.assertRaises(LaunchError) as ctx:
            self.manager.close(expected_pid=31)
        self.assertEqual(ctx.exception.code, "INSTANCE_CHANGED")
        self.os.terminate.assert_not_called()

    def test_same_handle_path_guard(self):
        with (
            patch.object(windows, "win32ts"),
            patch.object(windows, "win32api") as api,
            patch.object(windows, "_image_path", return_value=self.launcher),
        ):
            with self.assertRaises(LaunchError):
                windows.terminate(42, self.game)
            api.TerminateProcess.assert_not_called()
            api.OpenProcess.return_value.Close.assert_called_once()

    def test_profile_create_edit_reload(self):
        save_profile(self.profile, create=True)
        self.assertEqual(load_profile("sample"), self.profile)
        edited = replace(
            self.profile,
            monitor="primary",
            mode="launcher",
            placement="window",
            launcher=self.launcher,
        )
        save_profile(edited)
        self.assertEqual(load_profile("sample"), edited)
        with self.assertRaises(FileExistsError):
            save_profile(self.profile, create=True)
        self.assertEqual(load_profile("sample"), edited)

    def test_profile_rejects_invalid_steam_id(self):
        with self.assertRaises(ValueError):
            save_profile(replace(self.profile, mode="steam", placement="window", steam_app_id=-1))

    def test_steam_dry_run(self):
        p = replace(self.profile, mode="steam", placement="window", steam_app_id=1234)
        plan = Manager(p, self.os).launch(dry_run=True)
        self.assertEqual(plan["args"], ["-applaunch", "1234"])
        self.assertEqual(plan["entry"], str(self.launcher))
        self.os.start.assert_not_called()

    def test_indirect_launch_tracks_real_game_pid_and_places_window_once(self):
        p = replace(self.profile, mode="launcher", placement="window", launcher=self.launcher)
        self.os.find_pid.side_effect = [None, None, 33]
        self.os.find_window.side_effect = [Window(9, MAIN.bounds)] * 3 + [
            Window(9, LEFT.bounds)
        ] * 10
        with patch("ext_intf.launch.time") as clock:
            clock.monotonic.side_effect = range(40)
            result = Manager(p, self.os).launch()
        self.assertEqual(result["pid"], 33)
        self.assertEqual(result["state"], "ON_TARGET")
        self.os.move_to_display.assert_called_once_with(33, 9, LEFT)
        self.os.start.assert_called_once_with(self.launcher, [])

    def test_cancel_wait_does_not_close_game(self):
        event = Event()
        self.os.start.side_effect = lambda *_: event.set() or 27
        result = self.manager.launch(cancel=event)
        self.assertEqual(result["state"], "WAIT_CANCELLED")
        self.assertEqual(result["pid"], 27)
        self.os.terminate.assert_not_called()

    def test_launcher_never_becomes_game(self):
        p = replace(self.profile, mode="launcher", placement="window", launcher=self.launcher)
        with patch("ext_intf.launch.time") as clock:
            clock.monotonic.side_effect = [0, 10, 40]
            result = Manager(p, self.os).launch()
        self.assertEqual(result["last_state"], "WAITING_GAME")
        self.os.find_window.assert_not_called()
        self.os.terminate.assert_not_called()
