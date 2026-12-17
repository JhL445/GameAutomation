"""Read-only window tests with mock data. No running game or actual desktop needed."""

from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from ext_intf import LaunchError, Manager, Profile, WindowManager, windows
from ext_intf.launch import Display, Window
from ext_intf.window_manager import WindowSample

MAIN = Display("DISPLAY1", True, (0, 0, 3840, 2160), 1)
SIDE = Display("DISPLAY2", False, (-1920, 600, 0, 1680), 2)
GAME = Profile("starrail", Path("StarRail.exe"), "UnityWndClass", "secondary", "auto", 90)
SAMPLE = WindowSample(
    pid=42,
    hwnd=78,
    thread_id=81,
    process_started=13.25,
    window_class="UnityWndClass",
    title="崩坏：星穹铁道",
    window_rect=SIDE.bounds,
    client_rect=SIDE.bounds,
    dpi=96,
    is_foreground=True,
    is_minimized=False,
    is_maximized=False,
    has_frame=False,
)


class WindowManagerTest(TestCase):
    def setUp(self):
        self.os = Mock()
        self.os.displays.return_value = [MAIN, SIDE]
        self.os.find_pid.return_value = SAMPLE.pid
        self.os.find_window.return_value = Window(SAMPLE.hwnd, SIDE.bounds)
        self.os.read_window.return_value = SAMPLE
        self.wm = WindowManager(GAME, self.os)

    def test_star_rail_negative_origin(self):
        info = self.wm.get_info()
        self.assertEqual(info.title, "崩坏：星穹铁道")
        self.assertEqual(info.window_mode, "fullscreen_like")
        self.assertEqual(info.monitor, "DISPLAY2")
        self.assertEqual(info.client_size, (1920, 1080))
        self.assertEqual(info.normalized_to_screen(0.5, 0.5), (-960, 1140))
        self.assertEqual(info.screen_to_client(-960, 1140), (960, 540))
        self.assertEqual(info.client_to_screen(960, 540), (-960, 1140))

    def test_edges_are_exclusive(self):
        info = self.wm.get_info()
        self.assertEqual(info.normalized_to_screen(0, 0), (-1920, 600))
        self.assertEqual(info.normalized_to_screen(1, 1), (-1, 1679))
        for method, xy in [
            (info.client_to_screen, (1920, 0)),
            (info.screen_to_client, (-1, 1680)),
            (info.screen_to_client, (0, 600)),
            (info.client_to_screen, (-1, 10)),
            (info.normalized_to_screen, (1.1, 0)),
            (info.normalized_to_screen, (0, float("nan"))),
        ]:
            with self.subTest(xy=xy), self.assertRaises(ValueError):
                method(*xy)

    def test_framed_at_175_percent_uses_physical_client_once(self):
        self.os.displays.return_value = [MAIN]  # configured secondary was disconnected
        self.os.read_window.return_value = replace(
            SAMPLE,
            window_rect=(304, 245, 1028, 729),
            client_rect=(316, 297, 1016, 717),
            dpi=168,
            has_frame=True,
            is_foreground=False,
        )
        info = self.wm.get_info()
        self.assertEqual((info.monitor, info.window_mode), ("DISPLAY1", "windowed"))
        self.assertEqual((info.dpi_scale, info.client_size), (1.75, (700, 420)))
        self.assertEqual(info.client_to_screen(0, 0), (316, 297))
        self.assertEqual(info.normalized_to_screen(0.5, 0.5), (666, 507))
        self.assertFalse(info.is_foreground)

    def test_minimized_has_no_clickable_coordinates(self):
        self.os.read_window.return_value = replace(
            SAMPLE, is_minimized=True, is_foreground=False, window_rect=None, client_rect=None
        )
        info = self.wm.get_info()
        self.assertEqual(info.mode_reason, "minimized")
        self.assertIsNone(info.client_size)
        with self.assertRaises(ValueError):
            info.normalized_to_screen(0, 0)

    def test_partial_or_empty_client_is_not_fullscreen(self):
        for area, maximized, expected in [
            ((0, 0, 0, 0), False, "unknown"),
            ((0, 0, 900, 700), False, "borderless_windowed"),
            ((0, 0, 3840, 2076), True, "maximized"),
        ]:
            self.os.read_window.return_value = replace(
                SAMPLE, client_rect=area, is_maximized=maximized
            )
            self.assertEqual(self.wm.get_info().window_mode, expected)

    def test_stale_identity_or_reused_handle(self):
        info = self.wm.get_info()
        with patch.object(windows, "_identity") as current:
            for identity, valid in [
                (None, False),
                ((81, "UnityWndClass", 13.25), True),
                ((81, "UnityWndClass", 14.0), False),
                ((82, "UnityWndClass", 13.25), False),
                ((81, "Other", 13.25), False),
            ]:
                current.return_value = identity
                self.assertEqual(WindowManager(GAME).is_valid(info), valid)

    def test_foreign_owner_rejected(self):
        with (
            patch.object(windows.win32gui, "IsWindow", return_value=True),
            patch.object(windows.win32process, "GetWindowThreadProcessId", return_value=(81, 56)),
        ):
            self.assertFalse(WindowManager(GAME).is_valid(self.wm.get_info()))
            with self.assertRaises(LaunchError) as exc:
                windows.read_window(42, 78, GAME)
            self.assertEqual(exc.exception.code, "STALE_WINDOW")

    def test_missing_process_and_not_ready_window(self):
        self.os.find_window.return_value = None
        for pid, expected in [(42, "WAITING_WINDOW"), (None, "NOT_RUNNING")]:
            self.os.find_pid.return_value = pid
            with self.assertRaises(LaunchError) as exc:
                self.wm.get_info()
            self.assertEqual(exc.exception.code, expected)
        self.os.read_window.assert_not_called()
        self.os.start.assert_not_called()

    def test_rebuild_reacquires_hwnd_and_rechecks_focus(self):
        first = self.wm.get_info()
        self.os.find_window.return_value = Window(973, SIDE.bounds)
        self.os.read_window.return_value = replace(SAMPLE, hwnd=973, is_foreground=False)
        second = self.wm.get_info()
        self.assertTrue(first.is_foreground)
        self.assertFalse(second.is_foreground)
        self.assertNotEqual(first.hwnd, second.hwnd)
        self.os.read_window.assert_called_with(42, 973, GAME)

    def test_optional_monitor_details_and_transient_failure(self):
        manager = Manager(GAME, self.os)
        self.assertNotIn("window", manager.status())
        self.os.read_window.assert_not_called()
        details = manager.status(include_window=True)
        self.assertEqual(details["window"]["title"], SAMPLE.title)
        self.assertEqual(details["window"]["hwnd"], details["hwnd"])
        self.os.read_window.side_effect = LaunchError("STALE_WINDOW", "stale")
        details = manager.status(include_window=True)
        self.assertEqual(details["state"], "WAITING_WINDOW")
        self.assertNotIn("hwnd", details)
        self.assertNotIn("window", details)

    def test_discard_mixed_snapshots_during_move(self):
        self.os.read_window.return_value = replace(
            SAMPLE, window_rect=MAIN.bounds, client_rect=MAIN.bounds
        )
        status = Manager(GAME, self.os).status(include_window=True)
        self.assertEqual(status["state"], "WAITING_WINDOW")
        self.assertNotIn("window", status)
