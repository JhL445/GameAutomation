"""Task-level uncertainty, fresh-frame retries, and local evidence retention."""

import asyncio
import json
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock

from apps.starrail import vision_policy as rail
from apps.vision_events import VisionEvents
from apps.vision_review import ReviewInbox, StreamReviewer, digest
from apps.vision_triage import Assessment, Decision, assess_frame, step
from apps.wuthering import vision_policy as wu
from scripts.compact_vision_reviews import compact
from tests.test_vision_quality import example
from tests.test_vision_stream import Camera
from tests.test_visual_control import cv2, np
from visual_processing.levels import Perception
from visual_processing.levels.starrail import check_daily, recover_card_amounts
from visual_processing.stream import ObservationStream, VisionRequest
from visual_processing.trace import load_sample


def daily():
    obs = example(scene="DAILY_TRAINING", level="L3")
    obs.facts.update(
        activity={"current": 200, "track_end": 500},
        milestones_claimable=[200],
        milestones_claimed=[100],
        tasks=[{"reward_activity": None, "box_client": (300, 403, 590, 884)}],
    )
    obs.issues = ["tasks.0.reward_activity_unreadable"]
    check_daily(obs)
    obs.confidence.fields["tasks"] = "low"
    return obs


def assess(obs, policy=rail):
    d = policy.decide(obs)
    return Assessment(obs, (step(obs, d),), d)


