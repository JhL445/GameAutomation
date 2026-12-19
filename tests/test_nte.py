"""Offline policy and safety cases. No dependency on private traces."""

from datetime import UTC
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from apps.nte.agent import STAGE, Login, Routine, settlement
from apps.nte.battle import direction
from ext_intf import LaunchError
from scripts.nte_daily import Journal
from visual_processing.games.nte import Vision


class DailyTests(TestCase):
    def test_resume_free_gift_only_after_a_same_day_receipt(self):
        from datetime import datetime, timedelta

        from scripts.nte_daily import gift_checkpoint

        now = datetime.now(UTC)
        row = {
            "game": "nte",
            "mode": "production",
            "status": "review",
            "node": "world",
            "reason": "GIFT_PROMPT",
            "preserved": True,
            "pending": "claim_signin",
            "spent": 0,
            "gift": {"day": 3},
            "updated": now.isoformat(),
            "trace_point": {
                "event": "result",
                "observed": "GIFT_RECEIPT",
                "trace": "003-claim_signin",
            },
        }
        self.assertTrue(gift_checkpoint(row))
        for diff in (
            {"pending": "claim_40"},
            {"spent": 40},
            {"gift": None},
            {"preserved": False},
            {"trace_point": {}},
            {"updated": ""},
            {"updated": (now - timedelta(days=1)).isoformat()},
        ):
            self.assertFalse(gift_checkpoint({**row, **diff}))

    def test_new_target_does_not_inherit_old_plan(self):
        from apps.nte.strategy import SOURCE, choose

        plan = choose("test", "2026-12-19", {"source": SOURCE, "name": "妮夏", "verified": False})
        self.assertEqual(plan.key, STAGE)
        self.assertEqual(plan.source, "daily_only")
        self.assertIsNone(plan.target)

    def port(self):
        p = Mock()
        p.balance.side_effect = (331, 251, 172, 133)
        p.perform.side_effect = [
            "PASS",
            "TASKS_READY",
            "TASKS_OPEN",
            "LOGIN_TASK",
            "DAILY20",
            "MATERIALS",
            "MAP",
            "ARRIVED",
            "DOOR",
            "BOOK",
            "COIN",
            "FIGHT",
            "DOUBLE",
            "FIGHT",
            "DOUBLE",
            "FIGHT",
            "SINGLE",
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
        return p

    def test_clean(self):
        p = self.port()
        data = {}
        Routine(p, data.update).run()
        self.assertEqual(
            (data["spent"], data["balance"], data["boxes"], data["pass_tasks"]),
            (200, 133, 5, 4),
        )
        self.assertEqual([c.args for c in p.battle.call_args_list], [STAGE] * 3)
        self.assertIsNone(data["pending"])
        self.assertEqual(
            [
                c.args[0].name
                for c in p.perform.call_args_list
                if c.args[0].name.startswith("claim_")
            ],
            ["claim_80", "claim_80", "claim_40", "claim_pass"],
        )

    def test_no_second_debit(self):
        for uncertain in (None, 331, 211, 253):
            data = {}
            p = self.port()
            p.balance.side_effect = (331, uncertain)
            with self.assertRaises(LaunchError):
                Routine(p, data.update).run()
            self.assertEqual(data["pending"], "claim_80")
            self.assertEqual(p.battle.call_count, 1)

    def test_missing_budget_or_skill(self):
        for balance in (None, False, 199, 361):
            p = self.port()
            p.balance.side_effect = [balance]
            with self.assertRaises(LaunchError):
                Routine(p, Mock()).run()
            p.battle.assert_not_called()
        p = self.port()
        with self.assertRaises(LaunchError):
            Routine(p, Mock(), ("other", "VI")).run()
        p.perform.assert_not_called()

    def test_no_assumption_from_pass_or_failed_battle(self):
        p = self.port()
        p.perform.side_effect = ["PASS", "PASS_DONE"]
        with self.assertRaises(LaunchError):
            Routine(p, Mock()).run()
        p.battle.assert_not_called()
        p = self.port()
        p.battle.return_value = "VICTORY"
        with self.assertRaises(LaunchError):
            Routine(p, Mock()).run()
        self.assertEqual(p.perform.call_args.args[0].name, "enter")

    def test_entry_retry_bound(self):
        policy = Login()
        self.assertEqual(policy.decide("ENTRY", owned=True), "enter")
        self.assertEqual(policy.decide("ENTRY", owned=True, seconds=34), "wait")
        self.assertEqual(policy.decide("ENTRY", owned=True, pending=True, seconds=36), "wait")
        self.assertEqual(policy.decide("ENTRY", owned=True, seconds=36), "enter")
        self.assertEqual(policy.decide("ENTRY", owned=True, seconds=90), "wait")

    def test_network(self):
        policy = Login()
        self.assertEqual(policy.decide("ENTRY", owned=True), "enter")
        self.assertEqual(policy.decide("ENTRY", owned=True), "wait")
        self.assertEqual(policy.decide("UNKNOWN", owned=True, seconds=99), "wait")
        self.assertEqual(policy.decide("RECONNECT", owned=True, seconds=59), "wait")
        self.assertEqual(policy.decide("RECONNECT", owned=False, seconds=60), "review")
        self.assertEqual(policy.decide("RECONNECT", owned=True, seconds=61, pending=True), "review")
        self.assertEqual(
            [policy.decide("RECONNECT", owned=True, seconds=61) for _ in range(4)],
            ["restart"] * 3 + ["review"],
        )

    def test_journal_blocks_next_attempt(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            journal = Journal(root)
            journal(pending="claim_40")
            journal(status="review")
            with self.assertRaises(LaunchError):
                Journal(root)

    def test_numeric_evidence(self):
        reader = Mock()
        reader.read.side_effect = [251, 251, 133, 134]
        self.assertEqual(Vision.balance(reader, "DOUBLE", [None, None]), 251)
        self.assertIsNone(Vision.balance(reader, "SINGLE", [None, None]))
        with self.assertRaises(LaunchError):
            settlement(251, 80, "SINGLE", 171)
        settlement(251, 80, "DOUBLE", 172)

    def test_turn_and_back_up(self):
        self.assertEqual(direction(480, 455), "field_back")
        self.assertEqual(direction(475, 350), "field_walk")
        self.assertEqual(direction(345), "field_fine_left")
        self.assertEqual(direction(818), "field_right")
        with self.assertRaises(LaunchError):
            direction(None)
