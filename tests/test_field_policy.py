from pathlib import Path
from unittest import TestCase

from apps.field_daily import run
from apps.field_policy import GAMES, evaluate, handoff, recommendation, select
from scripts.simulate_field import fixture

ROOT = Path(__file__).resolve().parents[1] / "traces"


class SelectionTests(TestCase):
    def test_sources(self):
        for game, p in GAMES.items():
            for scenario, source in (
                ("local", "daily_only"),
                ("external", "external"),
                ("history", "history"),
                ("expired", "daily_only"),
                ("unknown", "daily_only"),
            ):
                with self.subTest(game=game, scenario=scenario):
                    r = run(**fixture(game, scenario))
                    self.assertEqual(r["stop"], "finish")
                    self.assertEqual(r["spent"], 120)
                    self.assertEqual(r["selection"]["source"], source)
                    self.assertTrue(r["last_daily"]["complete"])
                    self.assertEqual(
                        r["selection"]["stage"],
                        p.FARM if scenario == "external" else p.DEFAULT,
                    )
                    self.assertEqual(
                        [e["action"] for e in r["events"][-2:]],
                        ["claim_activity", "claim_tiers"]
                        if game == "wuthering"
                        else ["claim_commissions", "claim_bonus"],
                    )

    def test_history_scope(self):
        for game in GAMES:
            data = fixture(game, "history")
            ctx, row = data["ctx"], data["history"][0]
            for k, v in (
                ("target", "other"),
                ("day", "2026-12-16"),
                ("account", "other"),
                ("game", "other"),
                ("rules", None),
                ("pending", True),
                ("settled", False),
                ("version", "0"),
                ("cost", 80),
                ("mode", "simulation"),
            ):
                self.assertEqual(select(ctx, history=[dict(row, **{k: v})]).source, "daily_only", k)
            self.assertEqual(select(ctx, history=[dict(row, day="2026-12-08")]).source, "history")
            ext = handoff(select(ctx))
            self.assertEqual(select(ctx, external=ext, history=[row]).source, "external")
            self.assertIsNone(select(ctx, external=dict(ext, day="2026-12-14")))
            self.assertIsNone(select(dict(ctx, available={}), history=[row]))
            self.assertIsNone(select(dict(ctx, version="wrong")))
            self.assertIsNone(select(dict(ctx, available={row["stage"]: 80})))

    def test_history_overrides_fixed_route_only_while_usable(self):
        for game, policy in GAMES.items():
            data = fixture(game, "external")
            ctx = data["ctx"]
            row = dict(data["external"], mode="production", pending=False, settled=True)
            self.assertEqual(select(ctx, history=[row]).stage, policy.FARM)
            self.assertEqual(select(ctx).stage, policy.DEFAULT)
            limited = dict(ctx, available={policy.DEFAULT: 40})
            self.assertEqual(select(limited, history=[row]).stage, policy.DEFAULT)
            generic = dict(row, stage=policy.DEFAULT, cost=40, target=None)
            self.assertEqual(select(dict(limited, target={}), history=[generic]).source, "history")
            self.assertIsNone(select(dict(ctx, available={policy.FARM: row["cost"]})))

    def test_evidence(self):
        ctx = fixture("wuthering")["ctx"]
        t = ctx["target"]
        self.assertEqual(recommendation("wuthering", t)["stage"], "沉心域无音区")
        self.assertEqual(
            recommendation("wuthering", dict(t, domain="余烬终课", gold=[3, 46], fillable=False))[
                "stage"
            ],
            "余烬终课",
        )
        self.assertIsNone(recommendation("wuthering", dict(t, fillable=None)))
        ctx = fixture("genshin")["ctx"]
        t = ctx["target"]
        for changed in (
            {"source": "party"},
            {"count": 2},
            {"materials": [[0, 12], [11, 9], [1, 2]]},
            {"name": None},
        ):
            self.assertIsNone(recommendation("genshin", dict(t, **changed)))
        self.assertEqual(select(dict(ctx, available={"逆悬的冰河": 40})).source, "daily_only")


