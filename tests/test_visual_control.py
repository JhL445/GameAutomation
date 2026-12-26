"""Offline joint tests. No live process, input, capture or privilege prompt."""

import asyncio
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

import pywintypes

from ext_intf import Frame, LaunchError, Profile, Region, TextLine, WindowInfo, WindowsOCR
from ext_intf.__main__ import capture_frames
from ext_intf.control import InputController, Receipt
from ext_intf.feedback import measure_after
from scripts import probe_starrail as rail

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None

GAME = Profile("starrail", Path("StarRail.exe"), "UnityWndClass", "secondary", "auto", 90)
RECT = (-1920, 600, 0, 1680)
WINDOW = WindowInfo(
    pid=42,
    hwnd=81,
    thread_id=90,
    process_started=12.345,
    window_class="UnityWndClass",
    title="崩坏：星穹铁道",
    window_rect=RECT,
    client_rect=RECT,
    dpi=96,
    is_foreground=True,
    is_minimized=False,
    is_maximized=False,
    has_frame=False,
    game="starrail",
    monitor="DISPLAY2",
    client_size=(1920, 1080),
    dpi_scale=1.0,
    window_mode="fullscreen_like",
    mode_reason="client_matches_monitor",
)


def frame(number=1, **changes):
    now = time.perf_counter_ns()
    return Frame("session", number, replace(WINDOW, **changes), now, now, now, None)


