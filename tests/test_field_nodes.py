"""No windows, controllers, accounts or private images required."""

import asyncio
from dataclasses import replace
from unittest import TestCase
from unittest.mock import AsyncMock

from apps.field_routine import Routine
from apps.genshin.controller import GuideRecovery
from apps.node_control import Workflow, profile
from apps.paired_control import PairGate
from apps.vision_review import validate
from scripts.field_daily import Offline, scenario
from tests.test_ia_nodes import obs


def picture(game, scene, index, at=None, **facts):
    o = obs(game, scene, index, at=at, **facts)
    o.frame = replace(o.frame, input_ready=False)
    return o


def pair(g, scene, index, t, **facts):
    for i in (0, 1):
        result = g.feed(picture(g.policy.game, scene, index + i, t + i * 0.1, **facts))
    return result


class FieldNodes(TestCase):
    def test_no_jump_to_pass_or_repeat_charge(self):
        for game in ("nte", "genshin"):
            flow = Workflow(game)
            flow.signal("ready")
            if game == "nte":
                flow.signal("stable")
            flow.signal("checked")
            with self.assertRaises(ValueError):
                flow.signal("verified", pending=True)
            flow.signal("shortfall")
            if game == "nte":
                flow.signal("selected")
            flow.signal("authorized")
            with self.assertRaises(ValueError):
                flow.signal("settled")
            if game == "genshin":
                flow.signal("matched")
            flow.signal("cleared")
            flow.signal("prompt")
            with self.assertRaises(ValueError):
                flow.signal("settled", pending=True)
            self.assertEqual(flow.signal("settled"), "daily")

    def test_field_specific_levels(self):
        for game, fps in (("genshin", 24), ("nte", 20)):
            p = profile(game)
            self.assertEqual(p.policy.select(picture(game, "FIGHT", 1)).fps, fps)
            self.assertEqual(p.policy.select(picture(game, "WORLD", 2)).level, "L3")
            o = picture(game, "RESIN" if game == "genshin" else "PAY", 3)
            o.detail = "L1"
            self.assertEqual(p.policy.decide(o).request.level, "L3")

    def test_native_bridge_and_wrong_session(self):
        g = PairGate("genshin")
        a, b = [picture("genshin", "WORLD", i) for i in (1, 2)]
        vp = AsyncMock()
        vp.process.side_effect = [a, b]
        self.assertEqual(asyncio.run(g.inspect(vp, (a.frame, b.frame))), "verified")
        self.assertEqual(g.locator.current, "world.WORLD")
        self.assertEqual(g.feed(a), "stale")
        b.frame = replace(b.frame, session_id="other")
        with self.assertRaises(ValueError):
            g.feed(b)

    def test_guide_waits_for_real_pairs(self):
        watch = GuideRecovery()

        def check(i, t, visible=False):
            return watch.check(picture("genshin", "WORLD", i, t).frame, visible, not visible)

        self.assertEqual(check(1, 0), "wait")
        self.assertEqual(check(16, 4), "wait")
        self.assertEqual(check(17, 4.1), "reread")
        self.assertEqual(check(18, 4.2, True), "book")
        self.assertEqual(watch.checks, 0)
        for i, t in enumerate([5, 8, 8.1, 10.2, 10.3, 12.4, 12.5], 19):
            status = check(i, t)
        self.assertEqual(status, "review")

    def test_old_receipt_frames_do_not_confirm_or_repeat(self):
        gate = PairGate("nte")
        self.assertEqual(pair(gate, "PAY", 1, 1), "verified")
        receipt = {
            "state": "SENT",
            "session_id": gate.last.frame.session_id,
            "frame_id": 2,
            "completed_ns": 2_000_000_000,
        }
        gate.sent(receipt, {"DOVE40"})
        self.assertEqual(pair(gate, "DOVE40", 3, 1.5, energy=1), "stale")
        self.assertNotEqual(pair(gate, "PAY", 5, 2.5), "verified")
        with self.assertRaises(ValueError):
            gate.sent(receipt, {"DOVE40"})
        self.assertEqual(pair(gate, "DOVE40", 7, 3, energy=1, cost=40), "verified")
        self.assertFalse(gate.expected)

    def test_direction_occlusion_does_not_resume_fight(self):
        gate = PairGate("nte")
        self.assertEqual(pair(gate, "FIGHT", 1, 1), "verified")
        for i in (3, 4):
            o = picture("nte", "VICTORY", i)
            o.issues.append("marker_occluded")
            status = gate.feed(o)
        self.assertEqual((status, gate.locator.current), ("watch", "seek.VICTORY"))
        self.assertIsNone(gate.last)
        self.assertNotEqual(pair(gate, "FIGHT", 5, 4.5), "verified")
        self.assertEqual(pair(gate, "LOOT", 7, 5, interaction_prompt=True), "verified")
        self.assertEqual(pair(gate, "PAY", 9, 6), "verified")
        self.assertEqual(pair(gate, "FULL", 11, 7), "blocked")
        self.assertIsNone(gate.last)

    def test_missing_reward_fields_and_exhaustion(self):
        gate = PairGate("genshin")
        self.assertEqual(pair(gate, "RESIN", 1, 1, resin_balance=120), "verified")
        gate.sent(
            {
                "state": "SENT",
                "session_id": gate.last.frame.session_id,
                "frame_id": 2,
                "completed_ns": 1_300_000_000,
            },
            {"LOOT"},
        )
        for i, t in enumerate([2, 6.1, 7.5, 9]):
            result = pair(gate, "WORLD", 3 + i * 2, t)
        self.assertEqual(result, "external_review")
        self.assertEqual(gate.locator.attempts, 3)
        self.assertTrue(gate.expected)
        self.assertEqual(pair(gate, "LOOT", 11, 10), "blocked")

    def test_completed_counter_alone_is_not_a_reward(self):
        for facts in (
            {"resin_progress": 120},
            {"commission_rewards": 4, "bonus_claimed": True},
        ):
            self.assertNotEqual(pair(PairGate("genshin"), "DAILY", 1, 1, **facts), "verified")
        gate = PairGate("nte")
        self.assertNotEqual(pair(gate, "DAILY_DONE", 1, 1, activity=100), "verified")
        self.assertEqual(pair(gate, "DAILY_DONE", 3, 2, activity=100, boxes=5), "verified")

    def test_no_progress_after_paid_batch(self):
        ctx, rows = scenario("genshin", "normal")
        rows[5]["view"]["resin_progress"] = 0
        r = Routine(ctx, "simulation").run(Offline("genshin", rows))
        self.assertEqual((r["spent"], r["pending"], r["stop"]), (40, None, "verify_resin_progress"))
        ctx["progress_guard"] = r["progress_guard"]
        r = Routine(ctx, "simulation").run(Offline("genshin", rows))
        self.assertEqual((r["spent"], r["stop"]), (0, "verify_resin_progress"))

    def test_late_credit_and_late_bonus_use_read_only_rechecks(self):
        ctx, rows = scenario("genshin", "normal")
        first = rows[5]
        credit = first.pop("view")
        first["read_daily"] = True
        rows[10:10] = [{"view": rows[9]["view"]}]
        rows[9]["view"] = rows[8]["view"]
        rows[6:6] = [{"view": rows[4]["view"]}, {"view": credit}]
        # Only in-memory injected feedback. Exercise the production read-back branch.
        r = Routine(ctx, "production").run(Offline("genshin", rows))
        self.assertEqual((r["node"], r["stop"], r["spent"]), ("done", "finish", 120))
        self.assertEqual(sum(e["action"] == "claim_bonus" for e in r["events"]), 1)
        self.assertEqual(sum(e.get("claim_rechecks", 0) for e in r["events"]), 1)

    def test_review_labels_are_game_scoped(self):
        validate({"scene": "DOVE40", "energy": 1}, "nte")
        validate({"scene": "DAILY", "commission_rewards": 4}, "genshin")
        for game, label in (
            ("genshin", {"scene": "DOVE40"}),
            ("nte", {"scene": "PAY", "energy": 30}),
            ("genshin", {"scene": "DAILY", "resin_balance": 120}),
        ):
            with self.assertRaises(ValueError):
                validate(label, game)