class Handlers(TestCase):
    def test_optional_card_is_never_promoted_to_full_result(self):
        obs = daily()
        d = rail.decide(obs)
        self.assertEqual(d.kind, "partial")
        self.assertEqual(set(d.usable_facts(obs)), set(rail.DAILY_PROGRESS.fields))
        self.assertEqual(d.metadata()["deferred_issues"], obs.issues)
        self.assertEqual(obs.status, "partial")
        obs.requested = ("tasks",)
        self.assertEqual(rail.decide(obs).kind, "review")
        self.assertEqual(rail.decide(obs).usable_facts(obs), {})
        with self.assertRaises(ValueError):
            Decision("partial", "unspecified")

    def test_no_catch_all(self):
        for problem in (
            "unhandled_modal",
            "tasks.2.unknown",
            "uncertain_milestone",
            "incomplete_relic",
            "mark_unreadable",
            "unknown:activity",
        ):
            obs = daily()
            obs.issues.append(problem)
            self.assertEqual(rail.decide(obs).kind, "review")
        obs = daily()
        obs.confidence.fields["activity"] = "low"
        self.assertEqual(rail.decide(obs).kind, "review")
        obs = daily()
        obs.confidence.suspect("scene_disagreement")
        self.assertEqual(rail.decide(obs).kind, "review")
        obs = daily()
        obs.facts["milestones_claimed"] = [200]
        check_daily(obs)
        self.assertEqual(rail.decide(obs).kind, "review")

    def test_independent_readings_or_defer(self):
        for texts, expected in [
            (["+100", "+100"], "accept"),
            (["+100", ""], "partial"),
            (["+100", "+200"], "review"),
            (["+600", "+600"], "partial"),
        ]:
            obs = daily()
            reader = SimpleNamespace(result=obs, text=AsyncMock(side_effect=texts), note=Mock())
            asyncio.run(recover_card_amounts(reader))
            self.assertEqual(rail.decide(obs).kind, expected)
            value = obs.facts["tasks"][0]["reward_activity"]
            self.assertEqual(value, 100 if expected == "accept" else None)

    def test_unreadable_xp_and_animation_are_distinct(self):
        obs = example(scene="NAMELESS_HONOR", level="L2")
        obs.facts = {"tab": "任务", "claim_active": True, "xp": None}
        obs.issues = ["incomplete_honor"]
        obs.confidence.fields["tab"] = "high"
        self.assertEqual(rail.decide(obs).usable_facts(obs), {"tab": "任务"})
        obs.requested = ("xp",)
        self.assertEqual(rail.decide(obs).kind, "upgrade")
        obs.issues.append("honor_level_animation")
        self.assertEqual(rail.decide(obs).kind, "wait")
        obs.issues.append("unhandled_modal")
        self.assertEqual(rail.decide(obs).kind, "upgrade")

    def test_loading_does_not_clear_a_conflict(self):
        obs = example(scene="LOADING", level="L2")
        obs.issues = ["loading_overlay", "unknown:activity"]
        self.assertEqual(rail.decide(obs).kind, "wait")
        obs.issues.append("conflicting_anchors")
        self.assertEqual(rail.decide(obs).kind, "upgrade")
        obs = example(level="L3")
        obs.issues = ["insufficient_anchors", "unknown:activity"]
        obs.confidence.candidates["transition_hint"] = "dark_frame"
        self.assertEqual(rail.decide(obs).kind, "wait")
        obs.issues.append("unhandled_modal")
        self.assertEqual(rail.decide(obs).kind, "review")

    def test_wu_optional_progress_and_cost(self):
        obs = example("wuthering", "DAILY", "L3")
        obs.issues = ["waveplate_progress_unreadable"]
        obs.facts = {"activity": 120, "waveplate_task_remaining": None}
        obs.confidence.fields["activity"] = "high"
        self.assertEqual(wu.decide(obs).usable_facts(obs), {"activity": 120})
        obs.requested = ("waveplate_task_remaining",)
        self.assertEqual(wu.decide(obs).kind, "review")
        for issue in (
            "activity_unreadable",
            "unexpected_cost",
            "conflicting_marker",
            "invalid_waveplate_progress",
        ):
            obs.issues = [issue]
            obs.requested = ()
            self.assertEqual(wu.decide(obs).kind, "review")
        obs.issues = ["daily_body_pending", "unknown:activity"]
        self.assertEqual(wu.decide(obs).kind, "wait")
        obs.issues.append("invalid_balance")
        self.assertEqual(wu.decide(obs).kind, "review")

    def test_partial_breaks_review_streak(self):
        inbox = Mock()
        sink = StreamReviewer(inbox)
        for n in (1, 2, 3):
            obs = daily()
            obs.frame = replace(obs.frame, captured_ns=n * 10**9)
            if n != 2:
                obs.requested = ("tasks",)
            sink.consume(assess(obs))
        inbox.record.assert_not_called()

    def test_changing_task_resets_wait_deadline(self):
        inbox = Mock()
        reviewer = StreamReviewer(inbox, wait_seconds=2)
        obs = example(scene="LOADING", level="L2")
        for n, fields in [(1, ("activity",)), (3, ("tab",)), (4, ("tab",))]:
            obs.frame = replace(obs.frame, captured_ns=n * 10**9)
            obs.requested = fields
            reviewer.consume(assess(obs))
        inbox.record.assert_not_called()
        obs.frame = replace(obs.frame, captured_ns=5 * 10**9)
        reviewer.consume(assess(obs))
        inbox.record.assert_called_once()

    def test_fresh_frame_escalation_returns_to_task_cadence(self):
        calls = []

        class Model:
            def prepare(self, game):
                pass

            async def process(self, frame, *, level, requested, temporal):
                calls.append((frame.frame_id, level, requested))
                obs = Perception(frame, scene="WORLD", detail=level, requested=requested)
                if frame.frame_id == 1:
                    obs.issues = ["unknown:activity"]
                obs.confidence.finish(obs)
                return obs

        stream = ObservationStream.replay(
            wu, lambda: nullcontext(Camera(wu.game, 3)), processor=Model()
        )
        # Exercise explicit experimental L2, independent of the live L3 default.
        stream.request(VisionRequest("L2", 3, wu.DAILY_PROGRESS.fields), follow_upgrades=True)
        with stream:
            for _ in range(3):
                stream.take(timeout=3)
        self.assertEqual(
            calls,
            [
                (1, "L2", ("activity",)),
                (2, "L3", ("activity",)),
                (3, "L2", ("activity",)),
            ],
        )

    def test_field_dropping_policy_is_rejected(self):
        obs = daily()
        policy = SimpleNamespace(
            game="starrail", decide=lambda x: Decision("upgrade", "bad", rail.DETAIL)
        )
        model = AsyncMock()
        model.process.return_value = obs
        with self.assertRaisesRegex(ValueError, "preserve"):
            asyncio.run(
                assess_frame(
                    model,
                    policy,
                    obs.frame,
                    start=VisionRequest("L2", 3, rail.DAILY_PROGRESS.fields),
                )
            )


