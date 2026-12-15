"""No live window, helper or input."""

from dataclasses import replace
from time import perf_counter_ns
from unittest import TestCase
from unittest.mock import Mock, patch
import struct

from ext_intf import FrameCapture, LaunchError, load_profile
from ext_intf.control import Command, InputController
from ext_intf.reflex import PreparedGesture
from ext_intf.stream import LatestStream
from tests.test_visual_control import frame


class ReflexTest(TestCase):
    def setUp(self):
        self.profile = load_profile("zzz")
        self.ctrl = InputController(self.profile)
        self.base = frame(game="zzz")
        self.ctrl._wm = Mock()
        self.ctrl._wm.get_info.return_value = self.base.window

    def test_explicit_high_rate(self):
        FrameCapture(self.profile, fps=30, realtime=True)
        with self.assertRaises(ValueError):
            FrameCapture(self.profile, fps=30)
        with self.assertRaises(ValueError):
            FrameCapture(self.profile, fps=31, realtime=True)

    def test_stream_drops_stale_and_blocks_on_error(self):
        cam = LatestStream(self.profile, lambda f: f)
        cam.pending = self.base, 1
        self.assertEqual(cam.take()[1], 1)
        cam.pending = self.base, 2
        with self.assertRaises(LaunchError):
            cam.take(after_ns=self.base.captured_ns, timeout=0)
        cam.pending = self.base, 3
        cam.error = LaunchError("LOST", "lost")
        with self.assertRaisesRegex(LaunchError, "lost"):
            cam.take()

    def prepare(self):
        with patch("ext_intf.reflex.ThreadPoolExecutor") as pool:
            result = pool.return_value.submit.return_value
            result.done.return_value = False
            result.result.return_value = True
            armed = PreparedGesture(self.ctrl, self.base, "zzz_next")
            self.addCleanup(armed.close)
            armed.signal[0] = 1
            return armed

    def test_approved_fresh_single_press(self):
        armed = self.prepare()
        f = frame(2, game="zzz")
        cmd = Command.for_frame(f, "zzz_next")
        armed.perform(f, cmd)
        self.assertEqual(armed.signal[0], 2)
        self.assertEqual(struct.unpack_from("<q", armed.signal, 8)[0], f.captured_ns)
        with self.assertRaises(LaunchError):
            armed.perform(f, cmd)

    def test_denied_inputs(self):
        for key in ("click_element", "escape", "f2", "xxx"):
            with self.assertRaises(LaunchError):
                PreparedGesture(self.ctrl, self.base, key)
        armed = self.prepare()
        f = frame(2, game="zzz")
        for invalid in (
            self.base,
            replace(f, origin="replay"),
            replace(f, session_id="changed"),
            replace(f, input_ready=False),
            replace(f, window=replace(f.window, is_foreground=False)),
        ):
            with self.assertRaises(LaunchError):
                armed.perform(invalid, Command.for_frame(invalid, "zzz_next"))
            self.assertEqual(armed.signal[0], 1)
        with self.assertRaises(LaunchError):
            armed.perform(f, Command.for_frame(f, "zzz_special"))
        self.assertEqual(armed.signal[0], 1)

    def test_expired_frame_is_never_released(self):
        armed = self.prepare()
        f = frame(2, game="zzz")
        with patch("time.perf_counter_ns", return_value=perf_counter_ns() + 151_000_000):
            with self.assertRaises(LaunchError):
                armed.perform(f, Command.for_frame(f, "zzz_next"))
        self.assertEqual(armed.signal[0], 1)
