"""Exercise production decisions through inert feedback providers only."""

import json
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from apps.field_routine import Review, Routine, intent
from scripts.field_daily import (
    GAMES,
    Journal,
    Offline,
    game_day,
    main,
    scenario,
    simulate,
)


class LocalDailyTests(TestCase):
    def test_normal(self):
        for game in GAMES:
            r = simulate(game)
            self.assertEqual(r["stop"], "finish")
            self.assertEqual(r["spent"], 120)
            self.assertEqual(r["selection"]["source"], "daily_only")
            self.assertTrue(r["daily"])
            self.assertEqual(
                [r[k] for k in ("signin", "battle_pass", "pass_rewards")],
                ["claimed"] * 3,
            )
            actions = [e["action"] for e in r["events"]]
            self.assertEqual(actions[:3], ["open_signin", "claim_signin", "return_world"])
            self.assertEqual(actions[-3:], ["open_pass", "claim_battle_pass", "claim_pass_rewards"])
            self.assertEqual(actions.count("challenge"), 3)
            self.assertNotIn("obtain_echo", actions)
            self.assertIsNone(r["handoff"])

    def test_points_fallback_only_for_unknown(self):
        r = simulate("genshin")
        self.assertTrue(r["points_assumed"])
        ctx, rows = scenario("genshin", "normal")
        r = Routine(ctx, "simulation", assume_points=False).run(Offline("genshin", rows))
        self.assertEqual((r["stop"], r["spent"]), ("inspect_points", 0))
        r = simulate("genshin", "no_points")
        self.assertEqual((r["stop"], r["spent"]), ("inspect_points", 0))

    def test_echo_only_if_still_short(self):
        r = simulate("wuthering", "no_echo")
        self.assertEqual(r["stop"], "finish")
        a = [e["action"] for e in r["events"]]
        self.assertEqual(a.count("obtain_echo"), 1)
        self.assertLess(a.index("obtain_echo"), a.index("claim_tiers"))
        s = {
            "scene": "daily",
            "game": "wuthering",
            "claimed_tiers": 2,
            "activity": 80,
            "claimable": False,
            "waveplate_task_remaining": 0,
            "task_ready": False,
        }
        self.assertEqual(intent("wuthering", s), "inspect_other_tasks")
        self.assertEqual(intent("wuthering", dict(s, echo_obtained=True)), "inspect_other_tasks")

    def test_variable_waveplate_cost_and_missing_task_row(self):
        r = simulate("wuthering", "waveplate_180")
        self.assertEqual((r["stop"], r["spent"]), ("finish", 200))
        ctx, rows = scenario("wuthering", "normal")
        s = next(row["view"] for row in rows if row["ack"] == "open_daily")
        del s["task_ready"]
        r = Routine(ctx, "simulation").run(Offline("wuthering", rows))
        self.assertEqual((r["stop"], r["spent"]), ("inspect_activity", 0))

    def test_incomplete_side_quests(self):
        for game in GAMES:
            r = simulate(game, "missing_event")
            self.assertTrue(r["daily"])
            self.assertEqual(r["stop"], "needs_review")
            self.assertEqual(r["signin"], "unverified")
            r = simulate(game, "missing_pass")
            self.assertEqual(r["handoff"], "codex")
            self.assertIsNone(r["pending"])
            self.assertTrue(r["daily"])
            self.assertEqual(simulate(game, "pass_task")["stop"], "finish")
            r = simulate(game, "already_done")
            self.assertEqual((r["stop"], r["spent"], r["battle_pass"]), ("finish", 0, "claimed"))

    def test_daily_unchanged_not_a_claim(self):
        ctx, rows = scenario("genshin", "normal")
        next(row for row in rows if row["ack"] == "claim_bonus")["view"]["bonus_claimed"] = False
        r = Routine(ctx, "simulation").run(Offline("genshin", rows))
        self.assertEqual(r["pending"], "claim_bonus")
        self.assertFalse(r["daily"])
        self.assertEqual(r["stop"], "unverified_claim_bonus")

    def test_settlement_identity_and_budget(self):
        for game in GAMES:
            ctx, rows = scenario(game, "normal")
            result = Routine(dict(ctx, budget=40), "simulation").run(Offline(game, rows))
            self.assertEqual((result["spent"], result["stop"]), (40, "budget"))
            for update in (
                {"stage": "other"},
                {"currency": "wrong"},
                {"balance_after": 0},
                {"clear": False},
                {"rewards": False},
                {"balance_before": 1},
                {"batch": ""},
            ):
                ctx, rows = scenario(game, "normal")
                next(row for row in rows if row["ack"] == "challenge").update(update)
                r = Routine(ctx, "simulation").run(Offline(game, rows))
                self.assertEqual(
                    (r["spent"], r["pending"], r["stop"]),
                    (0, "challenge", "unverified_settlement"),
                )
            ctx, rows = scenario(game, "normal")
            for row in rows:
                if row["ack"] == "challenge":
                    row["batch"] = "repeated"
            r = Routine(ctx, "simulation").run(Offline(game, rows))
            self.assertEqual((r["spent"], r["pending"]), (40, "challenge"))

    def test_account_change_after_payment(self):
        ctx, rows = scenario("genshin", "normal")
        next(row for row in rows if row["ack"] == "challenge")["view"]["account"] = "other"
        r = Routine(ctx, "simulation").run(Offline("genshin", rows))
        self.assertEqual((r["stop"], r["pending"]), ("unverified_context", "challenge"))

    def test_no_execute_contact_on_default_and_replay(self):
        with (
            patch("scripts.field_daily.live", side_effect=AssertionError),
            redirect_stdout(StringIO()) as out,
        ):
            self.assertEqual(main(["genshin"]), 0)
            self.assertEqual(json.loads(out.getvalue())["mode"], "simulation")
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(["wuthering", "--replay"])
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(["genshin", "--execute"])
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(["genshin", "--execute", "--replay"])

    def test_day_and_pending_persist(self):
        self.assertEqual(
            game_day(8, datetime(2026, 12, 15, 19, 59, tzinfo=timezone.utc)),
            "2026-12-15",
        )
        self.assertEqual(
            game_day(8, datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc)),
            "2026-12-16",
        )
        with tempfile.TemporaryDirectory() as d:

            def load():
                return Journal(Path(d), "genshin", "local")

            store = load()
            store.save({"day": "2026-12-15", "spent": 40, "stop": "budget", "pending": None})
            self.assertEqual(load().prepare("2026-12-15", 120)[0], 80)
            other = load()
            other.save(
                {
                    "day": "2026-12-15",
                    "spent": 0,
                    "stop": "unknown",
                    "pending": "challenge",
                }
            )
            with self.assertRaises(Review):
                load().prepare("2026-12-16", 120)

    def test_interrupt_leaves_action_pending(self):
        with tempfile.TemporaryDirectory() as d:
            store = Journal(Path(d), "genshin", "local")
            ctx, rows = scenario("genshin", "normal")
            port = Offline("genshin", rows)
            with (
                patch.object(port, "perform", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                Routine(ctx, "production", save=store.save).run(port)
            self.assertEqual(
                json.loads(store.file.read_text(encoding="utf8"))[store.run_id]["pending"],
                "open_signin",
            )
