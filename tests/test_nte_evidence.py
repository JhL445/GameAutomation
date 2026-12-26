"""Exercise real NTE gate and trace boundaries with synthetic, in-memory frames."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

from apps.nte.agent import STAGE, Routine
from apps.nte.battle import fight
from apps.nte.session import Session
from ext_intf import LaunchError
from ext_intf.control import Receipt
from tests.test_vision_quality import example
from tests.test_visual_control import cv2, frame, np
from visual_processing.demonstration import events, load_image


@skipIf(cv2 is None, "image encoding unavailable")
class Evidence(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.image = np.zeros((1080, 1920, 4), dtype=np.uint8)
        self.image.flags.writeable = False
        clock = patch("apps.nte.session.time")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.monotonic.return_value = 0

    def sample(self, i):
        stamp = i * 500_000_000
        return replace(
            frame(i, game="nte"),
            captured_ns=stamp,
            received_ns=stamp,
            ready_ns=stamp,
            pixels=self.image,
        )

    def session(self, scenes, *, predictions=None):
        camera, controller, vision = Mock(), Mock(), Mock()
        numbers = iter(range(3, len(scenes) + 3))

        def read():
            self.clock.monotonic.return_value += 1
            return self.sample(next(numbers))

        def sent(f, cmd):
            return Receipt(f.session_id, f.frame_id, cmd.operation, f.ready_ns + 1, False)

        model = None
        if predictions:
            sequence = iter(predictions)

            async def process(f, *, level, requested):
                return replace(example("nte", next(sequence), level), frame=f)

            model = AsyncMock()
            model.process.side_effect = process
        camera.read.side_effect = read
        vision.read.side_effect = scenes
        controller.perform.side_effect = sent
        w = self.sample(1).window
        return Session(
            camera,
            controller,
            vision,
            (w.pid, w.hwnd, w.process_started, w.monitor, w.display_key),
            self.folder,
            processor=model,
        )

    def test_timed_out_claim_keeps_first_and_tail_with_one_receipt(self):
        session = self.session(["WORLD", "WORLD", "UNKNOWN", "WORLD", "WORLD", "UNKNOWN"])
        session.state.update(node="pay", pending="claim_40")
        session.pair = (self.sample(1), self.sample(2))
        session.submit("claim_40", (390, 350))
        with self.assertRaises(LaunchError) as failure:
            session.observe(6, expected=("SINGLE",))
        self.assertEqual(failure.exception.code, "UNVERIFIED")
        self.assertIsNotNone(session.receipt)
        self.assertIsNone(session.pair)
        session.controller.perform.assert_called_once()
        directory = self.folder / "001-claim_40"
        log = events(directory)
        pictures = [e for e in log if e["event"] == "frame"]
        self.assertEqual([e["frame"]["frame_id"] for e in pictures], [1, 2, 3, 7, 8])
        self.assertEqual(load_image(directory, pictures[-1]).shape, (1080, 1920, 3))
        self.assertEqual(sum(e["event"] == "receipt" for e in log), 1)
        end = log[-1]
        self.assertEqual(end["event"], "stop")
        self.assertEqual(end["first_frames"], [[3, "WORLD"]])
        self.assertEqual(end["final_frames"], [[7, "WORLD"], [8, "UNKNOWN"]])
        self.assertEqual(end["first_rejection"], "unexpected_scene")
        self.assertEqual(end["node"], "pay")
        self.assertEqual(end["session_id"], "session")
        self.assertEqual(end["basis_frame_id"], 2)
        self.assertEqual(end["pending"], "claim_40")
        self.assertTrue(end["input_pending"])
        self.assertEqual((end["expected"], end["scene"]), (["SINGLE"], "UNKNOWN"))

    def test_disagreement_and_gate_block_preserve_both_readings(self):
        for predicted, code in (("PHONE", "NODE_CONFLICT"), ("FULL", "NODE_REVIEW")):
            with self.subTest(predicted=predicted):
                session = self.session(["WORLD"] * 2, predictions=[predicted] * 2)
                session.folder /= predicted
                with self.assertRaises(LaunchError) as failure:
                    session.observe(expected=("WORLD",))
                self.assertEqual(failure.exception.code, code)
                session.controller.perform.assert_not_called()
                log = events(session.folder / "000-review")
                self.assertEqual(sum(e["event"] == "frame" for e in log), 2)
                self.assertEqual(log[-1]["code"], code)
                self.assertEqual(log[-1]["scene"], "WORLD")
                self.assertEqual(log[-1]["vp"][-1]["scene"], predicted)
                self.assertFalse(log[-1]["input_pending"])

    def test_door_guide_branches_preserve_four_frame_replay(self):
        for destination in ("LOGIN_TASK", "DAILY20"):
            with self.subTest(destination=destination):
                session = self.session(
                    ["DOOR", "DOOR", "UNKNOWN", destination, destination],
                    predictions=["DOOR", "DOOR", destination, destination],
                )
                session.folder /= destination
                self.assertEqual(session.observe(), "DOOR")
                session.submit("guide", "nte_guide")
                self.assertEqual(session.observe(expected=(destination,)), destination)
                self.assertEqual(session.gate.locator.current, "daily." + destination)
                self.assertIsNone(session.receipt)
                log = events(session.folder / "001-guide")
                ids = [e["frame"]["frame_id"] for e in log if e["event"] == "frame"]
                self.assertEqual(ids, [3, 4, 6, 7])
                self.assertEqual(log[-1]["event"], "result")

    def test_one_escape_retry_requires_verified_five_boxes_and_clear_ledger(self):
        s = self.session(
            ["DAILY_DONE"] * 8 + ["WORLD"] * 2, predictions=["DAILY_DONE"] * 4 + ["WORLD"] * 2
        )
        original = s.processor.process.side_effect

        async def read(f, **kw):
            obs = await original(f, **kw)
            if obs.scene == "DAILY_DONE":
                obs.facts.update(activity=100, boxes=5)
            return obs

        s.processor.process.side_effect = read
        s.state.update(activity=100, boxes=5)
        s.guard = Mock()
        self.assertEqual(s.observe(), "DAILY_DONE")
        s.submit("exit_guide", "escape")
        self.assertEqual(s.observe(10, expected=("WORLD", "DOOR")), "WORLD")
        self.assertEqual(s.controller.perform.call_count, 2)
        self.assertEqual(s.state["action_feedback"]["decision"], "retry")

    def test_one_extra_read_at_deadline_can_complete_a_verified_pair(self):
        s = self.session(
            ["DOOR", "DOOR", "LOGIN_TASK", "LOGIN_TASK"],
            predictions=["DOOR", "DOOR", "LOGIN_TASK", "LOGIN_TASK"],
        )
        s.guard = Mock()
        self.assertEqual(s.observe(), "DOOR")
        s.submit("guide", "nte_guide")
        self.clock.perf_counter_ns.return_value = 2_700_000_000
        self.assertEqual(s.observe(1, expected=("LOGIN_TASK",)), "LOGIN_TASK")
        self.assertEqual([f.frame_id for f in s.pair], [5, 6])
        s.controller.perform.assert_called_once()
        marked = [e for e in events(self.folder / "001-guide") if e["event"] == "local_pair_tail"]
        self.assertEqual([e["frame_id"] for e in marked], [5])

    def test_extra_read_does_not_clear_pending_if_page_changed(self):
        s = self.session(["DOOR", "DOOR", "LOGIN_TASK", "WORLD"], predictions=["DOOR", "DOOR"])
        s.guard = Mock()
        s.observe()
        s.submit("guide", "nte_guide")
        s.state["pending"] = "unverified"
        self.clock.perf_counter_ns.return_value = 2_700_000_000
        with self.assertRaises(LaunchError) as failure:
            s.observe(1, expected=("LOGIN_TASK",))
        self.assertEqual(failure.exception.code, "UNVERIFIED")
        self.assertIsNotNone(s.receipt)
        self.assertEqual(s.state["pending"], "unverified")
        self.assertEqual(s.camera.read.call_count, 4)
        s.controller.perform.assert_called_once()

    def test_supervised_reconnect_waits_for_new_pair_at_original_destination(self):
        from apps.recovery import Supervisor

        s = self.session(["RECONNECT", "RECONNECT", "DOOR", "DOOR"], predictions=["DOOR", "DOOR"])
        s.supervisor = Supervisor("nte", owned=True)
        s.guard = Mock()
        self.assertEqual(s.observe(expected=("DOOR",)), "DOOR")
        s.controller.perform.assert_not_called()
        (entry,) = s.supervisor.incidents
        self.assertEqual(
            (entry["status"], entry["frame"]["frame_id"], entry["result"]["frame_id"]),
            ("recovered", 3, 6),
        )

    def test_reconnect_during_payment_never_reissues_or_restarts(self):
        from apps.recovery import Supervisor

        s = self.session(["RECONNECT"] * 6)
        agent = Mock()
        agent.review.return_value = {"choice": "restart", "scene": "RECONNECT", "reason": "denied"}
        s.supervisor = Supervisor("nte", agent, owned=True)
        s.guard = Mock()
        s.state.update(node="settle", pending="claim_40")
        with self.assertRaises(LaunchError) as failure:
            s.observe(expected=("LOOT",))
        self.assertEqual(failure.exception.code, "RECONNECT_IN_RUN")
        self.assertEqual(agent.review.call_args.kwargs["control"]["allowed"], ["hold", "escalate"])
        self.assertEqual(s.supervisor.disposition, "hold")
        self.assertEqual(s.state["pending"], "claim_40")
        s.controller.perform.assert_not_called()

    def test_reconnect_and_full_stop_without_retry(self):
        for scene, code in (("RECONNECT", "RECONNECT_IN_RUN"), ("FULL", "BAG_FULL")):
            with self.subTest(scene=scene):
                session = self.session([scene])
                session.folder /= scene
                session.guard = Mock()
                with self.assertRaises(LaunchError) as failure:
                    session.observe()
                self.assertEqual(failure.exception.code, code)
                log = events(session.folder / "000-review")
                self.assertEqual((log[-1]["code"], log[-1]["frame_id"]), (code, 3))
                self.assertEqual(len(list(session.folder.rglob("*.jpg"))), 1)
                session.controller.perform.assert_not_called()

    def test_failure_to_write_does_not_clear_claim(self):
        session = self.session(["FULL"])
        session.pair = (self.sample(1), self.sample(2))
        session.submit("claim_40", (390, 350))
        with (
            patch.object(session.trace, "record", side_effect=OSError),
            self.assertRaises(LaunchError) as failure,
        ):
            session.observe()
        self.assertEqual(failure.exception.code, "BAG_FULL")
        self.assertIsNotNone(session.receipt)
        session.controller.perform.assert_called_once()


class BattleProgress(TestCase):
    def test_navigation_is_visible_before_interaction_failure(self):
        data = {}
        port = Mock()
        port.balance.return_value = 200
        port.perform.return_value = "FIGHT"
        s = Mock()
        s.pair = (Mock(), Mock())
        s.vision.marker.return_value = (450, 300)
        s.observe.side_effect = ["VICTORY", "LOOT", LaunchError("TIMEOUT", "timeout")]
        observed = []
        s.submit.side_effect = lambda *args: observed.append(
            (data["node"], data["scene"], data["action"])
        )
        port.battle.side_effect = lambda *args: fight(
            s,
            "VICTORY",
            *args,
            resume=True,
            wait=lambda _: None,
            on_scene=port.on_battle_scene,
        )
        routine = Routine(port, data.update)
        with self.assertRaises(LaunchError):
            routine.challenge()
        self.assertEqual(
            observed,
            [
                ("seek", "VICTORY", "navigate"),
                ("seek", "VICTORY", "navigate"),
                ("seek", "LOOT", "souvenir"),
            ],
        )
        self.assertEqual(routine.flow.current, "seek")
        self.assertNotIn("spent", data)
        self.assertNotIn("boxes", data)
        port.perform.assert_called_once()
        port.battle.assert_called_once_with(*STAGE)

    def test_early_prompt_still_needs_payment_evidence(self):
        data = {}
        port = Mock()
        port.balance.side_effect = [200, 200]

        def step(request):
            if request.name == "enter":
                self.assertNotEqual(data.get("node"), "combat")
                return "FIGHT"
            self.assertEqual((data["node"], data["scene"]), ("pay", "PAY"))
            return "DOUBLE"

        def battle(*args):
            port.on_battle_scene("LOOT")
            self.assertEqual((data["node"], data["scene"]), ("seek", "LOOT"))
            return "PAY"

        port.perform.side_effect = step
        port.battle.side_effect = battle
        routine = Routine(port, data.update)
        with self.assertRaises(LaunchError) as failure:
            routine.challenge()
        self.assertEqual(failure.exception.code, "CHECK_RECEIPT")
        self.assertEqual((data["node"], data["pending"]), ("pay", "claim_80"))
        self.assertNotIn("spent", data)
