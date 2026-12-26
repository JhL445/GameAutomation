"""Real-time depth recovery must not promote a single exposure to a pair."""

import asyncio
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import AsyncMock, Mock

from apps.field_tracking import SeekReader
from apps.genshin.agent import tree_direction
from apps.node_control import Locator, profile
from apps.paired_control import PairGate
from apps.vision_triage import assess_frame
from tests.test_field_nodes import picture
from tests.test_vision_stream import Camera
from visual_processing.stream import ObservationStream


def seen(game, scene, level, n=1, **facts):
    o = picture(game, scene, n, at=n / 10, **facts)
    o.detail = level
    return o


class TrackingLevels(TestCase):
    def test_gallery_camera_sweep_requires_two_confirmed_victory_exposures(self):
        from apps.nte.vision_policy import search_pair

        for opt_in, problem in ((True, False), (False, False), (True, True)):
            gate = PairGate("nte")
            gate.expected = frozenset({"VICTORY", "LOOT"})
            frames = [seen("nte", "VICTORY", "L3", i) for i in (1, 2)]
            for o in frames:
                o.issues.append("marker_occluded")
            if problem:
                frames[0].issues.append("ambiguous_banner")
            kwargs = {"search_pair": search_pair} if opt_in else {}
            self.assertEqual(gate.feed(frames[0], **kwargs), "confirm")
            result = gate.feed(frames[1], **kwargs)
            if opt_in and not problem:
                self.assertEqual(result, "verified")
                self.assertEqual(gate.locator.current, "seek.VICTORY")
                self.assertTrue(gate.last.evidence["search_only"])
                self.assertNotIn("marker", gate.last.facts)
            else:
                self.assertNotEqual(result, "verified")

    def test_continuous_stream_only_raises_depth_while_target_is_lost(self):
        policy = profile("wuthering").policy
        calls = []

        class CameraVP:
            def prepare(self, game):
                pass

            async def process(self, frame, *, level, requested, temporal):
                calls.append(level)
                o = seen("wuthering", "CLEAR", level, frame.frame_id, interaction_prompt=False)
                o.frame = frame
                if frame.frame_id in (2, 4, 5):
                    o.issues.append("marker_unobserved")
                else:
                    o.objects.append({"type": "reward_chest_marker", "center_client": [900, 428]})
                return o

        with ObservationStream.replay(
            policy, lambda: nullcontext(Camera("wuthering", 7)), processor=CameraVP()
        ) as stream:
            stream.thread.join(3)
            self.assertFalse(stream.thread.is_alive())
            self.assertIsNone(stream.error)
        self.assertEqual(calls, ["L3", "L1", "L2", "L1", "L2", "L3", "L1"])

    def test_replay_locator_uses_game_retry_then_returns_to_fast(self):
        loc = Locator("wuthering")
        loc.request = loc.config.policy.SEEK
        lost = seen("wuthering", "CLEAR", "L1", interaction_prompt=False)
        lost.issues.append("marker_unobserved")
        found = seen("wuthering", "CLEAR", "L2", interaction_prompt=False)
        found.objects = [{"type": "reward_chest_marker", "center_client": [902, 452]}]
        vp = AsyncMock()
        vp.process.side_effect = [lost, found]
        a = asyncio.run(loc.read(vp, lost.frame))
        self.assertEqual([s["level"] for s in a.steps], ["L1", "L2"])
        self.assertEqual(loc.observe(a.observation, a.decision).node, "C4.seek")
        self.assertEqual(loc.request, loc.config.policy.SEEK)
        self.assertEqual(loc.observe(a.observation, a.decision).status, "stale")

    def test_unresolved_chest_never_steers(self):
        vp, steer, trace = AsyncMock(), Mock(), Mock()
        samples = [
            seen("wuthering", "CLEAR", level, interaction_prompt=False)
            for level in ("L1", "L2", "L3")
        ]
        for o in samples:
            o.issues.append("marker_unobserved")
        vp.process.side_effect = samples
        reader = SeekReader("wuthering", steer, processor=vp)
        self.assertIsNone(asyncio.run(reader.read(samples[0].frame, 0, trace)))
        self.assertEqual(trace.append.call_args.kwargs["levels"], ["L1", "L2", "L3"])
        self.assertEqual(reader.last.decision.kind, "review")
        steer.assert_not_called()

    def test_tree_scan_only_after_clear_and_detail(self):
        vp = AsyncMock()
        reader = SeekReader("genshin", tree_direction, processor=vp)
        scenes = [
            seen("genshin", "SEEK", level, interaction_prompt=False) for level in ("L1", "L2", "L3")
        ]
        vp.process.side_effect = scenes
        self.assertEqual(
            asyncio.run(reader.read(scenes[0].frame, 0, Mock())), ("SCAN", "field_right")
        )
        self.assertEqual(vp.process.await_count, 3)
        banner = seen("genshin", "CLEAR", "L1", 2)
        vp.process.side_effect = [banner]
        self.assertIsNone(asyncio.run(reader.read(banner.frame, 1, Mock())))

    def test_souvenir_recovery_requires_two_frames(self):
        gate = PairGate("nte")
        vp = AsyncMock()
        lost = seen("nte", "VICTORY", "L1")
        lost.issues.append("marker_occluded")
        first = seen("nte", "VICTORY", "L2", marker=[912, 552])
        second = seen("nte", "VICTORY", "L1", 2, marker=[914, 550])
        vp.process.side_effect = [lost, first, second]
        checks = []
        result = asyncio.run(
            gate.inspect(
                vp, [lost.frame, second.frame], request=gate.policy.SEEK, record=checks.append
            )
        )
        self.assertEqual(result, "verified")
        self.assertEqual([[s["level"] for s in a.steps] for a in checks], [["L1", "L2"], ["L1"]])
        self.assertIs(gate.last, second)
        self.assertEqual(gate.locator.request, gate.policy.SEEK)

    def test_occluded_souvenir_stays_still_and_does_not_resume_fight(self):
        policy = profile("nte").policy
        samples = [seen("nte", "VICTORY", level) for level in ("L1", "L2", "L3")]
        for o in samples:
            o.issues.append("marker_occluded")
        vp = AsyncMock()
        vp.process.side_effect = samples
        result = asyncio.run(assess_frame(vp, policy, samples[0].frame, start=policy.SEEK))
        self.assertEqual(result.decision.kind, "wait")
        self.assertEqual(result.decision.usable_facts(result.observation), {})
        self.assertEqual(vp.process.await_count, 3)

    def test_confirmed_ui_never_takes_tracking_detour(self):
        for game, scene in (
            ("wuthering", "CLEAR"),
            ("genshin", "TREE"),
            ("nte", "LOOT"),
            ("zzz", "DISC_RESULT"),
        ):
            p = profile(game).policy
            o = seen(game, scene, "L1", interaction_prompt=True)
            self.assertEqual(p.decide(o).request.level, "L3")
            self.assertEqual(p.select(None).level, "L3")

    def test_combat_weak_read_rechecks_l2_only_as_needed(self):
        for game, scene in (
            ("wuthering", "FIGHT"),
            ("genshin", "FIGHT"),
            ("nte", "FIGHT"),
            ("zzz", "DISC_CHARGED"),
        ):
            p = profile(game).policy
            o = seen(game, scene, "L1")
            o.issues.append("slot_unconfirmed")
            self.assertEqual(p.decide(o).request.level, "L2")
            o.detail = "L2"
            self.assertEqual(p.decide(o).request.level, "L3")
            o.issues.clear()
            self.assertEqual(p.select(o).level, "L1")
