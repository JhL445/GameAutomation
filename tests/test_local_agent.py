"""Pure local agent and Control contract tests. Never emit real input."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

from apps.starrail.agent import FriendSupport, ReviewDrops
from apps.starrail.live import run_task
from ext_intf import LaunchError, VisualInterface
from ext_intf.control import Command, InputController, Receipt
from scripts.review_daily import review
from tests.test_observation import np, sample
from tests.test_visual_control import GAME, frame
from visual_processing import Observation, VisualProcessor
from visual_processing.games.starrail_panels import swap_icon


def obs(scene, facts, *keys, n=1):
    return Observation(
        sample(n),
        scene=scene,
        facts=facts,
        elements=[dict(id=key, label=key, box_client=(20, 30, 60, 80)) for key in keys],
    )


class SplitTest(TestCase):
    def test_invalid_classifier_does_not_enable_partial_execution(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "relic.npz"
            path.write_bytes(b"not a trained model")
            with self.assertRaises(LaunchError) as error:
                VisualProcessor(ocr=Mock(), model=path)
            self.assertEqual(error.exception.code, "INVALID_MODEL")

    @skipIf(np is None, "Optional visual dependencies")
    def test_unfamiliar_or_ambiguous_shapes_abstain(self):
        from visual_processing.games.relic_model import Classifier, _vector, layout

        empty = np.zeros((1080, 1920, 4), np.uint8)
        self.assertIsNone(layout(empty))
        mask = np.zeros((30, 24), bool)
        mask[4:25, 6:11] = True
        shape = _vector(mask)
        model = Classifier({"digit": (["1", "7"], np.stack([shape, shape]))})
        self.assertIsNone(model.read_digits(mask))
        self.assertIsNone(model.read_digits(~mask))

    def test_capture_has_no_processing_dependency(self):
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import ext_intf,sys; assert 'visual_processing' not in sys.modules",
            ],
            check=True,
        )
        with (
            patch("ext_intf.visual_interface.FrameCapture") as capture,
            patch("ext_intf.visual_interface.WindowsOCR") as ocr,
        ):
            with VisualInterface(replace(GAME, game="unregistered")) as v:
                self.assertIs(v.capture(), capture.return_value.read.return_value)
            ocr.assert_not_called()
            capture.return_value.close.assert_called_once()
            with self.assertRaises(LaunchError):
                v.capture()

    def test_one_frame_command_refuses_replay_stale_and_bad_targets(self):
        f = frame()
        cmd = Command.for_frame(f, "click_element", (100, 40, 131, 67))
        control = InputController(GAME)
        with patch.object(control, "_send") as send:
            for bad in (
                replace(cmd, frame_id=2),
                replace(cmd, origin="REPLAY"),
                replace(cmd, session_id="elsewhere"),
                replace(cmd, captured_ns=1),
                replace(cmd, box_client=(0, 0, 0, 2)),
                replace(cmd, box_client=(0, 0, 1921, 2)),
                replace(cmd, operation="unsupported"),
            ):
                with self.assertRaises(LaunchError):
                    control.perform(f, bad)
            send.assert_not_called()
            control.perform(f, cmd)
            send.assert_called_once_with(f, "reviewed_click", 115, 53)

    def test_cap_requires_independent_reward_evidence(self):
        item = dict(
            schema="gameautomation.observation.v1",
            scene="DAILY_TRAINING",
            detail="full",
            source=dict(session_id="a", frame_id=1, game="starrail"),
            facts=dict(activity={"current": 500, "track_end": 500}),
        )
        self.assertEqual(review(item)["decision"], "REVIEW")
        item["facts"].update(milestones_claimed=[100, 200, 300], milestones_claimable=[400, 500])
        self.assertEqual(review(item)["decision"], "CLAIM_MILESTONES")
        item["facts"].update(milestones_claimed=[100, 200, 300, 400, 500], milestones_claimable=[])
        self.assertEqual(review(item)["decision"], "DAILY_COMPLETE")

    @skipIf(np is None, "Optional visual dependencies")
    def test_yellow_avatar_alone_does_not_match_an_arrow(self):
        image = np.zeros((30, 29, 3), np.uint8)
        image[:] = [45, 165, 250]
        self.assertFalse(swap_icon(image))
        image[11:14, 5:24] = image[16:19, 5:24] = 0
        image[:4, 20:] = 0
        self.assertTrue(swap_icon(image))
        image[16:19, 5:24] = [45, 165, 250]
        self.assertFalse(swap_icon(image))


class FriendTest(TestCase):
    def setUp(self):
        self.members = ["甲", "乙", "丙", "丁"]
        self.before = dict(members=self.members, support=False)
        self.pick = dict(self.before, friend_rows=[1, 3], swap_rows=[2, 3])
        self.after = dict(
            self.pick, selected_row=3, support_slot=2, support_name="乙", support=True
        )
        self.agent = FriendSupport()

    def test_intersection_and_same_members(self):
        one = self.agent.step(obs("TEAM", dict(self.before, team=6), "open_support"))
        self.assertEqual(one.intent, "OPEN_SUPPORT")
        two = self.agent.step(obs("SUPPORT", self.pick, "swap_3"))
        self.assertEqual((two.intent, self.agent.row), ("SWAP_FRIEND", 3))
        self.assertEqual(
            self.agent.step(obs("SUPPORT", self.after, "confirm")).intent, "CONFIRM_SWAP"
        )
        self.assertEqual(self.agent.step(obs("TEAM", dict(self.after, team=6))).intent, "COMPLETE")

    def test_no_removal_or_confirmation_on_conflict(self):
        for facts in (
            dict(self.pick, message="队伍角色已满"),
            dict(self.pick, friend_rows=[1]),
            dict(self.pick, members=["甲", "乙", "丙", None]),
        ):
            self.assertIsNone(FriendSupport().step(obs("SUPPORT", facts, "swap_3")).command)
        for bad in (
            dict(self.after, members=["丁", "乙", "丙", "甲"]),
            dict(self.after, selected_row=1),
            dict(self.after, support_name="甲"),
            dict(self.after, support=False),
        ):
            agent = FriendSupport()
            agent.step(obs("SUPPORT", self.pick, "swap_3"))
            self.assertEqual(agent.step(obs("SUPPORT", bad, "confirm")).intent, "REVIEW")

    def test_display_recovery_discards_pending_evidence_without_resending(self):
        samples = [obs("SUPPORT", self.pick, "swap_3", n=i) for i in (1, 2, 4, 5)]
        camera, processor, control = Mock(), Mock(), Mock()
        camera.capture.side_effect = [
            samples[0].frame,
            samples[1].frame,
            LaunchError("LAYOUT_CHANGED", "重连"),
            replace(sample(3), input_ready=False),
            samples[2].frame,
            samples[3].frame,
            LaunchError("FRAME_TIMEOUT", "停"),
        ]
        processor.process = AsyncMock(side_effect=samples)
        source = samples[1].frame
        control.perform.return_value = Receipt(
            source.session_id, 2, "reviewed_click", source.ready_ns, False
        )
        with self.assertRaises(LaunchError) as exc:
            asyncio.run(run_task(self.agent, camera, processor, control))
        self.assertEqual(exc.exception.code, "FRAME_TIMEOUT")
        self.assertEqual(processor.process.await_count, 4)
        control.perform.assert_called_once()
        self.assertEqual(control.perform.call_args.args[0].frame_id, 2)

    def test_live_loop_requires_two_frames_and_does_not_resubmit(self):
        observations = [obs("SUPPORT", self.pick, "swap_3", n=i) for i in range(1, 5)]
        camera = Mock()
        camera.capture.side_effect = [x.frame for x in observations] + [
            LaunchError("FRAME_TIMEOUT", "停")
        ]
        processor, control = Mock(), Mock()
        processor.process = AsyncMock(side_effect=observations)
        source = observations[1].frame
        control.perform.return_value = Receipt(
            source.session_id, 2, "reviewed_click", source.ready_ns, False
        )
        with self.assertRaises(LaunchError) as exc:
            asyncio.run(run_task(self.agent, camera, processor, control))
        self.assertEqual(exc.exception.code, "FRAME_TIMEOUT")
        control.perform.assert_called_once()
        self.assertEqual(control.perform.call_args.args[0].frame_id, 2)

    def test_no_input_if_focus_is_lost(self):
        camera, control = Mock(), Mock()
        camera.capture.return_value = sample(is_foreground=False)
        with self.assertRaises(LaunchError):
            asyncio.run(run_task(self.agent, camera, None, control))
        control.perform.assert_not_called()


class DropsTest(TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "docs/examples/starrail-policy.json"
        self.strategy = json.loads(path.read_text(encoding="utf8"))["strategy"]
        self.item = dict(
            set="戏梦点星的伶人",
            slot="躯干",
            main="暴击伤害10.3%",
            level=0,
            stars=5,
            active_lines=3,
            substats=["防御力16", "暴击率3.2%", "效果抵抗3.8%", "速度2"],
            set_verified=True,
            mark="none",
        )
        self.task = ReviewDrops(
            self.strategy, target=self.strategy["target"], origin="侵蚀隧洞", feedback_dir=None
        )
        self.result = dict(success=True, gold_drops=1, marks=["none"])

    def start(self):
        step = self.task.step(obs("BATTLE_RESULT", self.result, "first_drop"))
        self.assertEqual(step.intent, "OPEN_DROPS")

    def test_last_item_closes_even_when_arrow_is_visible(self):
        self.start()
        self.assertEqual(
            self.task.step(obs("RELIC", self.item, "lock", "discard")).intent, "MARK_LOCK"
        )
        end = self.task.step(obs("RELIC", dict(self.item, mark="lock"), "next"))
        self.assertEqual(end.command.operation, "escape")
        self.assertEqual(
            self.task.step(obs("BATTLE_RESULT", dict(self.result, marks=["lock"]))).intent,
            "COMPLETE",
        )

    def test_mismatch_stops_without_toggling_back(self):
        self.start()
        self.task.step(obs("RELIC", self.item, "lock"))
        again = self.task.step(obs("RELIC", self.item, "lock"))
        self.assertIsNone(again.command)
        self.assertEqual(again.intent, "REVIEW")

    def test_excluded_main_does_not_require_substats_or_allow_other_ambiguity(self):
        for issue in ("incomplete_substats", "incomplete_relic", "unverified_set"):
            task = ReviewDrops(
                self.strategy, target=self.strategy["target"], origin="侵蚀隧洞", feedback_dir=None
            )
            task.step(obs("BATTLE_RESULT", self.result, "first_drop"))
            item = obs(
                "RELIC", dict(self.item, main="治疗量加成5.5%", substats=[None] * 4), "discard"
            )
            item.issues.append(issue)
            step = task.step(item)
            self.assertEqual(
                step.intent, "MARK_DISCARD" if issue == "incomplete_substats" else "REVIEW"
            )

    def test_reject_already_marked_or_unverified_grids(self):
        for change in (dict(marks=["lock"]), dict(gold_drops=2), dict(success=False)):
            agent = ReviewDrops(self.strategy, target=self.strategy["target"], origin="侵蚀隧洞")
            decision = agent.step(obs("BATTLE_RESULT", dict(self.result, **change), "first_drop"))
            self.assertIsNone(decision.command)
            self.assertEqual(decision.intent, "REVIEW")

    def test_ood_keeps_and_checks_summary(self):
        self.start()
        step = self.task.step(obs("RELIC", dict(self.item, set_verified=False), "lock", "discard"))
        self.assertEqual((step.intent, step.item_decision), ("CLOSE_DROPS", "KEEP"))
        self.assertIn("feedback", self.task.history[0])
        self.assertEqual(
            self.task.step(obs("BATTLE_RESULT", dict(self.result, marks=["lock"]))).intent, "REVIEW"
        )

    def test_ambiguous_second_item_stops(self):
        self.result.update(gold_drops=2, marks=["none", "none"])
        self.start()
        panel = obs("RELIC", dict(self.item, main="未知"), "next")
        self.assertEqual(self.task.step(panel).intent, "NEXT_DROP")
        self.assertEqual(self.task.step(panel).intent, "REVIEW")
