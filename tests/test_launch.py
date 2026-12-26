"""Offline regression tests. No test launches a game or changes a display."""

import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from ext_intf import LaunchError, Manager, load_profile
from ext_intf.launch import Display, Profile, Window, select_display, window_display


MAIN = Display("DISPLAY1", True, (0, 0, 3840, 2160), 1)
LEFT = Display("DISPLAY2", False, (-1920, 600, 0, 1680), 2)
THIRD = Display("DISPLAY3", False, (3840, 0, 5760, 1080), 3)
PROFILE = Profile("test", Path(__file__).resolve(), "UnityWndClass", "secondary", "auto", 30)


class DisplaysTest(unittest.TestCase):
    def test_one_secondary(self):
        self.assertEqual(select_display([LEFT, MAIN], "secondary"), LEFT)

    def test_named_selection(self):
        self.assertEqual(select_display([MAIN, LEFT, THIRD], "DISPLAY3"), THIRD)

    def test_overlap_not_window_origin(self):
        self.assertEqual(window_display((-10, 700, 1500, 1600), [MAIN, LEFT]), MAIN)
        self.assertEqual(window_display((-1800, 600, 10, 1600), [MAIN, LEFT]), LEFT)

    def test_tie_or_offscreen(self):
        self.assertIsNone(window_display((-20, 700, 20, 900), [MAIN, LEFT]))
        self.assertIsNone(window_display((-3000, -800, -2100, 0), [MAIN, LEFT]))


