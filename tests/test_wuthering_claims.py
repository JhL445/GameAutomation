"""Wuthering Waves reward quantity tests. No game input, network or active journal."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps import field_single
from apps.field_routine import Routine
from apps.wuthering import agent, strategy
from ext_intf import LaunchError
from scripts.field_daily import Journal, Offline, Review, scenario, simulate


class WaveplateClaims(TestCase):
    def test_two_shares_are_one_clear(self):
        for goal, expected in ((120, [80, 40]), (180, [80, 80, 40])):
            r = simulate("wuthering", f"waveplate_{goal}")
            events = [e for e in r["events"] if e["action"] == "challenge"]
            self.assertEqual(r["stop"], "finish")
            self.assertEqual(r["selection"]["cost"], 40)
            self.assertEqual([e["cost"] for e in events], expected)
            self.assertEqual([e["multiplier"] for e in events], [v // 40 for v in expected])
            self.assertEqual(r["spent"], sum(expected))
            self.assertTrue(all(e["balance"] - e["balance_after"] == e["cost"] for e in events))

    def test_multiplier_is_bounded(self):
        decide = strategy.reward_multiplier
        self.assertEqual(decide(60, 100, 100), 2)
        self.assertEqual(decide(None, 100, 100, farm=True), 2)
        for args in [(None, 100, 100), (40, 100, 100), (120, 79, 240), (120, 100, 79)]:
            self.assertEqual(decide(*args), 1)
        self.assertEqual(decide(None, 240, 240, farm=True, stalled=1), 1)
        ctx, rows = scenario("wuthering", "normal")
        r = Routine(dict(ctx, double_claim=True, budget=40), "simulation").run(
            Offline("wuthering", rows)
        )
        self.assertEqual((r["stop"], r["spent"]), ("budget", 40))

    def test_unknown_task_only_farms_in_sweep_and_cannot_restart_to_reset_stall(self):
        ctx, rows = scenario("wuthering", "waveplate_120")
        for row in rows:
            view = row["view"]
            if view["scene"] == "daily":
                view.update(
                    waveplate_task_remaining=None,
                    claimed_tiers=None,
                    claimable=None,
                    task_ready=None,
                )
        r = Routine(ctx, "simulation").run(Offline("wuthering", rows))
        self.assertEqual((r["spent"], r["stop"]), (0, "inspect_activity"))
        with TemporaryDirectory() as folder:

            def journal():
                return Journal(Path(folder), "wuthering", ctx["account"])

            store = journal()
            ctx["budget"] = 240
            r = Routine(ctx, "simulation", farm=True, save=store.save).run(
                Offline("wuthering", rows)
            )
            self.assertEqual((r["spent"], r["stop"]), (80, "no_progress"))
            ctx["budget"] = journal().prepare(ctx["day"], 240)[0]
            ctx["progress_guard"] = journal().waveplate_guard(ctx["day"])
            self.assertEqual(ctx["budget"], 160)
            r = Routine(ctx, "simulation", farm=True).run(Offline("wuthering", rows))
            self.assertEqual((r["spent"], r["stop"]), (0, "no_progress"))

    def test_missing_evidence_cannot_be_retried(self):
        for mismatch in (
            {"cost": 40},
            {"multiplier": 1},
            {"balance_after": 161},
            {"settled": False},
        ):
            with self.subTest(mismatch=mismatch), TemporaryDirectory() as folder:
                ctx, rows = scenario("wuthering", "waveplate_120")
                next(r for r in rows if r["ack"] == "challenge").update(mismatch)
                store = Journal(Path(folder), "wuthering", ctx["account"])
                r = Routine(ctx, "simulation", save=store.save).run(Offline("wuthering", rows))
                self.assertEqual((r["pending"], r["stop"]), ("challenge", "unverified_settlement"))
                with self.assertRaises(Review):
                    Journal(Path(folder), "wuthering", ctx["account"]).prepare(ctx["day"], 240)

    def test_independent_balance_read_after_a_double_claim(self):
        p = SimpleNamespace(game="wuthering")
        m = Mock(game=p.game, version=strategy.VERSION)
        m.daily.return_value = {"complete": False}
        kwargs = {"stage": strategy.DEFAULT, "balance": 111, "multiplier": 2}
        with (
            TemporaryDirectory() as temp,
            patch.object(field_single, "traverse") as walk,
            patch.object(
                agent,
                "trial",
                return_value={"rewards": True, "multiplier": 2, "cost": 80},
            ) as trial,
            patch.object(field_single, "read_balance", side_effect=[31, 71]),
        ):
            for mutation in (
                {"balance": 79},
                {"multiplier": 3},
                {"multiplier": True},
                {"cost": 80},
            ):
                with self.assertRaises(LaunchError):
                    field_single.run_one(p, None, m, Path(temp) / "bad", **{**kwargs, **mutation})
            walk.assert_not_called()
            result = field_single.run_one(p, None, m, Path(temp) / "clear", **kwargs)
            self.assertEqual((result["balance_after"], result["cost"]), (31, 80))
            self.assertEqual(trial.call_args.kwargs["multiplier"], 2)
            with self.assertRaises(LaunchError):
                field_single.run_one(p, None, m, Path(temp) / "mismatch", **kwargs)
