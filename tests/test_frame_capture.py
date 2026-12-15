"""Offline capture checks. No game, GPU, real window or native WGC thread."""

from dataclasses import replace
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from ext_intf import FrameCapture, LaunchError, Profile
from ext_intf.launch import Display, Window
from ext_intf.wgc import WindowSource
from ext_intf.window_manager import WindowSample

try:
    import numpy as np
except ImportError:
    np = None

GAME = Profile("starrail", Path("StarRail.exe"), "UnityWndClass", "secondary", "auto", 90)
DISPLAY = Display("DISPLAY2", False, (-8, 6, 0, 10), 2)
SAMPLE = WindowSample(
    pid=42,
    hwnd=78,
    thread_id=81,
    process_started=13.25,
    window_class="UnityWndClass",
    title="崩坏：星穹铁道",
    window_rect=DISPLAY.bounds,
    client_rect=DISPLAY.bounds,
    dpi=96,
    is_foreground=False,
    is_minimized=False,
    is_maximized=False,
    has_frame=False,
)


class FrameCaptureTest(TestCase):
    def setUp(self):
        self.os = Mock()
        self.os.displays.return_value = [DISPLAY]
        self.os.find_pid.return_value = SAMPLE.pid
        self.os.find_window.return_value = Window(SAMPLE.hwnd, DISPLAY.bounds)
        self.os.read_window.return_value = SAMPLE
        self.factory = Mock()
        self.source = self.factory.return_value
        self.cap = FrameCapture(GAME, backend=self.os, source_factory=self.factory)
        self.addCleanup(self.cap.close)

    def assert_error(self, expected, **kwargs):
        with self.assertRaises(LaunchError) as exc:
            self.cap.read(**kwargs)
        self.assertEqual(exc.exception.code, expected)

    def test_closed_and_missing_window_never_start_capture(self):
        self.os.find_pid.return_value = None
        self.assert_error("NOT_RUNNING")
        self.cap.close()
        self.assert_error("CAPTURE_CLOSED")
        self.factory.assert_not_called()
        self.os.start.assert_not_called()

    def test_iconic_and_empty_windows_are_not_restored(self):
        self.os.read_window.return_value = replace(
            SAMPLE, is_minimized=True, window_rect=None, client_rect=None
        )
        self.assert_error("MINIMIZED")
        self.os.read_window.return_value = replace(SAMPLE, client_rect=(-8, 6, -8, 8))
        self.assert_error("EMPTY_CLIENT")
        self.factory.assert_not_called()

    def test_fps_and_timeout_limits(self):
        for bad in (0, -1, 6, 1.5, True):
            with self.assertRaises(ValueError):
                FrameCapture(GAME, fps=bad, backend=self.os)
        for bad in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                self.cap.read(timeout=bad)
        self.factory.assert_not_called()

    def test_timeout_closes_source_and_keeps_original_target(self):
        self.source.next_frame.side_effect = LaunchError("FRAME_TIMEOUT", "timeout")
        self.assert_error("FRAME_TIMEOUT")
        self.source.close.assert_called_once()
        self.os.read_window.return_value = replace(SAMPLE, process_started=16)
        self.assert_error("STALE_WINDOW")
        self.factory.assert_called_once_with(78, 1)

    def test_expired_callback_is_rejected(self):
        self.source.next_frame.side_effect = lambda start, end: (None, start - 1, start)
        self.assert_error("STALE_FRAME")
        self.source.close.assert_called_once()

    def test_missing_optional_library_only_affects_capture(self):
        with patch.dict(sys.modules, {"windows_capture": None}):
            with FrameCapture(GAME, backend=self.os) as capture:
                with self.assertRaises(LaunchError) as exc:
                    capture.read()
            self.assertEqual(exc.exception.code, "CAPTURE_UNAVAILABLE")

    @skipIf(np is None, "Optional capture environment")
    def test_fullscreen_background_ignores_desktop_origin_and_shares_session(self):
        def callback(start, end):
            return np.zeros((4, 8, 4), np.uint8), start, start

        self.source.next_frame.side_effect = callback
        with self.cap:
            first = self.cap.read()
            second = self.cap.read()
        self.assertEqual((first.frame_id, second.frame_id), (1, 2))
        self.assertEqual(first.session_id, second.session_id)
        self.assertEqual(first.metadata()["client_rect"], DISPLAY.bounds)
        self.assertNotIn("pixels", first.metadata())
        self.assertFalse(first.window.is_foreground)
        self.assertFalse(first.pixels.flags.writeable)
        self.assertGreater(second.captured_ns, first.captured_ns)
        self.factory.assert_called_once_with(SAMPLE.hwnd, 1)
        self.source.close.assert_called_once()
        self.os.visible_frame_bounds.assert_not_called()

    @skipIf(np is None, "Optional capture environment")
    def test_framed_window_uses_dwm_bounds_not_invisible_margins(self):
        self.os.read_window.return_value = replace(
            SAMPLE, has_frame=True, window_rect=(-11, 1, 3, 13)
        )
        self.os.visible_frame_bounds.return_value = (-9, 4, 1, 11)
        raw = np.arange(7 * 10 * 4, dtype=np.uint8).reshape(7, 10, 4)
        self.source.next_frame.side_effect = lambda start, end: (raw, start, start)
        fr = self.cap.read()
        np.testing.assert_array_equal(fr.pixels, raw[2:6, 1:9])
        self.assertFalse(np.shares_memory(raw, fr.pixels))
        self.assertFalse(fr.pixels.flags.writeable)

    @skipIf(np is None, "Optional capture environment")
    def test_inconsistent_size_discarded(self):
        self.os.visible_frame_bounds.return_value = DISPLAY.bounds
        self.source.next_frame.side_effect = lambda start, end: (
            np.zeros((4, 9, 4), np.uint8),
            start,
            start,
        )
        self.assert_error("CAPTURE_BOUNDS")
        self.source.close.assert_called_once()

    @skipIf(np is None, "Optional capture environment")
    def test_changed_window_during_read_is_rejected_but_focus_can_change(self):
        self.source.next_frame.side_effect = lambda start, end: (
            np.zeros((4, 8, 4), np.uint8),
            start,
            start,
        )
        for code, change in [
            ("WINDOW_MOVING", dict(client_rect=(-7, 6, 1, 10))),
            ("WINDOW_MOVING", dict(dpi=168)),
            ("STALE_WINDOW", dict(hwnd=99)),
            ("STALE_WINDOW", dict(process_started=19.1)),
            ("MINIMIZED", dict(is_minimized=True, client_rect=None)),
        ]:
            self.os.read_window.side_effect = [SAMPLE, replace(SAMPLE, **change)]
            self.assert_error(code)
            # Isolate failures. Each now puts the affected session into recovery.
            self.cap.close()
            self.cap = FrameCapture(GAME, backend=self.os, source_factory=self.factory)
            self.addCleanup(self.cap.close)
        self.os.read_window.side_effect = [SAMPLE, replace(SAMPLE, is_foreground=True)]
        frame = self.cap.read()
        self.assertTrue(frame.window.is_foreground)
        self.assertEqual(frame.frame_id, 1)

    @skipIf(np is None, "Optional capture environment")
    def test_explicit_png_does_not_overwrite(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("OpenCV only used for explicit export")
        raw = np.full((4, 8, 4), [8, 16, 32, 255], np.uint8)
        self.source.next_frame.side_effect = lambda start, end: (raw, start, start)
        frame = self.cap.read()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "测试.png"
            frame.save_png(path)
            image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
            np.testing.assert_array_equal(image, raw[:, :, :3])
            with self.assertRaises(FileExistsError):
                frame.save_png(path)

    @skipIf(np is None, "Optional capture environment")
    def test_hotplug_same_layout_requires_three_frames_and_revokes_prechange(self):
        raw = np.ones((4, 8, 4), np.uint8)
        self.source.next_frame.side_effect = lambda start, end: (raw, start, start)
        self.os.display_epoch = Mock(return_value=0)
        first = self.cap.read()
        self.os.display_epoch.return_value = 1
        self.assert_error("DISPLAY_RECOVERING")
        self.source.close.assert_called_once()
        with self.assertRaises(LaunchError):
            first.safety.require_ready(first.captured_ns)
        self.assert_error("DISPLAY_RECOVERING")
        self.factory.assert_called_once()
        with patch(
            "time.perf_counter_ns", return_value=time.perf_counter_ns() + 3_000_000_000
        ) as clock:
            for intensity, ready in [(1, False), (0, False), (1, False), (1, False), (1, True)]:
                clock.return_value += 100_000_000
                raw = np.full((4, 8, 4), intensity, np.uint8)
                current = self.cap.read()
                self.assertEqual(current.input_ready, ready)
        self.assertEqual(self.factory.call_count, 2)
        current.safety.require_ready(current.captured_ns)
        with self.assertRaises(LaunchError):
            first.safety.require_ready(first.captured_ns)

    @skipIf(np is None, "Optional capture environment")
    def test_other_monitor_changes_mid_frame_and_target_loss(self):
        extra = Display("DISPLAY1", True, (0, 0, 30, 30), 1)
        self.source.next_frame.side_effect = lambda start, end: (
            np.ones((4, 8, 4), np.uint8),
            start,
            start,
        )
        self.os.displays.side_effect = [[DISPLAY], [extra, DISPLAY]]
        self.assert_error("LAYOUT_CHANGED")
        self.os.displays.side_effect = None
        self.os.displays.return_value = [extra]
        self.assert_error("DISPLAY_RECOVERING")
        self.assertEqual(self.cap.safety.reason, "DISPLAY_MISSING")
        self.source.close.assert_called_once()


class WindowSourceTest(TestCase):
    def setUp(self):
        self.library = Mock()
        self.native = self.library.WindowsCapture.return_value
        with patch.dict(sys.modules, {"windows_capture": self.library}):
            self.source = WindowSource(78, 2)
        self.addCleanup(self.source.close)

    def test_copy_on_demand_skip_old_and_unrequested_frames(self):
        self.library.WindowsCapture.assert_called_once_with(
            window_hwnd=78, cursor_capture=False, minimum_update_interval=500
        )
        frame = Mock(timespan=1)
        self.native.frame_handler(frame, None)
        frame.frame_buffer.copy.assert_not_called()

        def start():
            self.native.frame_handler(frame, None)
            frame.frame_buffer.copy.assert_not_called()
            frame.timespan = time.perf_counter_ns() // 100
            self.native.frame_handler(frame, None)
            return Mock()

        self.native.start_free_threaded.side_effect = start
        start_ns = time.perf_counter_ns()
        pixels, captured, received = self.source.next_frame(start_ns - 1000, start_ns + 10**9)
        self.assertIs(pixels, frame.frame_buffer.copy.return_value)
        self.assertEqual(captured, frame.timespan * 100)
        self.assertGreaterEqual(received, start_ns)
        self.native.frame_handler(frame, None)
        frame.frame_buffer.copy.assert_called_once_with(order="C")

    def test_timeout_and_native_close(self):
        now = time.perf_counter_ns()
        with self.assertRaises(LaunchError) as exc:
            self.source.next_frame(now, now)
        self.assertEqual(exc.exception.code, "FRAME_TIMEOUT")
        self.native.closed_handler()
        with self.assertRaises(LaunchError) as exc:
            self.source.next_frame(now, now + 10**9)
        self.assertEqual(exc.exception.code, "CAPTURE_CLOSED")