@skipIf(cv2 is None, "needs vision dependencies")
class Evidence(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.obs = daily()
        self.obs.frame = replace(
            self.obs.frame,
            pixels=np.zeros((1080, 1920, 4), dtype=np.uint8),
            origin="REPLAY",
        )

    def test_locate_waveplate_counter_without_trusting_any_badge(self):
        from visual_processing.games.field import patch
        from visual_processing.levels.wuthering import waveplate_title

        pixels = self.obs.frame.pixels
        pages = {}
        rng = np.random.default_rng(19)
        for name, box in (
            ("login_ready", (225, 257, 375, 275)),
            ("tier20_ready", (225, 188, 374, 204)),
        ):
            crop = patch(pixels, box)
            crop[:] = rng.integers(0, 256, size=crop.shape, dtype=np.uint8)
            pages[name] = ("daily", {"claimable": True}, {box: crop.copy()})
            crop[-6:] = 0
            if len(pages) == 1:
                self.assertEqual(waveplate_title(pixels, pages), "login_ready")
        with self.assertRaisesRegex(ValueError, "conflicting"):
            waveplate_title(pixels, pages)

    def test_unavailable_payment_fields_are_unknown_on_other_screens(self):
        from visual_processing.levels.wuthering import Adapter

        obs = example("wuthering", "WORLD", "L2")
        obs.requested = wu.REWARD_COST.fields
        obs.facts = dict.fromkeys(obs.requested)
        obs.issues = ["unknown:" + k for k in obs.requested]
        Adapter.assess(Mock(), obs, 2, None)
        obs.confidence.finish(obs)
        self.assertEqual(set(obs.confidence.fields.values()), {"unknown"})
        self.assertEqual(wu.decide(obs).kind, "upgrade")

    def test_changed_handling_is_retained_without_copying_replay(self):
        log = VisionEvents(self.root / "events")
        reviewer = StreamReviewer(Mock(), events=log)
        for n, op in enumerate(["hold", "hold", "retry", "retry"], 1):
            self.obs.frame = replace(self.obs.frame, frame_id=n, captured_ns=n * 10**9)
            self.obs.elapsed_ms = n
            self.obs.facts["latency_ms"] = n
            reviewer.consume(assess(self.obs), trace_sha256=str(n) * 64, handling={"intent": op})
        self.assertEqual((log.kept, log.repeated), (2, 2))
        self.assertFalse(list(log.folder.rglob("*.png")))
        row = json.loads(log.path.read_text(encoding="utf8").splitlines()[1])
        self.assertEqual(row["handling"], {"intent": "retry"})
        self.assertNotIn("tasks", row["usable_facts"])
        self.assertIn("tasks", row["facts"])
        with self.assertRaises(ValueError):
            log.record(assess(self.obs))

    def test_distinct_unknown_screens(self):
        log = VisionEvents(self.root / "events")
        obs = example(level="L3")
        obs.frame = self.obs.frame
        for n, brightness in enumerate((0, 1, 120)):
            obs.frame = replace(
                obs.frame,
                pixels=np.full_like(obs.frame.pixels, brightness),
                frame_id=n + 1,
            )
            log.record(assess(obs), trace_sha256=str(n) * 64)
        self.assertEqual((log.kept, log.repeated), (2, 1))

    def test_three_second_hold_one_image_and_boundary_context(self):
        for transition in (False, True):
            log = VisionEvents(self.root / str(transition))
            for n in range(10 + int(transition)):
                obs = daily()
                obs.frame = replace(
                    self.obs.frame,
                    origin="WGC",
                    frame_id=n + 1,
                    captured_ns=10**9 + n * 10**9 // 3,
                )
                log.record(
                    assess(obs),
                    handling={
                        "node": "B1.gift" if n == 10 else "B1.daily",
                        "status": "enter" if n in (0, 10) else "hold",
                    },
                )
            log.finish()
            rows = [json.loads(line) for line in log.path.read_text(encoding="utf8").splitlines()]
            expected = [1, 10, 11] if transition else [1]
            self.assertEqual([r["source"]["frame"] for r in rows], expected)
            self.assertEqual(len(list(log.folder.rglob("frame.png"))), len(expected))
            span = json.loads((log.folder / "holds.jsonl").read_text(encoding="utf8"))
            self.assertEqual(span["duration_ns"], 3 * 10**9)
            self.assertEqual(span["merged"], 8 if transition else 9)
            self.assertEqual(log.kept + log.repeated, 10 + int(transition))

    def test_live_identical_scene_protects_mark_facts_errors_and_input(self):
        log = VisionEvents(self.root / "changes")
        for n in range(1, 8):
            obs = daily()
            pixels = self.obs.frame.pixels.copy()
            if n >= 2:
                pixels[60:66, 20:26, :3] = 255
            if n >= 3:
                obs.facts["activity"]["current"] = 300
            obs.frame = replace(
                self.obs.frame,
                origin="WGC",
                frame_id=n,
                pixels=pixels,
                captured_ns=n * 10**9,
            )
            context = (
                {"error": "timeout"}
                if n in (4, 5)
                else {"receipt": {"sent": True}}
                if n >= 6
                else {}
            )
            log.record(assess(obs), handling=context)
        log.finish()
        self.assertEqual((log.kept, log.repeated), (7, 0))

    def test_live_trace_round_trip_on_synthetic_frame(self):
        log = VisionEvents(self.root / "events")
        self.obs.frame = replace(self.obs.frame, origin="WGC")
        log.record(assess(self.obs))
        row = json.loads(log.path.read_text(encoding="utf8"))
        data, replay = load_sample(log.folder / row["source"]["sample"])
        self.assertEqual(replay.origin, "REPLAY")
        self.assertEqual(data["facts"], json.loads(json.dumps(self.obs.facts)))

    def test_compaction_keeps_both_exports_and_checks_original(self):
        b = self.root / "vp-bench"
        inbox = ReviewInbox(b / "group/inbox")
        buf = cv2.imencode(".png", self.obs.frame.pixels, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1]
        key = digest(buf.tobytes())
        case = inbox.record(assess(self.obs), trace_sha256=key)
        inbox.label(case, key, {"scene": "DAILY_TRAINING"}, author="codex", note="test")
        inbox.export("training.jsonl")
        row = json.loads((inbox.root / "training.jsonl").read_text(encoding="utf8"))
        for k in ("image", "history"):
            row[k] = "group/inbox/" + row[k]
        (b / "combined.jsonl").write_text(json.dumps(row) + "\n", encoding="utf8")
        original = self.root / "visual/starrail/session/000001/frame.png"
        original.parent.mkdir(parents=True)
        original.write_bytes(b"different")
        with self.assertRaises(ValueError):
            compact(self.root, "combined.jsonl", apply=True)
        self.assertTrue((inbox.root / case / "frame.png").exists())
        original.write_bytes(buf.tobytes())
        self.assertEqual(compact(self.root, "combined.jsonl")["eligible"], 1)
        self.assertEqual(compact(self.root, "combined.jsonl", apply=True)["removed"], 1)
        self.assertEqual(compact(self.root, "combined.jsonl", apply=True)["shared"], 1)
        self.assertEqual(inbox.image_path(case), original)
        self.assertFalse((inbox.root / case / "frame.png").exists())
        for p in (b / "combined.jsonl", inbox.root / "training.jsonl"):
            self.assertEqual(
                (p.parent / json.loads(p.read_text(encoding="utf8"))["image"]).resolve(),
                original,
            )
        original.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            inbox.request(case)
