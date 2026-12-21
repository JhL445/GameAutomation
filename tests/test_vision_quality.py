"""Synthetic evidence only. No game or private models are needed."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock

from apps.starrail import vision_policy as rail
from apps.vision_review import ReviewInbox, StreamReviewer
from apps.vision_triage import Assessment, Decision, assess_frame, step
from apps.wuthering import vision_policy as wu
from tests.test_visual_control import cv2, frame, np
from visual_processing import VisualProcessor
from visual_processing.levels import Perception
from visual_processing.stream import VisionRequest


def example(game="starrail", scene="UNKNOWN", level="L1"):
    obs = Perception(frame(game=game), scene=scene, detail=level)
    obs.confidence.finish(obs)
    return obs


class Decisions(TestCase):
    def test_same_frame_fallback_stops_on_resolved(self):
        fast = example()
        normal = example(scene="LOGIN_NETWORK_ERROR", level="L3")
        model = AsyncMock()
        model.process.side_effect = [fast, normal]
        case = asyncio.run(assess_frame(model, rail, fast.frame, start=rail.WAIT))
        self.assertEqual(case.decision.kind, "accept")
        self.assertEqual([s["level"] for s in case.steps], ["L1", "L3"])
        self.assertTrue(all(c.args[0] is fast.frame for c in model.process.call_args_list))

    def test_unresolved_after_last_level_goes_to_review(self):
        first = example("wuthering")
        first.requested = ("objects",)
        model = AsyncMock()
        model.process.side_effect = [
            first,
            replace(example("wuthering", level="L2"), requested=first.requested),
            replace(example("wuthering", level="L3"), requested=first.requested),
        ]
        case = asyncio.run(
            assess_frame(model, wu, first.frame, start=VisionRequest("L1", 10, first.requested))
        )
        self.assertEqual(case.decision.kind, "review")
        self.assertEqual([s["level"] for s in case.steps], ["L1", "L2", "L3"])
        self.assertEqual(model.process.call_args_list[-1].kwargs["requested"], ("objects",))

    def test_invalid_policy_cannot_loop(self):
        obs = example()
        policy = SimpleNamespace(
            game="starrail", decide=lambda _: Decision("upgrade", "again", rail.WAIT)
        )
        model = AsyncMock()
        model.process.return_value = obs
        with self.assertRaisesRegex(ValueError, "increase"):
            asyncio.run(assess_frame(model, policy, obs.frame, start=rail.WAIT))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            asyncio.run(assess_frame(model, wu, obs.frame))

    def test_contradiction_is_not_a_normal_scene(self):
        obs = example(scene="WORLD")
        obs.issues.append("conflicting_anchors")
        obs.confidence.finish(obs)
        self.assertEqual(obs.confidence.scene, "low")
        self.assertTrue(obs.confidence.metadata()["ood"]["suspected"])
        self.assertEqual(rail.decide(obs).kind, "upgrade")

    def test_wait_is_not_acceptance(self):
        obs = example(level="L3")
        obs.facts["transition_hint"] = "startup_warning"
        self.assertEqual(rail.decide(obs).kind, "wait")
        self.assertEqual(obs.scene, "UNKNOWN")

    def test_stream_coalesces_and_separates_failures(self):
        inbox = Mock()
        inbox.record.return_value = "queued"
        observer = StreamReviewer(inbox)

        def consume(n, kind="review", session="a"):
            obs = example(level="L3")
            obs.frame = replace(obs.frame, captured_ns=n * 10**9, session_id=session)
            return observer.consume(
                SimpleNamespace(observation=obs, decision=Decision(kind, "same"))
            )

        self.assertIsNone(consume(1))
        self.assertIsNone(consume(1))
        self.assertEqual(consume(2), "queued")
        self.assertIsNone(consume(3))
        self.assertIsNone(consume(4, "accept"))
        self.assertIsNone(consume(5))
        self.assertIsNone(consume(6, session="b"))
        self.assertIsNone(consume(25, session="b"))
        self.assertEqual(consume(26, session="b"), "queued")
        self.assertEqual(inbox.record.call_count, 2)

    def test_wait_deadline_persists_through_upgrades(self):
        inbox = Mock()
        obs = example(level="L3")
        reviewer = StreamReviewer(inbox, wait_seconds=2)
        for i, d in enumerate(
            (
                Decision("wait", "animation"),
                Decision("upgrade", "weak", rail.DETAIL),
                Decision("wait", "animation"),
                Decision("wait", "animation"),
            )
        ):
            obs.frame = replace(obs.frame, captured_ns=i * 10**9)
            reviewer.consume(SimpleNamespace(observation=obs, decision=d))
        inbox.record.assert_called_once()
        self.assertEqual(inbox.record.call_args.args[0].decision.reason, "transition_timeout")


@skipIf(cv2 is None, "needs visual packages")
class Evidence(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.frame = replace(
            frame(), pixels=np.zeros((1080, 1920, 4), dtype=np.uint8), origin="REPLAY"
        )

    def test_strong_cnn_cannot_override_missing_anchor(self):
        net = Mock()
        proc = VisualProcessor(assets=self.root, candidates=net)
        adapter = proc._v2().prepare("starrail")
        adapter.index = Mock()
        for label, reason in (
            ("RELIC", "drop_layout_missing"),
            ("CONFIRM", "ambiguous_dialog"),
            ("LOADING", "loading_anchor_missing"),
            ("BUILD_PLAN", "missing_recommendation_body"),
        ):
            self.frame.pixels.fill(247)
            net.classify.return_value = {
                "label": label,
                "softmax": 0.999,
                "margin": 0.99,
            }
            adapter.index.predict.return_value = (label, 0.999, 0.94)
            obs = asyncio.run(proc.process(self.frame, level="L1"))
            self.assertEqual(obs.scene, "UNKNOWN")
            q = obs.as_dict()["quality"]
            self.assertIn(reason, q["ood"]["reasons"])
            self.assertEqual(q["confidence"]["scene"], "unknown")
            self.assertEqual(q["candidates"]["scene"]["label"], label)
            self.assertFalse(obs.elements)
            self.assertEqual(rail.decide(obs).request.level, "L3")
            self.assertFalse(obs.evidence)
            self.assertIsNone(proc._ocr)

    def test_marker_conflict_is_scoped(self):
        from visual_processing.levels.wuthering import Adapter

        net = Mock()
        net.marker.return_value = {"center_client": [500, 550], "peak_logit": 9}
        net.classify.return_value = {"label": "2"}
        adapter = Adapter.__new__(Adapter)
        adapter.model = Mock()
        adapter.model.score.return_value = 0.95
        fight = example("wuthering", "FIGHT")
        fight.facts["active_slot"] = 2
        adapter.assess(fight, 1, net)
        self.assertEqual(wu.decide(fight).kind, "accept")
        self.assertEqual(fight.confidence.rejected["marker"], "outside_clear_scene")
        self.assertFalse(fight.objects)
        net.classify.return_value = {"label": "1"}
        adapter.assess(fight, 1, net)
        self.assertEqual(wu.decide(fight).kind, "upgrade")
        clear = example("wuthering", "CLEAR")
        clear.objects.append({"center_client": [340, 330]})
        adapter.assess(clear, 1, net)
        self.assertEqual(wu.decide(clear).kind, "upgrade")
        self.assertFalse(clear.objects)

    def test_completed_activity_may_exceed_last_reward(self):
        from visual_processing.levels.wuthering import checked_activity

        for n in (100, 120, 140):
            self.assertEqual(checked_activity(n, True), n)
        self.assertEqual(checked_activity(0, False), 0)
        for bad in (80, -1, 1000, None, True):
            self.assertIsNone(checked_activity(bad, True))

    def test_only_reviewed_samples_are_exported(self):
        inbox = ReviewInbox(self.root)
        obs = Perception(self.frame, detail="L3")
        d = rail.decide(obs)
        a = Assessment(obs, (step(obs, d),), d)
        case = inbox.record(a)
        self.assertEqual(inbox.record(a), case)
        self.assertEqual(len(list(inbox.pending())), 1)
        self.assertEqual(inbox.export("empty.jsonl"), 0)
        req = inbox.request(case)
        key = req["source"]["image_sha256"]
        self.assertEqual(req["source"]["origin"], "REPLAY")
        for sha, labels, author in [
            (key, {"scene": "UNKNOWN", "command": "enter"}, "codex"),
            ("wrong", {"scene": "UNKNOWN"}, "codex"),
            (key, {"scene": "UNKNOWN"}, "prior_annotation"),
        ]:
            with self.assertRaises(ValueError):
                inbox.label(case, sha, labels, author=author, note="manual")
        inbox.label(case, key, {"scene": "UNKNOWN"}, author="codex", note="manual")
        with self.assertRaises(FileExistsError):
            inbox.label(case, key, {"scene": "BATTLE"}, author="external", note="fake")
        self.assertEqual(inbox.export("training.jsonl"), 1)
        row = json.loads((self.root / "training.jsonl").read_text(encoding="utf8"))
        self.assertEqual(row["split"], "development")
        self.assertFalse(list(inbox.pending()))
        (self.root / case / "frame.png").write_bytes(b"altered")
        with self.assertRaises(ValueError):
            inbox.export("second.jsonl")