class ControlTest(TestCase):
    def setUp(self):
        self.controller = InputController(GAME)
        self.controller._wm = Mock()
        self.controller._wm.get_info.return_value = WINDOW
        self.controller._invoke = Mock(return_value=0)
        self.levels = dict(controller_integrity=8192, target_integrity=8192, needs_elevation=False)
        levels = patch("ext_intf.control.permissions", return_value=self.levels)
        levels.start()
        self.addCleanup(levels.stop)

    def check_error(self, code, function, *args):
        with self.assertRaises(LaunchError) as exc:
            function(*args)
        self.assertEqual(exc.exception.code, code)

    def test_display_change_blocks_input_and_activation(self):
        self.controller._wm.get_info.return_value = replace(WINDOW, display_epoch=1)
        self.check_error("LAYOUT_CHANGED", self.controller.escape, frame())
        self.check_error("LAYOUT_CHANGED", self.controller.request_foreground, frame(2))
        self.check_error(
            "DISPLAY_RECOVERING", self.controller.escape, replace(frame(3), input_ready=False)
        )
        self.controller._invoke.assert_not_called()

    def test_native_display_race_stops_without_retry(self):
        self.controller._invoke.return_value = 22
        self.check_error("LAYOUT_CHANGED", self.controller.escape, frame())
        self.check_error("FRAME_USED", self.controller.escape, frame())
        self.controller._invoke.assert_called_once()

    def test_zzz_elevated_scope(self):
        self.controller._profile = replace(GAME, game="zzz", executable=Path("ZenlessZoneZero.exe"))
        self.controller._allow_elevation = True
        self.levels.update(target_integrity=12288, needs_elevation=True)
        self.controller._wm.get_info.return_value = replace(WINDOW, game="zzz")
        self.check_error("ACTION_DENIED", self.controller.f4, frame(1, game="zzz"))
        self.check_error("ACTION_DENIED", self.controller.click, frame(2, game="zzz"), 100, 100)
        self.controller._invoke.assert_not_called()
        self.assertTrue(self.controller.escape(frame(3, game="zzz")).elevated_helper)

    def test_local_click_and_one_shot_receipt(self):
        source = frame()
        receipt = self.controller.click(source, 153, 87)
        self.assertEqual(receipt.state, "SENT")
        self.assertGreaterEqual(receipt.completed_ns, source.ready_ns)
        self.assertFalse(receipt.elevated_helper)
        args, elevate = self.controller._invoke.call_args.args
        self.assertFalse(elevate)
        self.assertEqual(args[7:12], ["-1920", "600", "1920", "1080", "96"])
        self.assertEqual(args[-2:], ["153", "87"])
        self.check_error("FRAME_USED", self.controller.escape, source)
        self.controller._invoke.assert_called_once()

    def test_f4_is_a_distinct_single_use_action(self):
        source = frame()
        receipt = self.controller.f4(source)
        self.assertEqual(receipt.action, "f4")
        self.assertEqual(self.controller._invoke.call_args.args[0][0], "f4")
        self.check_error("FRAME_USED", self.controller.escape, source)
        self.controller._invoke.assert_called_once()

    def test_click_rejects_invalid_coordinates(self):
        for x, y in [(-1, 2), (0, 1080), (1920, 2), (False, 10), (3.0, 1)]:
            with self.assertRaises(ValueError):
                self.controller.click(frame(), x, y)
        self.controller._invoke.assert_not_called()

    def test_focus_and_geometry_must_match_now_and_when_captured(self):
        self.check_error("NOT_FOREGROUND", self.controller.escape, frame(is_foreground=False))
        for n, (changes, code) in enumerate(
            [
                (dict(is_foreground=False), "NOT_FOREGROUND"),
                (dict(dpi=168), "WINDOW_MOVING"),
                (dict(is_minimized=True), "WINDOW_MOVING"),
                (dict(hwnd=12), "STALE_WINDOW"),
                (dict(process_started=19), "STALE_WINDOW"),
                (dict(client_rect=(0, 0, 1920, 1080)), "WINDOW_MOVING"),
            ],
            2,
        ):
            self.controller._wm.get_info.return_value = replace(WINDOW, **changes)
            self.check_error(code, self.controller.escape, frame(n))
        self.controller._wm.get_info.return_value = WINDOW
        self.check_error("FRAME_USED", self.controller.escape, frame(2))
        self.controller._invoke.assert_not_called()

    @patch("ext_intf.control.win32gui.SetForegroundWindow")
    def test_request_foreground_verifies_target_and_invalidates_old_frames(self, activate):
        behind = frame(is_foreground=False)
        prior = frame(2)
        self.controller._wm.get_info.side_effect = [behind.window, WINDOW]
        self.assertEqual(self.controller.request_foreground(behind), WINDOW)
        activate.assert_called_once_with(WINDOW.hwnd)
        self.controller._invoke.assert_not_called()
        self.check_error("STALE_FRAME", self.controller.f4, prior)
        self.controller._wm.get_info.side_effect = None
        self.controller.request_foreground(frame(3))
        activate.assert_called_once()
        self.assertEqual(self.controller.f4(frame(4)).state, "SENT")

    @patch("ext_intf.control.win32gui.SetForegroundWindow")
    def test_foreground_declined_or_changed_target_does_not_retry(self, activate):
        behind = frame(is_foreground=False)
        self.controller._wm.get_info.return_value = behind.window
        activate.side_effect = pywintypes.error(0, "SetForegroundWindow", "denied")
        self.check_error("NOT_FOREGROUND", self.controller.request_foreground, behind)
        activate.assert_called_once()
        activate.reset_mock(side_effect=True)
        self.controller._wm.get_info.side_effect = [behind.window, replace(WINDOW, hwnd=92)]
        self.check_error(
            "STALE_WINDOW", self.controller.request_foreground, frame(2, is_foreground=False)
        )
        activate.assert_called_once()
        self.controller._invoke.assert_not_called()

    @patch("ext_intf.control.win32gui.SetForegroundWindow")
    def test_foreground_rejects_wrong_source_and_unconfirmed_switch(self, activate):
        target = frame(is_foreground=False)
        self.check_error(
            "REPLAY_FRAME", self.controller.request_foreground, replace(target, origin="REPLAY")
        )
        self.controller._wm.get_info.return_value = replace(target.window, process_started=7)
        self.check_error("STALE_WINDOW", self.controller.request_foreground, target)
        self.controller._wm.get_info.return_value = replace(target.window, is_minimized=True)
        self.check_error("WINDOW_MOVING", self.controller.request_foreground, target)
        activate.assert_not_called()
        self.controller._wm.get_info.return_value = target.window
        with patch("ext_intf.control.time.monotonic", side_effect=[0, 1]):
            self.check_error("NOT_FOREGROUND", self.controller.request_foreground, target)
        activate.assert_called_once()
        self.controller._invoke.assert_not_called()

    def test_stale_frame_or_invalid_handle(self):
        self.check_error("STALE_FRAME", self.controller.escape, replace(frame(), captured_ns=0))
        self.controller._wm.is_valid.return_value = False
        self.check_error("STALE_WINDOW", self.controller.escape, frame(2))
        self.controller._invoke.assert_not_called()

    def test_elevation_only_by_opt_in_for_known_game_and_entry_region(self):
        self.levels.update(target_integrity=12288, needs_elevation=True)
        self.check_error("NEED_ELEVATION", self.controller.escape, frame())
        self.controller._allow_elevation = True
        self.check_error("ACTION_DENIED", self.controller.click, frame(2), 144, 1024)
        self.controller._profile = replace(GAME, game="other")
        self.check_error("ACTION_DENIED", self.controller.escape, frame(3))
        self.controller._profile = GAME
        self.controller._invoke.assert_not_called()
        self.assertTrue(self.controller.click(frame(4), 960, 1015).elevated_helper)
        self.assertTrue(self.controller._invoke.call_args.args[1])

    def test_unknown_permissions_stop_without_prompt(self):
        self.controller._allow_elevation = True
        self.levels.update(target_integrity=None, needs_elevation=None)
        self.check_error("INTEGRITY_UNKNOWN", self.controller.escape, frame())
        self.controller._invoke.assert_not_called()

    def test_failed_native_action_is_not_retried(self):
        for n, (status, code) in enumerate(
            [
                (13, "NOT_FOREGROUND"),
                (14, "STALE_FRAME"),
                (16, "POINT_BLOCKED"),
                (18, "RELEASE_FAILED"),
                (19, "FOCUS_LOST_AFTER_SEND"),
                (99, "INPUT_UNCERTAIN"),
            ]
        ):
            self.controller._invoke.return_value = status
            self.check_error(code, self.controller.escape, frame(n))
            self.check_error("FRAME_USED", self.controller.escape, frame(n))
        self.assertEqual(self.controller._invoke.call_count, 6)

    def test_focus_helper_does_not_send_gestures_or_reuse_old_frames(self):
        behind = frame(is_foreground=False)
        self.controller._wm.get_info.side_effect = [behind.window, WINDOW]
        self.assertEqual(self.controller.request_foreground(behind, via_helper=True), WINDOW)
        self.controller._invoke.assert_called_once()
        args, _ = self.controller._invoke.call_args.args
        self.assertEqual((args[0], args[-2:]), ("focus", ["0", "0"]))
        self.check_error("STALE_FRAME", self.controller.escape, behind)

    def test_focus_helper_respects_elevation_and_failure(self):
        behind = frame(is_foreground=False)
        self.controller._wm.get_info.return_value = behind.window
        self.levels["needs_elevation"] = True
        with self.assertRaises(LaunchError) as error:
            self.controller.request_foreground(behind, via_helper=True)
        self.assertEqual(error.exception.code, "NEED_ELEVATION")
        self.controller._invoke.assert_not_called()
        self.levels["needs_elevation"] = False
        self.controller._invoke.return_value = 13
        with self.assertRaises(LaunchError) as error:
            self.controller.request_foreground(frame(2, is_foreground=False), via_helper=True)
        self.assertEqual(error.exception.code, "NOT_FOREGROUND")
        self.controller._invoke.assert_called_once()

    def test_cancelled_windows_prompt(self):
        control = InputController(GAME)
        control._folder, control._exe = Mock(), Path("mock.exe")
        with patch(
            "ext_intf.control.shell.ShellExecuteEx",
            side_effect=pywintypes.error(1223, "ShellExecuteEx", "cancelled"),
        ) as execute:
            self.check_error("CANCELLED", control._invoke, [], True)
            self.assertEqual(execute.call_args.kwargs["lpVerb"], "runas")


