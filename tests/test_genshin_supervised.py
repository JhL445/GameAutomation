"""Deterministic Genshin daily transitions. No desktop, session, network or account."""

from contextlib import nullcontext
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.claude_transport import ReadDeadline
from apps.ext_control import operations
from apps.field_routine import Review
from apps.genshin.daily import Daily, debit, number
from apps.genshin.live_daily import Session
from apps.genshin.supervision import Entry
from apps.recovery import Supervisor
from scripts.probe_genshin_training import preserve_failure
from tests.test_observation import sample
from visual_processing.games.genshin_menu import welkin_receipt


def initial():
    return dict(
        spent=0,
        budget=120,
        pending=None,
        stop="running",
        day="2026-12-23",
        events=[],
        review=[],
        daily=False,
        version="test",
        target="甲",
        target_verified=True,
    )


class LedgerTests(TestCase):
    def test_commission_continuation_cannot_reenter_farm_or_skip_receipt(self):
        for scene in ("NEED_RESIN", "DAILY_DONE"):
            r = dict(initial(), closeout_only=True, pending="commission")
            step = Mock(return_value={"scene": scene, "reason": "进度=0"})
            with self.assertRaises(Review):
                Daily(r, lambda: None).run(step)
            self.assertEqual(step.call_count, 1)
            self.assertEqual(step.call_args.args[:2], ("daily", ["DAILY_DONE"]))
            self.assertFalse(r["daily"])
            self.assertEqual(r["pending"], "commission")

    def test_only_original_instance_may_resume_pending_commission(self):
        from apps.genshin.commission import held_commission

        key = "a" * 32
        r = dict(
            initial(),
            game="genshin",
            mode="production",
            node="daily",
            pending="commission",
            run_id=key,
            launch_owner=[1, 2, 3],
            disposition="escalate",
            account="test",
            spent=120,
            stop="external_escalate",
        )
        j = SimpleNamespace(log={key: r}, game="genshin", account="test")
        with patch("apps.genshin.commission.read", return_value=dict(r)):
            self.assertIs(held_commission(j, r["day"], (1, 2, 3)), r)
            with self.assertRaises(Review):
                held_commission(j, r["day"], (1, 2, 4))
            for edit in (
                dict(pending="resin"),
                dict(stop="running"),
                dict(day="next"),
                dict(closeout_only=True),
                dict(daily=True),
                dict(account="other"),
            ):
                j.log[key] = dict(r, **edit)
                with self.assertRaises(Review):
                    held_commission(j, r["day"], (1, 2, 3))

    def test_dialogue_advance_is_not_daily_proof(self):
        from visual_processing.games.genshin_rewards import reward_dialogue

        lines = Mock()
        for speaker, line, advance in (
            ("凯瑟琳", "感谢你完成了今天的委托,这是给你的奖励。", True),
            ("凯瑟琳", "向着星辰与深渊！", False),
            ("其他人", "感谢你完成了今天的委托，这是给你的奖励。", False),
        ):
            lines.line.side_effect = [speaker, line]
            cue = reward_dialogue(lines)
            self.assertEqual(bool(cue), advance)
            if advance:
                self.assertEqual(cue.kind, "REWARD_DIALOGUE")

    def test_queued_notification_is_not_a_model_turn(self):
        from apps.claude_transport import queued_only
        from uuid import uuid4

        cfg = SimpleNamespace(resume=str(uuid4()))
        ref = "GA-CH-123456789ABC"
        with (
            TemporaryDirectory() as temp,
            patch("pathlib.Path.home", return_value=Path(temp)),
            patch("apps.claude_channel.BASE", Path("project/.local/claude-channel")),
        ):
            path = Path(temp) / ".claude" / "projects" / "project" / (cfg.resume + ".jsonl")
            path.parent.mkdir(parents=True)
            row = {
                "type": "queue-operation",
                "operation": "enqueue",
                "content": f'<channel ref="{ref}">',
            }
            path.write_text(json.dumps(row) + "\n", encoding="utf8")
            self.assertTrue(queued_only(cfg, ref))
            self.assertFalse(queued_only(cfg, "GA-CH-012345678900"))
            with path.open("a", encoding="utf8") as output:
                print(json.dumps(dict(row, operation="dequeue")), file=output)
            self.assertFalse(queued_only(cfg, ref))

    def test_held_owner_cannot_change_or_skip_pending_charge(self):
        from apps.genshin.live_daily import held_start

        key = "a" * 32
        r = dict(
            initial(),
            game="genshin",
            mode="production",
            node="signin",
            stop="external_hold",
            run_id=key,
            launch_owner=[1, 2, 3],
            disposition="hold",
        )
        j = SimpleNamespace(log={key: r})
        with patch("apps.growth.read", return_value=dict(r)):
            self.assertIs(held_start(j, r["day"], (1, 2, 3)), r)
            for day, who in [(r["day"], (1, 2, 4)), ("2026-12-24", (1, 2, 3))]:
                with self.assertRaises(Review):
                    held_start(j, day, who)
            r["pending"] = "resin"
            with self.assertRaisesRegex(Review, "not_resumable"):
                held_start(j, r["day"], (1, 2, 3))

    def test_held_defeat_after_automatic_return_requires_world_pair(self):
        from apps.genshin.live_daily import recovery_scene

        pair = [SimpleNamespace(pixels=None), SimpleNamespace(pixels=None)]
        probe = Mock()
        with patch("apps.genshin.live_daily.combat_scene") as scene:
            scene.return_value = "DOWN"
            self.assertEqual(recovery_scene(None, probe, pair), "DOWN")
            scene.return_value = "UNKNOWN"
            probe.match.side_effect = [True, False, True, True]
            self.assertIsNone(recovery_scene(None, probe, pair))
            self.assertEqual(recovery_scene(None, probe, pair), "WORLD")
            for scene.return_value in ("FIGHT", "CLEAR", "PAUSED", "TRANSITION", "START"):
                self.assertIsNone(recovery_scene(None, probe, pair))

    def test_held_defeat_is_not_a_normal_resume_or_permission_to_spend(self):
        from apps.genshin.live_daily import held_start

        key = "a" * 32
        frame = dict(scene="DOWN", session_id="x", frame_id=5)
        r = dict(
            initial(),
            game="genshin",
            mode="production",
            node="combat",
            stop="revive_limit",
            run_id=key,
            launch_owner=[1, 2, 3],
            disposition="hold",
            account="test",
            restores=2,
            events=[dict(node="combat", scene="DOWN", frame=frame)],
            frame=frame,
        )
        j = SimpleNamespace(log={key: r}, account="test")
        with patch("apps.growth.read", return_value=dict(r)):
            with self.assertRaises(Review):
                held_start(j, r["day"], (1, 2, 3))
            self.assertIs(held_start(j, r["day"], (1, 2, 3), recovery="heal"), r)
            for edit in (
                dict(pending="resin"),
                dict(spent=20),
                dict(restores=1),
                dict(stop="CANCELLED"),
                dict(frame={}),
                dict(account="other"),
            ):
                j.log[key] = dict(r, **edit)
                with self.assertRaises(Review):
                    held_start(j, r["day"], (1, 2, 3), recovery="retry")

    def test_receipt_requires_all_three_anchors(self):
        lines = Mock()
        lines.line.side_effect = ["获得", "90", "点击空白区域继"]
        lines.read.return_value = "点击空白区域继续"
        self.assertTrue(welkin_receipt(lines))
        lines.line.side_effect = ["获得", "90", "点击空白区域继"]
        lines.read.return_value = "点击确认购买"
        self.assertFalse(welkin_receipt(lines))
        lines.line.side_effect = ["获得", "900"]
        self.assertFalse(welkin_receipt(lines))

    def route(self, r, after):
        def answer(node, expected, detail):
            scene, reason = expected[0], "verified"
            if node == "daily" and not r["spent"]:
                scene, reason = "NEED_RESIN", "进度=0"
            if node == "plan":
                reason = "角色=甲，副本=乙，开放"
            if node == "seek":
                reason = "树脂=" + str(180 - r["spent"]) + "，费用=40"
            if node == "pay":
                self.assertIsNone(r["pending"])
                r["pending"] = "resin"
            if node == "drops":
                reason = "树脂=" + str(after - r["spent"])
            return dict(scene=scene, reason=reason)

        Daily(r, lambda: None).run(answer)

    def test_unpaid_seek_continues_at_tree_once(self):
        r = dict(
            initial(),
            signin="NO_SIGNIN",
            selection={"kind": "artifact", "stage": "乙"},
            seek_origin="held",
            seek_remaining=120,
        )
        self.route(r, 140)
        nodes = [e["node"] for e in r["events"]]
        self.assertEqual(nodes[:3], ["seek", "pay", "drops"])
        self.assertEqual(nodes.count("entry"), 2)
        self.assertEqual(nodes.count("pay"), 3)
        self.assertEqual(r["spent"], 120)
        self.assertTrue(r["daily"])
        with self.assertRaisesRegex(Review, "invalid_seek_context"):
            self.route(
                dict(initial(), pending="resin", seek_origin="held", seek_remaining=120), 140
            )

    def test_daily_and_pass_require_separate_evidence(self):
        r = initial()
        self.route(r, 140)
        self.assertEqual((r["spent"], r["daily"], r["stop"]), (120, True, "finish"))
        self.assertEqual(r["selection"]["stage"], "乙")
        self.assertEqual([e["node"] for e in r["events"]][-4:], ["daily", "pass", "pass", "world"])
        self.assertEqual(sum(e["node"] == "pay" for e in r["events"]), 3)

    def test_ambiguous_settlement_stops_before_next_charge(self):
        r = initial()
        with self.assertRaisesRegex(Review, "resin_mismatch"):
            self.route(r, 180)
        self.assertEqual((r["spent"], r["pending"], r["daily"]), (0, "resin", False))
        self.assertEqual(sum(e["node"] == "pay" for e in r["events"]), 1)

    def test_last_defeat_still_returns_to_statue_without_fourth_attempt(self):
        r = dict(initial(), selection={"stage": "冬隙", "kind": "artifact"}, signin="NO_SIGNIN")
        retries = []

        def step(node, expected, detail):
            if node == "daily":
                return dict(scene="NEED_RESIN", reason="进度=0")
            if node == "entry":
                self.assertEqual(detail["target"], "冬隙")
                self.assertLess(len(retries), 3)
                return dict(scene="START")
            if node == "combat":
                return dict(scene="DOWN")
            self.assertEqual(node, "revive")
            retries.append(detail["retry"])
            return dict(scene="HEALED")

        with self.assertRaisesRegex(Review, "healed_retry_limit"):
            Daily(r, lambda: None).run(step)
        self.assertEqual(retries, [True, True, False])
        self.assertEqual((r["restores"], r["spent"], r["daily"], r["pending"]), (3, 0, False, None))
        self.assertEqual(r["events"][-1]["scene"], "HEALED")

    def test_recovery_is_not_counted_without_a_confirmed_heal(self):
        r = dict(
            initial(),
            selection={"stage": "冬隙", "kind": "artifact"},
            signin="NO_SIGNIN",
            defeat_retries=2,
            restores=2,
        )

        def step(node, expected, detail):
            if node == "daily":
                return dict(scene="NEED_RESIN", reason="进度=0")
            if node == "entry":
                return dict(scene="DOWN")
            self.assertEqual(node, "revive")
            return dict(scene="WORLD")

        with self.assertRaisesRegex(Review, "unexpected_destination"):
            Daily(r, lambda: None).run(step)
        self.assertEqual(r["restores"], 2)
        self.assertFalse(r.get("recovered_party"))
        self.assertIsNone(number("树脂=180，树脂=160", "树脂", 200))
        self.assertFalse(debit(100, 99, 1))

    def test_done_never_farms_and_pass_may_end(self):
        r = initial()

        def answer(node, expected, detail):
            if node == "pass":
                return {"scene": "PASS_ENDED", "reason": "ended"}
            return {"scene": expected[0], "reason": "verified"}

        Daily(r, lambda: None).run(answer)
        self.assertEqual((r["spent"], r["pass_rewards"], r["daily"]), (0, "ended", True))

    def test_read_and_decision_are_separate(self):
        record = {}
        clock = ReadDeadline(0, 65, record)
        clock.check(25, False)
        clock.check(34, True)
        clock.check(58, True)
        with self.assertRaises(TimeoutError):
            clock.check(59, True)
        self.assertEqual(record["timeout_stage"], "decision")

    def test_failure_preserves_owned_window_but_explicit_abort_closes(self):
        for choice in (None, "hold", "abort", "restart"):
            worker = SimpleNamespace(hold_owned=False)
            s = Supervisor("genshin", owned=True, disposition=choice)
            with self.assertRaises(Review), preserve_failure(worker, s):
                raise Review("blocked")
            self.assertEqual(worker.hold_owned, choice in (None, "hold"))

    def test_only_genshin_controls(self):
        for game in ("starrail", "zzz", "wuthering", "nte", "genshin"):
            self.assertEqual("genshin_events" in operations(game), game == "genshin")
            self.assertEqual("genshin_pass" in operations(game), game == "genshin")


