"""Continuous observation tests. Do not instantiate a real capture."""

from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from apps.starrail import vision_policy as rail
from apps.wuthering import vision_policy as wu
from ext_intf import LaunchError
from visual_processing.stream import ObservationStream, VisionRequest


class Camera:
    def __init__(self, game, count, origin="REPLAY"):
        self.frames = iter(
            SimpleNamespace(
                frame_id=i,
                window=SimpleNamespace(game=game),
                captured_ns=i * 100,
                received_ns=i * 100 + 1,
                origin=origin,
            )
            for i in range(1, count + 1)
        )

    def read(self):
        return next(self.frames)


class Fake:
    def __init__(self, scenes):
        self.scenes = iter(scenes)
        self.calls = []

    def prepare(self, game):
        self.game = game

    async def process(self, frame, **kw):
        self.calls.append(kw["level"])
        return SimpleNamespace(frame=frame, scene=next(self.scenes), facts={})


class StreamTests(TestCase):
    def make(self, policy, proc, n):
        return ObservationStream.replay(
            policy, lambda: nullcontext(Camera(policy.game, n)), processor=proc
        )

    def test_game_policies(self):
        for scene, expected in [
            ("BATTLE", 2),
            ("RELIC", 2),
            ("DAILY_TRAINING", 2),
            ("UNKNOWN", 2),
            ("WORLD", 2),
        ]:
            self.assertEqual(rail.select(SimpleNamespace(scene=scene)).fps, expected)
        self.assertEqual(rail.select(None), VisionRequest("L3", 2))
        self.assertEqual(wu.select(SimpleNamespace(scene="FIGHT")), VisionRequest("L1", 24))
        self.assertEqual(
            wu.select(SimpleNamespace(scene="CLEAR", facts={"interaction_prompt": False})),
            VisionRequest("L1", 10),
        )
        self.assertEqual(
            wu.select(SimpleNamespace(scene="CLEAR", facts={"interaction_prompt": True})),
            VisionRequest("L3", 2),
        )
        self.assertEqual(wu.select(SimpleNamespace(scene="REWARD_CONFIRM")), VisionRequest("L3", 2))

    def test_only_latest_even_with_slow_consumer(self):
        fake = Fake(["FIGHT", "FIGHT", "FIGHT", "CLEAR"])
        with self.make(wu, fake, 4) as stream:
            stream.thread.join(2)
            self.assertFalse(stream.thread.is_alive())
            self.assertEqual(stream.replaced, 3)
            self.assertEqual(stream.take().observation.frame.frame_id, 4)
            with self.assertRaises(StopIteration):
                stream.take()
        self.assertEqual(fake.calls, ["L3", "L1", "L1", "L1"])

    def test_ia_override_during_ocr_drops_old_result(self):
        started, release = Event(), Event()

        class Slow(Fake):
            async def process(self, frame, **kw):
                if frame.frame_id == 1:
                    started.set()
                    if not release.wait(2):
                        raise RuntimeError("timeout")
                return await super().process(frame, **kw)

        fake = Slow(["FIGHT", "CLEAR"])
        with self.make(wu, fake, 2) as stream:
            self.assertTrue(started.wait(1))
            stream.request(VisionRequest("L3", 2))
            release.set()
            item = stream.take(timeout=2)
            self.assertEqual(item.observation.scene, "CLEAR")
            self.assertEqual(item.request.level, "L3")
            self.assertEqual(stream.cancelled, 1)

    def test_after_receipt_skips_earlier_frames(self):
        with self.make(wu, Fake(["FIGHT"] * 3), 3) as stream:
            self.assertEqual(stream.take(after_ns=200).observation.frame.frame_id, 3)

    def test_no_live_input_via_replay(self):
        with ObservationStream.replay(
            rail, lambda: nullcontext(Camera(rail.game, 1, "WGC")), processor=Fake([])
        ) as stream:
            with self.assertRaises(LaunchError) as err:
                stream.take()
            self.assertEqual(err.exception.code, "STREAM_SOURCE")

    def test_live_stream_rejects_expired_observation(self):
        profile = SimpleNamespace(game=rail.game)
        with (
            patch(
                "visual_processing.stream.FrameCapture",
                return_value=nullcontext(Camera(rail.game, 1, "WGC")),
            ) as capture,
            ObservationStream(profile, rail, processor=Fake(["RELIC"])) as stream,
        ):
            with self.assertRaises(LaunchError) as err:
                stream.take(timeout=0.08, max_age_ms=1)
            self.assertEqual(err.exception.code, "FRAME_TIMEOUT")
            capture.assert_called_once_with(profile, fps=4, realtime=False, reference_1080=True)

    def test_ia_can_resume_scene_policy(self):
        processor = Fake(["RELIC", "BATTLE_RESULT", "WORLD"])
        stream = self.make(rail, processor, 3)
        stream.request(VisionRequest("L3", 2, ("relic", "elements")))
        with stream:
            first = stream.take(timeout=1)
            self.assertEqual(first.request.fields, ("relic", "elements"))
            stream.request(None)
            second = stream.take(timeout=1)
            self.assertEqual(second.request, rail.DETAIL)
            self.assertEqual(stream.take(timeout=1).request, rail.STANDARD)

    def test_stream_errors_propagate(self):
        class Broken(Fake):
            def prepare(self, game):
                raise LaunchError("INVALID_MODEL", "test")

        with self.make(wu, Broken([]), 1) as stream:
            with self.assertRaises(LaunchError) as err:
                stream.take()
            self.assertEqual(err.exception.code, "INVALID_MODEL")

    def test_invalid_request(self):
        with self.assertRaises(ValueError):
            VisionRequest("L1", 31)
        with self.assertRaises(ValueError):
            self.make(rail, Fake([]), 1).request(VisionRequest("L1", 24))
        with self.assertRaises(ValueError):
            ObservationStream(rail, wu)