class VisualTest(TestCase):
    def test_ocr_boxes_return_to_client_coordinates(self):
        boxes = [
            SimpleNamespace(bounding_rect=SimpleNamespace(x=x, y=2.8, width=10.5, height=5.5))
            for x in (1.1, 16)
        ]
        lines = [SimpleNamespace(text=" 任 务 ", words=boxes), SimpleNamespace(text="", words=[])]
        self.assertEqual(
            WindowsOCR._lines((100, 80, 120, 92), lines, 2), [TextLine("任 务", (100, 81, 114, 85))]
        )

    def test_missing_ocr_library_does_not_block_plain_capture(self):
        with patch.dict(sys.modules, {"winrt.windows.media.ocr": None}):
            with self.assertRaises(LaunchError) as exc:
                WindowsOCR()
            self.assertEqual(exc.exception.code, "OCR_UNAVAILABLE")
            with patch("ext_intf.__main__.FrameCapture") as cls:
                cls.return_value.__enter__.return_value.read.return_value = frame()
                args = SimpleNamespace(fps=1, count=1, ocr=False, roi=None, output=None)
                result = capture_frames(GAME, args)
            self.assertNotIn("analysis", result["frames"][0])

    @skipIf(np is None, "Optional capture environment")
    def test_cli_records_ocr_settings_and_returns_boxes_on_original_frame(self):
        args = SimpleNamespace(
            fps=2,
            count=1,
            ocr=True,
            roi=[5, 4, 18, 12],
            output=None,
            scale=3,
            threshold=190,
            invert=True,
        )
        f = replace(frame(), pixels=np.zeros((18, 20, 4), np.uint8))
        line = TextLine("开 拓 等 级 70", (6, 5, 15, 11))
        with (
            patch("ext_intf.__main__.FrameCapture") as cls,
            patch("ext_intf.__main__.WindowsOCR") as ocr,
        ):
            cls.return_value.__enter__.return_value.read.return_value = f
            ocr.return_value.read = AsyncMock(return_value=[line])
            data = capture_frames(GAME, args)["frames"][0]["analysis"]
            ocr.return_value.read.assert_awaited_once_with(
                Region(f, tuple(args.roi)), scale=3, threshold=190, invert=True
            )
        self.assertEqual(data["lines"][0]["box_client"], line.box_client)
        self.assertEqual(data["ocr"]["threshold"], 190)
        self.assertEqual(data["session_id"], f.session_id)
        self.assertGreaterEqual(data["ocr_ms"], 0)

    @skipIf(np is None, "Optional capture environment")
    def test_region_is_same_frame_and_preview_is_crop_only(self):
        pixels = np.arange(18 * 20 * 4, dtype=np.uint8).reshape(18, 20, 4)
        pixels.flags.writeable = False
        f = replace(frame(), pixels=pixels)
        roi = Region(f, (2, 4, 15, 12))
        self.assertTrue(np.shares_memory(roi.pixels, pixels))
        self.assertFalse(roi.pixels.flags.writeable)
        np.testing.assert_array_equal(roi.pixels, pixels[4:12, 2:15])
        self.assertEqual(roi.to_client(12, 7), (14, 11))
        with self.assertRaises(ValueError):
            roi.to_client(13, 0)
        for bad in [(1, 0, 1, 2), (-1, 2, 12, 4), (0, 1, 21, 12), (0.5, 0, 2, 3)]:
            with self.assertRaises(ValueError):
                Region(f, bad)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.capture.png"
            roi.save_preview(path, [TextLine("Menu", (5, 6, 10, 9))])
            image = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(image.shape, (8, 13, 3))
            self.assertEqual(tuple(image[2, 3]), (80, 230, 90))
            with self.assertRaises(FileExistsError):
                roi.save_preview(path)

    @skipIf(np is None, "Optional capture environment")
    def test_action_requires_later_source_and_callback_and_same_geometry(self):
        before = replace(frame(), pixels=np.zeros((5, 8, 4), dtype=np.uint8))
        receipt = Receipt("session", 1, "escape", before.ready_ns + 1, False)
        after = replace(
            before,
            pixels=before.pixels + 20,
            frame_id=2,
            received_ns=before.ready_ns + 10,
            captured_ns=before.ready_ns + 11,
        )
        a, b = Region.full(before), Region.full(after)
        self.assertEqual(measure_after(receipt, a, b)["mean_abs_change"], 20.0)
        for change in (
            dict(frame_id=1),
            dict(session_id="other"),
            dict(received_ns=receipt.completed_ns),
            dict(captured_ns=before.captured_ns),
            dict(window=replace(WINDOW, dpi=168)),
            dict(window=replace(WINDOW, pid=123)),
        ):
            with self.assertRaises(LaunchError):
                measure_after(receipt, a, Region.full(replace(after, **change)))
        with self.assertRaises(LaunchError):
            measure_after(replace(receipt, frame_id=2), a, b)
        with self.assertRaises(LaunchError):
            measure_after(receipt, a, Region(after, (1, 1, 4, 4)))


