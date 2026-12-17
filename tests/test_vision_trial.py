"""No live windows. Check the boundaries between the IA, observer and input probe."""

import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from apps.starrail import vision_route as rail
from apps.vision_triage import Decision
from apps.vision_trial import AttemptBudget, Move, Plan
from apps.wuthering import vision_route as wu
from ext_intf import LaunchError
from scripts import index_vision_live as archive
from scripts.probe_vision_live import guard, identity, metrics
from tests.test_vision_quality import example
from visual_processing import trace
from visual_processing.levels.starrail import train_supply
from visual_processing.levels.wuthering import material_counter
from visual_processing.stream import VisionRequest


def item(n, kind="accept", scene="ENTRY", level="L2", seconds=None):
    obs = example("wuthering", scene, level)
    obs.frame = replace(
        obs.frame,
        frame_id=n,
        input_ready=True,
        captured_ns=int((seconds if seconds is not None else n * 0.4) * 1e9),
    )
    obs.elements = [{"id": "enter", "box_client": [956, 1008, 964, 1016]}]
    d = Decision(kind, "test", wu.policy.STANDARD if kind == "upgrade" else None)
    return SimpleNamespace(observation=obs, decision=d, request=VisionRequest(level, 3))


class VisionTrial(TestCase):
    def test_confirm_at_same_depth_when_l1_cannot_recognize_login(self):
        budget = AttemptBudget("entry", wu.PLANS["entry"], 0)
        weak = item(3, "upgrade", "UNKNOWN", "L1")
        self.assertEqual(budget.update(weak, None), "upgrade")
        ok = item(4)
        m = wu.decide("entry", ok.observation, ok.decision)
        self.assertEqual(budget.update(ok, m), "confirm")
        self.assertEqual(budget.next_request(ok, "confirm"), wu.policy.STANDARD)
        self.assertEqual(budget.update(item(5), m), "ready")
        self.assertEqual(budget.attempts, 0)

    def test_stale_and_nonconsecutive_frames_cannot_confirm(self):
        budget = AttemptBudget("entry", wu.PLANS["entry"], 0)
        move = Move("enter", "world", "click_element", (950, 990, 970, 1010))
        for n, result in [(4, "confirm"), (4, "stale"), (7, "confirm"), (8, "ready")]:
            self.assertEqual(budget.update(item(n), move), result)
        self.assertEqual(budget.update(item(9, seconds=9), move), "confirm")

    def test_only_completed_attempts_count_and_timeout_overrides_wait(self):
        budget = AttemptBudget("guide", Plan(wu.policy.STANDARD, grace=1, timeout=8), 0)
        for n, sec, kind, expected in [
            (1, 0.5, "review", "settle"),
            (2, 1, "upgrade", "upgrade"),
            (3, 1.2, "wait", "wait"),
            (4, 2, "review", "retry"),
            (5, 2.3, "review", "settle"),
            (6, 4, "review", "retry"),
            (7, 6, "review", "exhausted"),
            (8, 8, "wait", "timeout"),
        ]:
            self.assertEqual(budget.update(item(n, kind, seconds=sec), None), expected)
        self.assertEqual(budget.attempts, 3)

    def test_backoff_and_retry_keep_scope(self):
        b = AttemptBudget("world", wu.PLANS["world"], 0)
        s = item(3, "wait", "UNKNOWN", "L3")
        s.request = VisionRequest("L3", 2, ("activity",))
        self.assertIsNone(b.next_request(s, "wait"))
        self.assertIsNone(b.next_request(s, "wait"))
        self.assertEqual(b.next_request(s, "wait"), VisionRequest("L3", 1, ("activity",)))
        self.assertEqual(b.next_request(s, "retry"), s.request)

    def test_monthly_card_requires_exact_two_prompts_and_correct_phase(self):
        for lines, expected in [
            (("列车补给剩余:31天", "点击领取今日补给", "点击领取今日补给"), True),
            (("列车补给剩余:0天", "", ""), False),
            (("列车补给剩余:31天", "点击购买", "点击领取今日补给"), False),
        ]:
            obs = example(scene="TRAIN_SUPPLY", level="L2")
            reader = SimpleNamespace(result=obs, text=AsyncMock(side_effect=lines))
            asyncio.run(train_supply(reader))
            obs.confidence.finish(obs)
            d = rail.policy.decide(obs)
            self.assertEqual(bool(rail.decide("world", obs, d)), expected)
            self.assertIsNone(rail.decide("supply_result", obs, d))

    def test_menu_navigation_only_on_intended_target(self):
        obs = example("wuthering", "TRAINING_TARGET", "L2")
        obs.requested = ("elements", "scene")
        d = wu.policy.decide(obs)
        self.assertEqual(d.kind, "accept")
        self.assertIsNone(wu.decide("guide", obs, d))
        obs.elements = [{"id": "daily_tab", "box_client": (68, 188, 76, 196)}]
        self.assertEqual(wu.decide("guide", obs, d).destination, "daily")
        self.assertIsNone(wu.decide("guide", obs, Decision("review", "issue")))
        self.assertIsNone(wu.decide("training", obs, d))

    def test_normal_and_enlarged_guide_icon_do_not_lower_threshold(self):
        import cv2
        import numpy as np

        from visual_processing.games.field import Templates
        from visual_processing.levels.wuthering import training_tab_visible

        model = Templates.__new__(Templates)
        icon = np.random.default_rng(8).integers(0, 256, (62, 62, 3), dtype=np.uint8)
        model.templates = {"TRAINING_TAB": [((22, 147, 53, 178), icon)]}
        q = example("wuthering", "DAILY", "L3").confidence
        im = np.zeros((1080, 1920, 4), dtype=np.uint8)
        self.assertFalse(training_tab_visible(model, im, q))
        im[294:356, 44:106, :3] = icon
        self.assertTrue(training_tab_visible(model, im, q))
        im[291:359, 41:109, :3] = cv2.resize(icon, (68, 68))
        self.assertTrue(training_tab_visible(model, im, q))
        self.assertGreater(q.scores["training_tab_ncc"], 0.98)
        im[291:359, 41:109, :3] = 255 - im[291:359, 41:109, :3]
        self.assertFalse(training_tab_visible(model, im, q))

    def test_missing_training_tab_is_not_an_action_even_with_activity(self):
        obs = example("wuthering", "DAILY", "L3")
        obs.facts["activity"] = 0
        self.assertIsNone(wu.decide("detail", obs, wu.policy.decide(obs)))
        obs.elements = [{"id": "training_tab", "box_client": [70, 324, 78, 332]}]
        self.assertEqual(wu.decide("detail", obs, wu.policy.decide(obs)).destination, "training")
        obs.elements *= 2
        self.assertIsNone(wu.decide("detail", obs, wu.policy.decide(obs)))

    def test_counter_needs_two_agreeing_fractions_and_expected_denominator(self):
        import numpy as np

        f = SimpleNamespace(pixels=np.zeros((40, 60, 4), dtype=np.uint8))
        for lines, value in [
            (("7/46", "7/46", ""), 7),
            (("7/46", "7/46", "1/46"), None),
            (("7/46", "7/46", "7/45"), None),
            (("7/46", "?/46", ""), None),
        ]:
            ocr = SimpleNamespace(
                read=AsyncMock(side_effect=[[SimpleNamespace(text=t)] for t in lines])
            )
            reader = SimpleNamespace(result=SimpleNamespace(frame=f), ocr=ocr)
            self.assertEqual(asyncio.run(material_counter(reader, (1, 2, 14, 12), 46)), value)

    def test_identity_is_enough_to_defer_inventory_not_to_authorize_input(self):
        obs = example("wuthering", "TRAINING_TARGET", "L3")
        obs.facts.update(target_name="test", target={"name": "test", "gold": None})
        obs.confidence.fields.update(target_name="high", target="low")
        obs.issues.append("material_count_unverified")
        d = wu.policy.decide(obs)
        self.assertEqual(d.kind, "partial")
        self.assertEqual(d.usable_facts(obs), {"target_name": "test"})
        move = wu.decide("training", obs, d)
        self.assertIsNone(move.operation)
        self.assertIsNone(wu.decide(move.destination, obs, d))
        obs.requested = ("target",)
        self.assertEqual(wu.policy.decide(obs).kind, "review")
        obs.requested = ()
        obs.confidence.suspect("conflicting_anchors")
        self.assertEqual(wu.policy.decide(obs).kind, "review")

    def test_identical_png_keeps_separate_observations_and_hash_checks(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve() / "vp-live"
            with (
                patch.object(archive, "ROOT", root),
                patch.object(trace, "TRACE_ROOT", root.parent / "visual"),
            ):
                obs = example("wuthering", "WORLD", "L2")
                import numpy as np

                obs.frame = replace(
                    obs.frame,
                    frame_id=1,
                    pixels=np.zeros((1080, 1920, 4), dtype=np.uint8),
                )
                samples = root / "test" / "dataset" / "samples"
                a = trace.save_trace(obs, samples)
                obs.frame = replace(obs.frame, frame_id=2)
                b = trace.save_trace(obs, samples)
                key = archive.read(a)["trace"]["sha256"]
                self.assertEqual(archive.share({key: {a, b}}), 2)
                self.assertEqual(archive.share({key: {a, b}}), 0)
                self.assertEqual([trace.load_sample(p)[1].frame_id for p in (a, b)], [1, 2])
                (root / "shared" / (key + ".png")).write_bytes(b"bad")
                with self.assertRaises(LaunchError):
                    trace.load_sample(b)
                with self.assertRaises(ValueError):
                    trace.sample_image(a, {"trace": {"sha256": "../unsafe"}})

    def test_only_new_evidence_can_close_a_receipt(self):
        before = {"fg": True, "ready": True, "captured_ns": 10}
        after = {
            "phase": "daily",
            "captured_ns": 30,
            "scene": "DAILY",
            "local": "ready",
        }
        data = {("s", 1): before, ("s", 2): after}
        receipt = {
            "event": "receipt",
            "session": "s",
            "frame": 1,
            "destination": "daily",
            "receipt": {
                "state": "SENT",
                "frame_id": 1,
                "session_id": "s",
                "completed_ns": 20,
            },
        }
        result = {
            "event": "postcondition",
            "session": "s",
            "receipt_frame": 1,
            "after_frame": 2,
            "scene": "DAILY",
            "phase": "daily",
        }
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / "actions.jsonl"
            archive.update_export(path, [receipt])
            self.assertIsNone(archive.receipts(root, data)["s", 1]["postcondition"])
            archive.update_export(path, [receipt, result])
            self.assertEqual(archive.receipts(root, data)["s", 1]["postcondition"], result)
            after["captured_ns"] = 19
            with self.assertRaises(ValueError):
                archive.receipts(root, data)

    def test_probe_rejects_replay_and_other_instance(self):
        f = item(1).observation.frame
        guard(f, identity(f.window), "wuthering")
        for bad in (
            replace(f, origin="REPLAY"),
            replace(f, window=replace(f.window, pid=1111)),
            replace(f, window=replace(f.window, monitor="DISPLAY1")),
        ):
            with self.assertRaises(LaunchError):
                guard(bad, identity(f.window), "wuthering")
        self.assertEqual(metrics([])["frames"], 0)
