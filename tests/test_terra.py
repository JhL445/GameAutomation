"""Private mailboxes, simulated queues and camera stubs only."""

import asyncio
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from apps.field_live import LivePort
from apps.field_routine import Review
from apps.growth import PlanningJob, ProfileMonitor, atomic, read, request
from apps.starrail.growth import RailPlanning
from apps.starrail.live import run_task
from apps.starrail.planning import DEFAULT
from apps.terra import Recheck, Terra, submit
from apps.wuthering import strategy
from apps.wuthering.growth import WavePlanning
from ext_intf import LaunchError
from tests.test_daily_automation import route
from tests.test_daily_route import daily
from tests.test_local_agent import obs
from tests.test_observation import sample


class PublishedContextTests(TestCase):
    def test_all_planning_references_ship_with_the_repo(self):
        from apps.terra_context import GAMES, context

        root = Path(__file__).resolve().parents[1]
        for game in GAMES:
            with self.subTest(game=game):
                data = context(game, "plan", {})
                self.assertTrue(data["nodes"])
                for reference in data["references"]:
                    self.assertTrue((root / reference).is_file(), reference)


class MailboxTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.thread = str(uuid4())
        self.requests = []
        self.agent = Terra(self.thread, "replay", root=self.root, send=self.receive, timeout=1)
        self.day = "2026-12-16"
        self.store = ProfileMonitor(self.root, "starrail", "private-alias", "1")
        self.store.refresh_snapshot({"target": read(DEFAULT)["target"]})

    def receive(self, thread, prompt):
        self.assertEqual(thread, self.thread)
        token = re.search(r"terra/([0-9a-f]{32})/request.json", prompt)[1]
        data = read(self.root / token / "request.json")
        self.assertNotIn("private-alias", str(data) + prompt)
        self.requests.append(data)
        if data["kind"] == "plan":
            submit(token, "adopt", "核对目标", root=self.root)
        else:
            self.assertTrue((self.root / token / "evidence.png").is_file())
            submit(
                token,
                "hold" if data["pending"] else "observe",
                "画面核对",
                "WORLD",
                root=self.root,
            )

    def test_rail_adopts_only_bound_preset_and_preview_is_side_effect_free(self):
        task = route()
        task.planning = RailPlanning(self.root, self.store.account, "1", task, self.agent)
        task.planning.job.future.result(3)
        task.phase = "daily"
        self.assertTrue(task.preview_review(obs("DAILY_TRAINING", daily(99))))
        self.assertFalse(task.planning.frozen)
        task.planning.freeze(task)
        task.planning.freeze(task)
        self.assertEqual(task.snapshot["selection"]["source"], "external_plan")
        self.assertEqual(task.strategy, read(DEFAULT))
        self.assertEqual(len(self.requests), 1)
        with self.assertRaises(ValueError):
            submit(self.requests[0]["id"], "stop", "重复", root=self.root)

    def test_wave_adopts_and_without_target_skips_contact(self):
        def plan():
            p = WavePlanning(self.root, "local", self.day, 120, self.agent)
            p.job.future.result(3)
            return p

        unknown = plan()
        self.assertIsNone(unknown.freeze())
        self.assertFalse(self.requests)
        unknown.store.refresh_snapshot(
            {
                "target": strategy.TARGET,
                "training": {"name": strategy.TARGET, "source": strategy.SOURCE},
            }
        )
        value = plan().freeze()
        self.assertEqual((value["cost"], value["stage"]), (40, strategy.DEFAULT))
        self.assertEqual(self.requests[-1]["candidate"]["screening"], "game_managed")

    def test_first_reply_wins_and_redacted_snapshot_survives_unchanged(self):
        req = request(self.store, self.day, self.store.view()["snapshot"], budget=1)

        def attempt(thread, message):
            self.receive(thread, message)
            with self.assertRaises(FileExistsError):
                submit(self.requests[-1]["id"], "defer", "第二次", root=self.root)

        self.agent.send = attempt
        self.assertEqual(self.agent(req)["analysis"], "核对目标")

    def test_late_mail_cannot_change_frozen_selection(self):
        req = request(self.store, self.day, self.store.view()["snapshot"], budget=1)
        sent = Event()

        def wait(thread, message):
            sent.set()

        self.agent.send = wait
        job = PlanningJob(self.root, req, self.agent)
        self.assertTrue(sent.wait(3))
        self.assertIsNone(job.freeze())
        self.assertEqual(job.status, "timeout")
        submit(self.agent.records[-1]["id"], "adopt", "已迟到", root=self.root)
        self.assertTrue(job.future.result(3))
        self.assertIsNone(job.freeze())
        self.assertEqual(job.status, "timeout")

    def test_monitor_escapes_advice(self):
        from apps.launcher.monitor import profile_html

        html = profile_html(
            "starrail",
            {
                "current": {
                    "external_reviews": [
                        {"scene": "UNKNOWN", "choice": "hold", "reason": "<i>保留</i>"}
                    ]
                }
            },
        )
        self.assertIn("外部复核", html)
        self.assertIn("&lt;i&gt;保留", html)

    def test_no_executable_timeout_or_cancellation_cannot_spend(self):
        req = request(self.store, self.day, self.store.view()["snapshot"], budget=3)
        self.agent.send = Mock(side_effect=FileNotFoundError())
        self.assertIsNone(self.agent(req))
        self.assertEqual(self.agent.records[-1]["status"], "unavailable")
        self.agent.send = Mock()
        self.agent.timeout = 0.001
        self.assertIsNone(self.agent(req))
        self.assertEqual(self.agent.records[-1]["status"], "timeout")
        token = self.agent.records[-1]["id"]
        with self.assertRaises(ValueError):
            submit(token, "adopt", "迟到", root=self.root)
        self.agent.cancel = Event()
        self.agent.cancel.set()
        self.assertIsNone(self.agent(req))
        self.agent.send.assert_called_once()

    def test_decline_and_invalid_reply_are_distinct(self):
        req = request(self.store, self.day, self.store.view()["snapshot"], budget=3)

        def answer(thread, prompt):
            token = self.agent.records[-1]["id"]
            if mode == "tamper":
                atomic(
                    self.root / token / "answer.json",
                    {"id": token, "choice": "adopt", "command": "click"},
                )
            else:
                submit(token, mode, "证据不足", root=self.root)

        self.agent.send = answer
        for mode in ("defer", "stop", "tamper"):
            job = PlanningJob(self.root, req, self.agent)
            job.future.result(3)
            if mode == "defer":
                self.assertIsNone(job.freeze())
            else:
                with self.assertRaises(ValueError):
                    job.freeze()
                self.assertEqual(job.status, "invalid")

    @patch("apps.terra.preview", return_value=b"test-image")
    def test_budget_gating_idempotence_cleanup_and_pending(self, _):
        def attempt(local, n, phase="world", pending=False):
            return self.agent.review("wuthering", phase, local, n, 3, None, pending=pending)

        for local in ("wait", "retry", "upgrade", "exhausted"):
            self.assertIsNone(attempt(local, 2))
        self.assertFalse(self.requests)
        self.assertEqual(attempt("exhausted", 3)["choice"], "observe")
        self.assertIsNone(attempt("exhausted", 4))
        self.assertEqual(attempt("timeout", 0, "reward", True)["choice"], "hold")
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(list(self.root.glob("*/evidence.png")))

    @patch("apps.terra.preview", return_value=b"test-image")
    def test_cannot_substitute_evidence_or_request_id(self, _):
        def malicious(thread, prompt):
            self.receive(thread, prompt)
            folder = self.root / self.requests[-1]["id"]
            if swap:
                (folder / "evidence.png").write_bytes(b"different")
            else:
                doc = read(folder / "answer.json")
                atomic(folder / "answer.json", {**doc, "binding": "other"})

        self.agent.send = malicious
        for swap in (True, False):
            data = self.agent.review("starrail", str(swap), "timeout", 0, 3, None)
            self.assertEqual(data["choice"], "hold")
            self.assertEqual(self.agent.records[-1]["status"], "invalid")