class ProbeTest(TestCase):
    """Simulate observations, keeping menu recognition and sequencing real."""

    def setUp(self):
        self.control = Mock()
        self.capture = Mock()
        self.ocr = Mock()
        self.ocr.read = self.read
        printer = patch("builtins.print")
        measure = patch.object(rail, "measure_after", return_value={"mean_abs_change": 7})
        # This sequence uses OCR-only mocks without a pixel buffer.
        loading = patch("ext_intf.games.starrail._loading", return_value=False)
        loading.start()
        self.addCleanup(loading.stop)
        spinner = patch("ext_intf.games.starrail.has_spinner", return_value=False)
        spinner.start()
        self.addCleanup(spinner.stop)
        self.enterContext(
            patch("visual_processing.games.starrail.party_world_hud", return_value=False)
        )
        self.messages = printer.start()
        self.addCleanup(printer.stop)
        measure.start()
        self.addCleanup(measure.stop)
        self.control.escape.side_effect = lambda f: Receipt(
            f.session_id, f.frame_id, "escape", f.ready_ns, True
        )

    async def read(self, region, **kwargs):
        scene = self.scenes[region.frame.frame_id - 1]
        words = {}
        if scene in ("world", "conflict"):
            words.update({rail.AREA: "朝 露 公 馆", rail.HUD: "状态效果 U"})
        if scene in ("menu", "conflict"):
            words.update(
                {
                    rail.ROW: "编队 背包 任务 游戏工具",
                    rail.ASSIGNMENTS: "委托",
                    rail.LEVEL: "开拓等级 7 0",
                }
            )
        return [TextLine(words[region.rect], region.rect)] if region.rect in words else []

    def run_probe(self, scenes, *, readonly=False):
        self.scenes = scenes
        self.capture.read.side_effect = [
            replace(
                frame(i, is_foreground=scene != "away"),
                pixels=SimpleNamespace(shape=(1080, 1920, 4)),
            )
            for i, scene in enumerate(scenes, 1)
        ]
        asyncio.run(
            rail.probe(self.capture, self.ocr, None if readonly else self.control, "朝露公馆")
        )

    def test_two_consecutive_frames_required_per_transition(self):
        self.run_probe(["world", "world", "menu", "conflict", "menu", "menu", "world", "world"])
        self.assertEqual(
            [call.args[0].frame_id for call in self.control.escape.call_args_list], [2, 6]
        )
        self.assertIn('"level": 70', self.messages.call_args_list[1].args[0])

    def test_initial_background_requests_target_then_checks_two_new_frames(self):
        self.run_probe(["away", "world", "world", "menu", "menu", "world", "world"])
        self.control.request_foreground.assert_called_once()
        self.assertEqual(self.control.request_foreground.call_args.args[0].frame_id, 1)
        self.assertEqual([c.args[0].frame_id for c in self.control.escape.call_args_list], [3, 5])

    def test_read_only_and_failed_activation_do_not_send_input(self):
        self.run_probe(["world"], readonly=True)
        self.control.request_foreground.assert_not_called()
        self.control.request_foreground.side_effect = LaunchError("NOT_FOREGROUND", "test")
        with self.assertRaises(LaunchError):
            self.run_probe(["away"])
        self.control.request_foreground.assert_called_once()
        self.control.escape.assert_not_called()

    def test_no_second_escape_for_ambiguous_menu_or_lost_focus(self):
        for scenes, code in [
            (["world", "world"] + ["menu", "conflict"] * 4, "UNVERIFIED"),
            (["world", "world", "menu", "away"], "NOT_FOREGROUND"),
        ]:
            self.control.reset_mock()
            with self.assertRaises(LaunchError) as error:
                self.run_probe(scenes)
            self.assertEqual(error.exception.code, code)
            self.control.escape.assert_called_once()

    def test_initial_mismatch_and_read_only_mode_do_not_send(self):
        self.run_probe(["menu"], readonly=True)
        with self.assertRaises(LaunchError):
            self.run_probe(["world", "unknown"])
        self.control.escape.assert_not_called()
