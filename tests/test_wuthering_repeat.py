"""Offline proof that a successful settlement can lead straight to another challenge."""

from unittest import TestCase

from apps.field_routine import Routine
from scripts.field_daily import scenario
from tests.test_field_progress import StagedPort


class RepeatPort(StagedPort):
    def __init__(self, rows, bad_pair=False):
        super().__init__("wuthering", rows)
        self.reentries = []
        self.bad_pair = bad_pair
        self.guide_reads = 0

    def balance(self):
        self.guide_reads += 1
        return super().balance()

    def perform(self, action, before, plan, balance, *, progress=None):
        row = super().perform(action, before, plan, balance, progress=progress)
        if action == "challenge":
            self.reentries.append((plan.previous_multiplier, plan.multiplier))
            if plan.budget and plan.remaining > plan.payment:
                row.pop("view")
                row.update(
                    at_settlement=True,
                    repeat_readings=[
                        row["balance_after"],
                        row["balance_after"] + int(self.bad_pair),
                    ],
                )
        return row


class RechallengeTests(TestCase):
    def test_round_forecast_is_bounded_by_both_balance_and_budget(self):
        from apps.wuthering.controller import planned_rounds, repeat_candidate

        args = dict(remaining=180, balance=195, budget=240, unit=60, double=True)
        self.assertEqual(planned_rounds(**args), [2, 1])
        for key, value, expected in (
            ("balance", 115, [1]),
            ("budget", 120, [2]),
            ("remaining", None, None),
            ("balance", 15, []),
            ("double", False, [1, 1, 1]),
            ("remaining", 0, []),
        ):
            self.assertEqual(planned_rounds(**{**args, key: value}), expected)
        debit = dict(paid_from=195, cost=120, remaining=180, budget=240, unit=60)
        self.assertEqual(repeat_candidate(**debit, readings=[75, 75]), "rechallenge")
        self.assertEqual(repeat_candidate(**debit, readings=[75, 74]), "verify")

    def test_single_share_still_rechallenges_without_increasing_budget(self):
        ctx, rows = scenario("wuthering", "tacet_180")
        ctx.update(double_claim=False, budget=120)
        rows[4]["view"].update(waveplate_task_remaining=120, balance=128)
        rows[5].update(cost=60, multiplier=1, balance_before=128, balance_after=68)
        rows[5]["view"]["balance"] = 68
        rows[6].update(balance_before=68, balance_after=8)
        for row in rows[6:]:
            if "balance" in row["view"]:
                row["view"]["balance"] = 8
        port = RepeatPort(rows)
        report = Routine(ctx, "production").run(port)
        self.assertEqual(report["stop"], "finish", report.get("failure"))
        self.assertEqual(port.reentries, [(None, 1), (1, 1)])
        self.assertEqual((port.guide_reads, report["spent"], report["pending"]), (1, 120, None))

    def test_tacet_double_then_single_same_session(self):
        ctx, rows = scenario("wuthering", "tacet_180")
        port = RepeatPort(rows)
        report = Routine(ctx, "production").run(port)
        self.assertEqual(report["stop"], "finish", report.get("failure"))
        self.assertEqual(port.reentries, [(None, 2), (2, 1)])
        self.assertEqual(
            [
                (e["round_index"], e["rounds_total"], e["remaining_costs"])
                for e in report["events"]
                if e["action"] == "challenge"
            ],
            [(1, 2, [120, 60]), (2, 2, [60])],
        )
        self.assertEqual(port.guide_reads, 1)
        self.assertEqual(report["spent"], 180)
        self.assertIsNone(report["pending"])
        events = [e for e in report["events"] if e["action"] == "challenge"]
        self.assertEqual([e["cost"] for e in events], [120, 60])
        self.assertTrue(events[0]["repeat_observation"]["executed"])
        self.assertTrue(all(e["echo"] == "game_managed" and e["unit_cost"] == 60 for e in events))
        self.assertEqual(len({e["batch"] for e in events}), 2)

    def test_tacet_unverified_repeat_stays_pending(self):
        ctx, rows = scenario("wuthering", "tacet_180")
        port = RepeatPort(rows, bad_pair=True)
        report = Routine(ctx, "production").run(port)
        self.assertEqual(
            (report["stop"], report["pending"]), ("unverified_rechallenge", "challenge")
        )
        self.assertEqual(len(port.reentries), 1)
        self.assertEqual(report["spent"], 0)

    def test_same_instance_one_guide_read_three_independent_settlements(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        port = RepeatPort(rows)
        result = Routine(ctx, "production").run(port)
        self.assertEqual(result["stop"], "finish", result.get("failure"))
        self.assertTrue(result["daily"])
        self.assertEqual(port.guide_reads, 1)
        self.assertEqual(port.reentries, [(None, 2), (2, 2), (2, 1)])
        events = [x for x in result["events"] if x["action"] == "challenge"]
        self.assertEqual([e["cost"] for e in events], [80, 80, 40])
        self.assertEqual(len({e["batch"] for e in events}), 3)
        self.assertTrue(all(e["repeat_observation"]["executed"] for e in events[:-1]))
        self.assertEqual(result["spent"], 200)

    def test_mismatched_reading_never_starts_second_round(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        port = RepeatPort(rows, True)
        result = Routine(ctx, "production").run(port)
        self.assertEqual(result["stop"], "unverified_rechallenge")
        self.assertEqual(result["pending"], "challenge")
        self.assertEqual(len(port.reentries), 1)