class DailyGateTests(TestCase):
    def test_no_replay_stale_session_or_pending_reuse(self):
        analyst = Mock()
        analyst.review.return_value = {"choice": "observe", "scene": "DAILY"}
        gate = Recheck(analyst)
        old = sample()
        self.assertFalse(gate.ask(replace(old, origin="REPLAY"), "daily", "timeout", 0))
        analyst.review.assert_not_called()
        self.assertTrue(gate.ask(old, "daily", "timeout", 0))
        self.assertFalse(gate.fresh(old))
        self.assertFalse(gate.fresh(replace(sample(2), session_id="other")))
        self.assertFalse(gate.ask(sample(3), "daily", "timeout", 0))
        self.assertTrue(gate.fresh(sample(4)))
        self.assertFalse(gate.agrees("WORLD"))
        self.assertTrue(gate.agrees("daily"))
        analyst.review.assert_called_once()
        self.assertFalse(Recheck(analyst).ask(sample(), "daily", "timeout", 0, pending=True))

    def test_rail_rechecks_two_fresh_frames_only_after_three_failed_pairs(self):
        task = route()
        task.phase = "daily"
        cam, processor, ctrl, analyst = Mock(), Mock(), Mock(), Mock()
        analyst.review.return_value = {"choice": "observe", "scene": "DAILY_TRAINING"}
        state = []

        def capture(**kwargs):
            n = len(state) + 1
            state.append(obs("DAILY_TRAINING", daily(99 if n < 7 else 500), n=n))
            return state[-1].frame

        cam.capture.side_effect = capture
        processor.process = AsyncMock(side_effect=lambda _: state[-1])
        asyncio.run(run_task(task, cam, processor, ctrl, max_steps=1, advisor=analyst))
        self.assertEqual(analyst.review.call_args.args[2:5], ("exhausted", 3, 3))
        analyst.review.assert_called_once()
        ctrl.perform.assert_called_once()
        self.assertEqual(ctrl.perform.call_args.args[0].frame_id, 8)

    def test_rail_no_reissue_after_unconfirmed_claim(self):
        task = route()
        task.phase = "daily"
        task.pending = ("task", 100)
        pairs = [obs("DAILY_TRAINING", daily(99), n=i) for i in range(1, 7)]
        cam, processor, ctrl, analyst = Mock(), Mock(), Mock(), Mock()
        cam.capture.side_effect = [r.frame for r in pairs]
        processor.process = AsyncMock(side_effect=pairs)
        analyst.review.return_value = {"choice": "hold", "scene": "DAILY_TRAINING"}
        with self.assertRaises(LaunchError):
            asyncio.run(run_task(task, cam, processor, ctrl, max_steps=1, advisor=analyst))
        self.assertTrue(analyst.review.call_args.kwargs["pending"])
        ctrl.perform.assert_not_called()

    @patch("visual_processing.games.menu_ocr.interruption", return_value=None)
    @patch("visual_processing.demonstration.Trace")
    def test_wave_only_fresh_matching_pair_can_continue(self, trace, interruption):
        for scene in ("DAILY", "WORLD"):
            # Use the real observation wrapper and its failure recorder. Only
            # the environment, recognizers and reviewer are simulated.
            port = LivePort.__new__(LivePort)
            port.game, port.farm, port.assume_points = "wuthering", False, True
            port.folder, port.serial, port.external_reviews = Path("offline"), 0, []
            port.advisor, port.steps, port.reader = Mock(), Mock(), Mock()
            port.guard, port._check, port.model = Mock(), Mock(), Mock()
            trace.return_value.directory = port.folder / "001-view"
            cam = Mock()
            port.advisor.review.return_value = {"choice": "observe", "scene": scene}
            cam.read.side_effect = lambda cam=cam: sample(cam.read.call_count, game="wuthering")
            port.steps.identify.return_value = "daily"
            port.steps.waveplate_rows = set()
            port.reader.scene.return_value = "daily"
            bad = {"game": "wuthering", "scene": "daily"}
            good = {
                **bad,
                "activity": 100,
                "claimed_tiers": 5,
                "complete": True,
                "claimable": False,
            }
            port.steps.merge.side_effect = [bad, bad, bad, good]
            if scene == "DAILY":
                facts, frame, _ = port._observe(cam)
                self.assertEqual((facts, frame.frame_id), (good, 8))
                self.assertIsNone(port.menu_failure)
            else:
                with self.assertRaisesRegex(Review, "disagreement"):
                    port._observe(cam)
                self.assertEqual(port.menu_failure["frame_id"], 8)
                self.assertEqual(port.menu_failure["previous_frame_id"], 7)
                self.assertEqual(port.menu_failure["trace"], "001-view")
                self.assertEqual(trace.return_value.append.call_args.args, ("stop",))
            port.advisor.review.assert_called_once()
            self.assertEqual(len(port.external_reviews), 1)