class ManagerTest(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.displays.return_value = [MAIN, LEFT]
        self.backend.launch_lock.return_value = nullcontext()
        self.backend.find_pid.return_value = None
        self.backend.start.return_value = 42
        self.backend.alive.return_value = True
        self.backend.find_window.return_value = Window(123, LEFT.bounds)
        self.manager = Manager(PROFILE, self.backend)
        clock = patch("ext_intf.launch.time")
        self.addCleanup(clock.stop)
        self.t = 0
        fake = clock.start()
        fake.monotonic.side_effect = lambda: self.t
        fake.sleep.side_effect = self.advance

    def advance(self, delta):
        self.t += delta

    def check_error(self, code, operation):
        with self.assertRaises(LaunchError) as raised:
            operation()
        self.assertEqual(raised.exception.code, code)

    def test_zzz_restore_once_after_steam_cold_start(self):
        game = Path("steam/Zenless Zone Zero/games/game/ZenlessZoneZero.exe").absolute()
        p = replace(PROFILE, game="zzz", mode="steam", executable=game)
        hyp = game.parents[2] / "HYP.exe"
        self.backend.find_pid.side_effect = lambda path: 90 if path == hyp else None
        self.backend.find_window.return_value = None
        m = Manager(p, self.backend)
        for requested in (False, True):
            self.backend.start.reset_mock()
            result = m._wait(None, [MAIN, LEFT], LEFT, "launched", tray_requested=requested)
            self.assertEqual(result["state"], "TIMEOUT")
            if requested:
                self.backend.start.assert_not_called()
            else:
                self.backend.start.assert_called_once_with(hyp, [])

    def test_nte_restores_minimized_launcher_before_inspecting_button(self):
        from threading import Event
        from ext_intf.nte_launch import launcher_profile

        p = replace(PROFILE, game="nte", mode="launcher", launcher=Path("NTELauncher.exe"))
        launcher = launcher_profile(p)
        self.backend.find_pid.side_effect = lambda path: 91 if path == launcher.executable else None
        minimized = Window(101, LEFT.bounds, minimized=True)
        self.backend.find_window.side_effect = lambda *_: (
            minimized if self.t < 1 else Window(101, LEFT.bounds)
        )
        cancel = Event()
        with patch(
            "ext_intf.nte_launch.advance", side_effect=lambda *args, **kw: cancel.set()
        ) as advance:
            m = Manager(p, self.backend)
            m._wait(None, [MAIN, LEFT], LEFT, "launched", cancel)
            advance.assert_called_once()
        self.backend.restore_launcher.assert_called_once_with(91, 101, launcher)
        self.backend.start.assert_not_called()

        self.backend.find_window.side_effect = None
        self.backend.find_window.return_value = minimized
        self.backend.restore_launcher.reset_mock()
        self.check_error("LAUNCHER_PENDING", lambda: m._wait(None, [MAIN, LEFT], LEFT, "launched"))
        self.backend.restore_launcher.assert_called_once()
        self.backend.start.assert_called_once_with(p.launcher, [])

    def test_no_automatic_fallback(self):
        for screens, code in [
            ([MAIN], "DISPLAY_MISSING"),
            ([MAIN, LEFT, THIRD], "AMBIGUOUS_DISPLAY"),
        ]:
            self.backend.displays.return_value = screens
            self.check_error(code, self.manager.launch)
        self.backend.start.assert_not_called()

    def test_missing_file(self):
        profile = replace(PROFILE, executable=PROFILE.executable / "absent.exe")
        self.check_error("EXE_MISSING", Manager(profile, self.backend).launch)
        self.backend.start.assert_not_called()

    def test_no_path_traversal(self):
        self.check_error("INVALID_GAME", lambda: load_profile("../starrail"))
        self.check_error("INVALID_GAME", lambda: load_profile("con"))

    def test_dry_run_primary(self):
        m = Manager(replace(PROFILE, monitor="primary"), self.backend)
        self.assertEqual(m.launch(dry_run=True)["args"], ["-monitor", "1"])
        self.backend.start.assert_not_called()

    def test_manual_has_own_primary_plan_without_mutating_automation(self):
        p = replace(PROFILE, restore_primary_on_exit=True, unity_monitor=2)
        self.backend.find_window.return_value = Window(123, MAIN.bounds)
        self.assertEqual(
            Manager.for_display(p, backend=self.backend).launch()["state"], "ON_TARGET"
        )
        self.backend.start.assert_called_once_with(p.executable, [])
        self.assertEqual(Manager(p, self.backend).launch(dry_run=True)["args"], ["-monitor", "2"])
        self.backend.watch_display_exit.assert_not_called()

    def test_launch_screen_is_scoped(self):
        profile = replace(PROFILE, monitor="primary")
        side = Manager.for_display(profile, "secondary", self.backend)
        self.assertEqual(side.launch(dry_run=True)["args"], ["-monitor", "2"])
        self.assertEqual(
            Manager.for_display(profile, backend=self.backend).launch(dry_run=True)["args"], []
        )
        self.assertEqual(profile.monitor, "primary")
        self.backend.start.assert_not_called()

    def test_restore_only_armed_for_owned_secondary_game(self):
        p = replace(PROFILE, restore_primary_on_exit=True)
        manager = Manager(p, self.backend)
        manager.launch()
        self.backend.watch_display_exit.assert_called_once_with(p, 42, LEFT)
        self.backend.find_pid.return_value = 42
        manager.launch()
        manager.attach()
        self.backend.watch_display_exit.assert_called_once_with(p, 42, LEFT)

    def test_launch_and_stability(self):
        result = self.manager.launch()
        self.backend.start.assert_called_once_with(PROFILE.executable, ["-monitor", "2"])
        self.assertEqual(result["state"], "ON_TARGET")
        self.assertEqual(result["pid"], 42)
        self.assertGreaterEqual(result["elapsed_seconds"], 4)

    def test_already_running_on_other_monitor(self):
        self.backend.find_pid.return_value = 101
        self.backend.find_window.return_value = Window(123, MAIN.bounds)
        result = self.manager.launch()
        self.assertEqual(result["pid"], 101)
        self.assertEqual(result["action"], "attached")
        self.assertEqual(result["state"], "WRONG_DISPLAY")
        self.backend.start.assert_not_called()

    def test_wait_past_transient_splash(self):
        splash, game = Window(111, MAIN.bounds), Window(123, LEFT.bounds)
        self.backend.find_window.side_effect = [None, splash, splash] + [game] * 20
        result = self.manager.launch()
        self.assertEqual(result["hwnd"], 123)
        self.assertEqual(result["state"], "ON_TARGET")

    def test_status_and_attach_never_start(self):
        self.assertEqual(self.manager.status()["state"], "NOT_RUNNING")
        self.check_error("NOT_RUNNING", self.manager.attach)
        self.backend.start.assert_not_called()

    def test_minimized(self):
        self.backend.find_pid.return_value = 42
        self.backend.find_window.return_value = Window(123, LEFT.bounds, minimized=True)
        self.assertEqual(self.manager.attach()["state"], "MINIMIZED")

    def test_layout_change(self):
        self.backend.displays.side_effect = [[MAIN, LEFT], [MAIN]]
        self.check_error("LAYOUT_CHANGED", self.manager.launch)
        self.backend.start.assert_called_once()

    def test_exit(self):
        self.backend.alive.return_value = False
        self.check_error("PROCESS_EXITED", self.manager.launch)
        self.backend.start.assert_called_once()

    def test_timeout_never_relaunches(self):
        self.backend.find_window.return_value = None
        result = self.manager.launch()
        self.assertEqual(result["state"], "TIMEOUT")
        self.assertEqual(result["last_state"], "WAITING_WINDOW")
        self.backend.start.assert_called_once()
