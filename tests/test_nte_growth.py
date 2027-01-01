"""No game or external account needed for the policy simulations."""

from dataclasses import asdict
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.nte.agent import STAGE, Routine
from apps.nte.refill import refill
from apps.nte.strategy import CLOCK, DARK, DOVE, LIGHT, SOURCE, TARGET, choose, grade
from ext_intf import LaunchError
from scripts.nte_daily import already_complete, game_day

TARGET_PAGE = {
    "source": SOURCE,
    "name": TARGET,
    "set": LIGHT,
    "verified": True,
    "olive_missing": 20,
}


class GrowthTests(TestCase):
    def setUp(self):
        self.local = choose("alias", "2026-12-16", TARGET_PAGE)
        self.ext = dict(asdict(self.local), stage=CLOCK[0], level=CLOCK[1])
        self.history = dict(
            self.ext, day="2026-12-09", settled=True, pending=False, mode="production"
        )

    def pick(self, **kw):
        return choose("alias", self.local.day, TARGET_PAGE, **kw)

    def test_history_limits(self):
        self.assertEqual(self.local.key, CLOCK)
        self.assertEqual(self.pick(external=self.ext).key, CLOCK)
        self.assertEqual(self.pick(history=[self.history]).source, "history")
        self.assertEqual(self.pick(history=[self.history], bag_full=True).key, STAGE)
        for update in (
            {"account": "b"},
            {"target": "other"},
            {"day": "2026-12-08"},
            {"day": "2026-12-17"},
            {"mode": "experiment"},
            {"pending": True},
            {"settled": False},
            {"cost": 80},
            {"version": "changed"},
            {"game": "zzz"},
        ):
            self.assertEqual(
                self.pick(history=[dict(self.history, **update)]).source, "target_recommendation"
            )

    def test_external_invalid(self):
        for update in (
            {"cost": 40.0},
            {"level": "VII"},
            {"day": "2026-12-12"},
            {"rules": "changed"},
            {"account": "b"},
        ):
            with self.assertRaises(LaunchError):
                self.pick(external=dict(self.ext, **update))
        with self.assertRaises(LaunchError):
            self.pick(external=self.ext, bag_full=True)

    def test_unknown(self):
        for snapshot in (
            None,
            dict(TARGET_PAGE, source="party"),
            dict(TARGET_PAGE, verified=False),
            dict(TARGET_PAGE, name="other"),
        ):
            self.assertEqual(choose("alias", self.local.day, snapshot).key, STAGE)

    def test_grade(self):
        cards = {
            name: dict(
                main=[element],
                core=["暴击率", "暴击伤害"],
                subs=["暴击率", "暴击伤害", "攻击力%", "伤害增加"],
                hold_if=[],
            )
            for name, element in ((LIGHT, "光"), (DARK, "暗"))
        }
        plan = self.pick(external=dict(self.ext, advice={"cards": cards}))
        card = {
            "id": "1",
            "batch": "b",
            "mark": "none",
            "equipped": False,
            "level": 0,
            "rank": "S",
            "new": True,
            "verified": True,
            "set": LIGHT,
            "main": "光",
            "subs": ["暴击率", "暴击伤害", "攻击力%", "伤害增加"],
        }
        self.assertEqual(grade(plan, card, "b"), "lock")
        self.assertEqual(grade(plan, dict(card, set=DARK, main="暗"), "b"), "lock")
        self.assertEqual(grade(self.local, card, "b"), "review")
        self.assertEqual(grade(self.pick(bag_full=True), card, "b"), "skip")
        self.assertEqual(grade(plan, dict(card, set=DARK), "b"), "review")
        self.assertEqual(
            grade(plan, dict(card, subs=["暴击率", "暴击伤害", "攻击力%", "防御力"]), "b"),
            "lock",
        )
        for update in (
            {"mark": "lock"},
            {"rank": "A"},
            {"level": 1},
            {"new": False},
            {"verified": False},
            {"batch": "a"},
            {"set": "other"},
            {"equipped": True},
            {"subs": ["unknown"]},
        ):
            self.assertEqual(grade(plan, dict(card, **update), "b"), "review")

    def test_daily_dove(self):
        p = Mock()
        p.travel.return_value = "DOVE"
        p.perform.side_effect = [
            "PASS",
            "TASKS_READY",
            "TASKS_OPEN",
            "LOGIN_TASK",
            "DAILY20",
            "FIGHT",
            "DOVE80",
            "FIGHT",
            "DOVE80",
            "FIGHT",
            "DOVE40",
            "WORLD",
            "PASS",
            "TASKS_RETURN",
            "TASKS_EARNED",
            "BOXES",
            "PRIZES",
            "DAILY_DONE",
            "TASKS_FINAL",
            "PASS_DONE",
        ]
        p.battle.return_value = "PAY"
        p.balance.side_effect = [200, 120, 40, 0]
        data = {}
        dove = dict(self.history, stage=DOVE[0], level=DOVE[1])
        self.assertEqual(self.pick(history=[dove]).key, CLOCK)
        plan = self.pick(history=[dove], bag_full=True)
        self.assertEqual((plan.source, plan.key), ("history", DOVE))
        Routine(p, data.update, plan=plan).run()
        self.assertEqual(data["spent"], 200)
        self.assertEqual(data["activity"], 100)
        self.assertEqual(p.battle.call_count, 3)
        p.process_drops.assert_not_called()

    def test_bag_full(self):
        p = Mock()
        p.travel.return_value = "CLOCK"
        p.perform.side_effect = [
            "PASS",
            "TASKS_OPEN",
            "DAILY20",
            "FIGHT",
            LaunchError("BAG_FULL", "full"),
        ]
        p.battle.return_value = "PAY"
        p.balance.return_value = 200
        data = {}
        with self.assertRaises(LaunchError):
            Routine(p, data.update, plan=self.pick(external=self.ext)).run()
        self.assertEqual(data["pending"], "claim_80")
        p.battle.assert_called_once()
        p.process_drops.assert_not_called()

    def test_vial(self):
        p = Mock()
        p.balance.side_effect = [30, 90]
        p.perform.side_effect = lambda step: step.after[0]
        data = {}
        with patch(
            "apps.nte.refill.supply",
            side_effect=[(0, None), (75, 1), (0, None), (74, 1)],
        ):
            self.assertEqual(refill(p, "DOVE", 80, data.update), 90)
        self.assertEqual(data["quantity"], 1)
        self.assertEqual(data["refill_source"], "VIAL")
        self.assertIsNone(data["pending"])

    def test_stop_before_use(self):
        p = Mock()
        p.balance.return_value = 0
        p.perform.side_effect = lambda step: step.after[0]
        with (
            patch("apps.nte.refill.supply", side_effect=[(0, None), (20, 3)]),
            self.assertRaises(LaunchError),
        ):
            refill(p, "CLOCK", 40, Mock())
        self.assertNotIn("use_supply", [c.args[0].name for c in p.perform.call_args_list])

    def test_uncertain_refill(self):
        p = Mock()
        p.balance.side_effect = [10, 10]
        p.perform.side_effect = lambda step: step.after[0]
        data = {}
        with (
            patch("apps.nte.refill.supply", return_value=(80, 70)),
            self.assertRaises(LaunchError),
        ):
            refill(p, "DOVE", 80, data.update)
        self.assertEqual(data["pending"], "refill")
        self.assertEqual([c.args[0].name for c in p.perform.call_args_list].count("use_supply"), 1)

    def test_skip_requires_complete_receipts(self):
        p = self.local
        result = dict(
            asdict(p),
            status="complete",
            mode="production",
            signin="seven_claimed",
            activity=100,
            boxes=5,
            pass_tasks=4,
        )
        self.assertTrue(already_complete(result, p.account, p.day))
        for key, value in (
            ("day", "2026-12-15"),
            ("account", "other"),
            ("pending", "claim"),
            ("mode", "offline"),
            ("boxes", 4),
            ("pass_tasks", 3),
            ("signin", "review_event"),
        ):
            self.assertFalse(already_complete({**result, key: value}, p.account, p.day))

    def test_cn_day(self):
        self.assertEqual(
            game_day(datetime(2026, 12, 15, 20, 59, tzinfo=timezone.utc)), "2026-12-15"
        )
        self.assertEqual(game_day(datetime(2026, 12, 15, 21, tzinfo=timezone.utc)), "2026-12-16")
