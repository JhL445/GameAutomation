"""Synthetic, read-only VI tests. No acquisition or external service is started."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from apps.claude_frame_bridge import selection
from apps.zzz import vision_policy
from ext_intf import FrameBuffer, LaunchError, VisualInterface
from tests.test_vision_stream import Fake
from tests.test_visual_control import GAME, frame
from visual_processing.stream import ObservationStream


def sample(i, **kwargs):
    import numpy as np

    return replace(
        frame(i, game="zzz", **kwargs),
        origin="REPLAY",
        captured_ns=i * 1_000_000_000,
        input_ready=False,
        pixels=np.full((6, 8, 4), i, dtype=np.uint8),
    )


class SelectorTests(TestCase):
    def test_only_specific_anchor_or_newer(self):
        self.assertEqual(selection({"view": "pair", "frame_id": 2}, 2), ("history", "latest"))
        for args in (
            {"frame_id": True},
            {"frame_id": 3},
            {"view": "latest", "frame_id": 2},
            {"view": "all"},
            {"path": "local.png"},
            {"session_id": "other"},
        ):
            with self.assertRaises(ValueError):
                selection(args, 2)


@skipUnless(find_spec("numpy"), "requires vision packages")
class FrameBufferTests(TestCase):
    def test_nonconsuming_and_immutable(self):
        b = FrameBuffer("zzz", origin="REPLAY")
        r = b.reader
        one = sample(1)
        b.publish(one)
        facts = {"stage": [1]}
        b.observe(one, scene="S", level="L3", facts=facts)
        facts["stage"].clear()
        r.get_latest_observation()["facts"]["stage"].append(2)
        self.assertEqual(r.get_latest_observation()["facts"]["stage"], [1])
        one.pixels[:] = 9
        snap = r.get_latest_frame()
        self.assertIsNone(snap.safety)
        self.assertFalse(snap.input_ready)
        with self.assertRaises(ValueError):
            snap.pixels.setflags(write=True)
        self.assertTrue((r.get_frame(1).pixels == 1).all())
        b.publish(sample(2))
        b.publish(sample(3))
        self.assertEqual(r.get_latest_observation()["frame_id"], 1)
        self.assertEqual(r.get_frame_after(one.captured_ns).frame_id, 2)
        self.assertEqual(r.get_frame_after(one.captured_ns, latest=True).frame_id, 3)
        self.assertEqual([f.frame_id for f in r.get_recent_frames(2)], [2, 3])
        with self.assertRaises(LookupError):
            r.get_frame_after(sample(3).captured_ns)
        b.close()
        self.assertTrue(r.closed)
        self.assertIsNone(r.get_latest_observation())
        with self.assertRaises(LookupError):
            r.get_frame(1)

    def test_limits_and_geometry(self):
        for limits in ({"max_bytes": 384}, {"capacity": 2}, {"seconds": 1.2}):
            b = FrameBuffer("zzz", origin="REPLAY", **limits)
            first = sample(1)
            b.publish(first)
            b.observe(first, scene="S", level="L3", facts={})
            b.publish(sample(2))
            b.publish(sample(3))
            self.assertIsNone(b.reader.get_latest_observation())
            self.assertEqual([x.frame_id for x in b.reader.get_recent_frames(4)], [2, 3])
            with self.assertRaises(ValueError):
                b.publish(sample(3))
            b.publish(sample(4, dpi=144))
            with self.assertRaises(LookupError):
                b.reader.get_frame(3)

    def test_source_or_session_change_fails_closed(self):
        two = sample(2)
        for bad in (
            replace(two, session_id="foreign"),
            sample(2, hwnd=100),
            replace(two, origin="WGC"),
            replace(two, input_ready=True),
        ):
            b = FrameBuffer("zzz", origin="REPLAY")
            b.publish(sample(1))
            with self.assertRaises(ValueError):
                b.publish(bad)
            with self.assertRaises(LookupError):
                b.reader.get_latest_frame()

    def test_wakeup_on_data_and_on_close(self):
        b = FrameBuffer("zzz", origin="REPLAY")
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(b.reader.get_frame_after, 0, timeout=2)
            b.publish(sample(1))
            self.assertEqual(task.result(1).frame_id, 1)
            task = pool.submit(b.reader.get_frame_after, 10**10, timeout=2)
            b.close()
            with self.assertRaises(LookupError):
                task.result(1)

    def test_bounded_decision_window_never_substitutes_a_later_frame(self):
        b = FrameBuffer("zzz", origin="REPLAY")
        b.publish(sample(1))
        f = b.share(sample(2))
        b.publish(sample(3))
        with self.assertRaises(ValueError):
            b.reader.window_at(replace(f, session_id="another"))
        cut = f.frames.window_at(f)
        b.close()
        self.assertEqual((cut.prior.frame_id, cut.trigger.frame_id), (1, 2))
        self.assertIsNone(cut.trigger.frames)
        self.assertFalse(cut.trigger.input_ready)
        with self.assertRaises(LookupError):
            cut.get_frame(3)

    def test_vp_and_vi_read_independently(self):
        source = Mock()
        source.read.side_effect = [sample(1), sample(2)]
        with ObservationStream.replay(
            vision_policy,
            lambda: nullcontext(source),
            processor=Fake(["DONE", "DISC_TRAINING"]),
        ) as stream:
            r = stream.frames
            stream.thread.join(2)
            self.assertEqual(r.get_frame(1).frame_id, 1)
            self.assertEqual(r.get_latest_observation()["scene"], "DISC_TRAINING")
            self.assertEqual(stream.take().observation.frame.frame_id, 2)
            self.assertEqual(r.get_latest_frame().frame_id, 2)
        self.assertTrue(r.closed)

    def test_opt_in_and_inactive_live_window(self):
        with patch("ext_intf.visual_interface.FrameCapture") as camera:
            with VisualInterface(GAME) as vi, self.assertRaises(LaunchError):
                _ = vi.frames
            with VisualInterface(GAME, shared=True) as vi:
                r = vi.frames
                camera.return_value.read.side_effect = [
                    replace(frame(i, is_foreground=i == 1), pixels=sample(i).pixels) for i in (1, 2)
                ]
                self.assertTrue(vi.capture().input_ready)
                self.assertFalse(r.get_latest_frame().input_ready)
                vi.capture()
                with self.assertRaises(LookupError):
                    r.get_latest_frame()
            self.assertTrue(r.closed)