class DropTests(TestCase):
    def grade(self, game, changes, n=0):
        data = fixture(game, "external")
        drop = data["observations"][1]["drops"][n]
        return evaluate(
            select(data["ctx"], external=data["external"]), dict(drop, **changes), batch="sim-1"
        )[0]

    def test_protected(self):
        g = "genshin"
        for k, v in (
            ("verified", False),
            ("new", False),
            ("level", 1),
            ("stars", 4),
            ("mark", "locked"),
            ("mark", "discard"),
            ("equipped", True),
            ("set", "new_set"),
            ("game", "wrong"),
            ("batch", "old"),
            ("id", None),
            ("main", "???"),
        ):
            self.assertEqual(self.grade(g, {k: v}), "review", k)
        self.assertEqual(
            [self.grade(g, {}, i) for i in range(4)], ["lock", "discard", "lock", "review"]
        )

    def test_echo(self):
        data = fixture("wuthering", "external")
        self.assertNotIn("drops", data["observations"][1])
        self.assertEqual(run(**data)["stop"], "finish")
        data["observations"][1]["drops"] = [{"mark": "locked"}, {"mark": "discard"}, {}]
        self.assertEqual(
            evaluate(select(data["ctx"], external=data["external"]), {}, batch="sim-1"),
            ("skip", "game_managed_echo"),
        )
        result = run(**data)
        self.assertEqual(result["stop"], "finish")
        self.assertEqual(
            [e["action"] for e in result["events"]],
            ["challenge", "skip"] * 2 + ["claim_activity", "claim_tiers"],
        )
        self.assertEqual(
            [e["reason"] for e in result["events"] if e["action"] == "skip"],
            ["game_managed_echo"] * 2,
        )
        r = run(**fixture("wuthering", "material"))
        self.assertEqual(r["stop"], "finish")
        self.assertEqual(sum(e["action"] == "skip" for e in r["events"]), 3)

    def test_artifact(self):
        for fields, result in (
            ({"subs": ["cr", "cd", "em"], "preview": "er"}, "discard"),
            ({"subs": ["cr", "cd", "em"]}, "review"),
            ({"subs": ["cr", "cd", "em", "em"]}, "review"),
            ({"subs": ["cr", "cd", "em", "hp"]}, "review"),
            ({"subs": ["cr", "cd", "em", "def"]}, "discard"),
            ({"slot": "理之冠", "main": "cd", "subs": ["cr", "em", "atk%", "er"]}, "lock"),
            ({"slot": "空之杯", "main": "em", "subs": ["cr", "cd", "atk%", "er"]}, "lock"),
            ({"slot": "死之羽", "main": "em"}, "review"),
        ):
            self.assertEqual(self.grade("genshin", fields), result)


class DailyTests(TestCase):
    def test_exits(self):
        for game in GAMES:
            for scenario, reason in (
                ("complete", "finish"),
                ("bag_full", "bag_full"),
                ("pending", "pending"),
                ("no_progress", "no_progress"),
                ("bad_mark", "unverified_mark")
                if game == "genshin"
                else ("bad_settlement", "unverified_settlement"),
            ):
                self.assertEqual(run(**fixture(game, scenario))["stop"], reason)
            self.assertEqual(run(**fixture(game, "complete"))["events"], [])
            for change, reason in (
                ({"day": "next"}, "context_changed"),
                ({"balance": 0}, "unverified_settlement"),
                ({"ack": None}, "unverified_action"),
                ({"currency": "premium"}, "unverified_settlement"),
                ({"network_error": True}, "network_error"),
                ({"settled": False}, "unverified_settlement"),
            ):
                d = fixture(game)
                d["observations"][1].update(change)
                self.assertEqual(run(**d)["stop"], reason)
            d = fixture(game)
            d["ctx"]["budget"] = 39
            self.assertEqual(run(**d)["stop"], "budget")
            d = fixture(game)
            d["observations"][0]["balance"] = 0
            self.assertEqual(run(**d)["stop"], "inspect_balance")
        d = fixture("genshin")
        d["observations"][1]["drops"][1]["id"] = "a"
        self.assertEqual(run(**d)["stop"], "ambiguous_drops")

    def test_cannot_assume_rewards(self):
        for game in GAMES:
            d = fixture(game)
            d["observations"].pop()
            self.assertEqual(run(**d)["stop"], "await_observation")
        self.assertEqual(run(**fixture("genshin", "no_points"))["stop"], "inspect_points")
        d = fixture("wuthering")
        d["observations"][0]["waveplate_task_remaining"] = 0
        self.assertEqual(run(**d)["stop"], "inspect_other_tasks")