class HandoffTests(TestCase):
    def setUp(self):
        self.a = Mock(mode="live", provider_name="Claude", bound_game="genshin")
        self.a.cfg.tool_access = "full"
        self.s = Supervisor("genshin", self.a, owned=True)
        self.pixels = np.zeros((1080, 1920, 4), dtype=np.uint8)
        self.count = 0

    def frame(self):
        self.count += 1
        return sample(self.count, pixels=self.pixels, game="genshin")

    @patch("apps.agent_recovery.blank_prompt", return_value=None)
    def test_entry_full_handoff_after_blessing(self, _):
        entry = Entry(self.s)
        entry.sent_once("blessing")
        entry.review.enable(Mock())
        self.a.review.return_value = {"choice": "rejoin", "scene": "WORLD", "reason": "HUD"}
        self.assertTrue(entry.recover(self.frame(), None, "timeout"))
        call = self.a.review.call_args.kwargs
        self.assertFalse(call["pending"])
        self.assertIn("control", call["control"]["allowed"])
        self.assertNotIn("BLESSING", call["control"]["expected"])
        self.assertEqual(entry.resolve(self.frame(), None), "WORLD")
        self.pixels.fill(255)
        self.assertIsNone(entry.resolve(self.frame(), None))

    @patch("apps.agent_recovery.blank_prompt", return_value=None)
    def test_two_inputs_then_rejoin_with_new_frames(self, _):
        ctrl = Mock()
        ctrl.perform.side_effect = lambda f, c: SimpleNamespace(
            session_id=f.session_id,
            frame_id=f.frame_id,
            state="SENT",
            completed_ns=f.captured_ns + 1,
        )
        self.a.review.side_effect = [
            dict(
                choice="control",
                scene="SIGNIN",
                reason="open",
                command={"op": "click_element", "x": 150, "y": 312},
            ),
            dict(
                choice="control",
                scene="SIGNIN",
                reason="claim",
                command={"op": "click_element", "x": 234, "y": 371},
            ),
            dict(choice="rejoin", scene="SIGNIN_DONE", reason="received"),
        ]
        with (
            TemporaryDirectory() as temp,
            patch("apps.genshin.live_daily.Genshin"),
            patch("scripts.probe_genshin_handbook.HandbookProbe") as probe,
        ):
            probe.return_value.match.return_value = False
            m = Session(None, None, Path(temp), self.s, initial(), lambda: None, lambda: None)
            m.frame = lambda cam: self.frame()
            r = m.follow(None, ctrl, "signin", ["SIGNIN_DONE"], {"goal": "test"})
            self.assertEqual(r["scene"], "SIGNIN_DONE")
            self.assertEqual(ctrl.perform.call_count, 2)
            self.assertEqual(len(self.s.reviews), 3)
            self.assertTrue(all(i["status"] != "open" for i in self.s.incidents))

    def test_full_advisor_bypasses_training_branch(self):
        from scripts.field_daily import game_day, live

        args = SimpleNamespace(
            advisor=self.a,
            game="genshin",
            account="test",
            budget=120,
            day=game_day(8),
            utc_offset=8,
        )
        with (
            patch("scripts.field_daily.Journal") as journal,
            patch("ext_intf.windows.launch_lock", return_value=nullcontext()),
            patch("apps.genshin.live_daily.run") as full,
        ):
            journal.return_value.prepare.return_value = (120, ())
            self.assertIs(live(args), full.return_value)
            full.assert_called_once()

    @patch("apps.agent_recovery.blank_prompt", return_value=None)
    @patch("apps.genshin.tree_tracking.prompt_onset", return_value=False)
    def test_tree_payment_and_read_only_loot(self, _prompt, _):
        ctrl = Mock()
        ctrl.perform.side_effect = lambda f, c: SimpleNamespace(
            session_id=f.session_id,
            frame_id=f.frame_id,
            state="SENT",
            completed_ns=f.captured_ns + 1,
        )
        self.a.review.side_effect = [
            dict(choice="rejoin", scene="TREE", reason="树脂=160，费用=40"),
            dict(
                choice="control",
                scene="RESIN",
                reason="40",
                command={"op": "click_element", "x": 674, "y": 500},
            ),
            dict(choice="rejoin", scene="LOOT", reason="树脂=120"),
        ]
        with (
            TemporaryDirectory() as temp,
            patch("apps.genshin.live_daily.Genshin"),
            patch("scripts.probe_genshin_handbook.HandbookProbe") as probe,
            patch("apps.genshin.agent.steer", return_value=None),
        ):
            probe.return_value.match.return_value = False
            m = Session(None, None, Path(temp), self.s, initial(), lambda: None, lambda: None)
            m.frame = lambda cam: self.frame()
            for node, scene in (("seek", "TREE"), ("pay", "SUBMITTED"), ("drops", "LOOT")):
                result = m.follow(None, ctrl, node, [scene], {"goal": "test"})
                self.assertEqual(result["scene"], scene)
            self.assertNotIn("control", self.a.review.call_args.kwargs["control"]["allowed"])
            self.assertEqual(ctrl.perform.call_count, 1)
            self.pixels.fill(255)
            with self.assertRaisesRegex(Review, "payment_view_changed"):
                m.follow(None, ctrl, "pay", ["SUBMITTED"], {})
            self.assertEqual(ctrl.perform.call_count, 1)
