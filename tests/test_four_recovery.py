"""Synthetic clocks, interfaces and isolated monitor records. No game or account."""

import json
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from apps.genshin.supervision import Entry, claim_scope
from apps.incidents import lines
from apps.recovery import Supervisor
from apps.terra import allowed_review
from apps.terra_context import context
from apps.wuthering.supervision import Entry as Wave
from apps.zzz.supervision import pending as zzz_pending
from tests.test_observation import sample

GAMES = ("genshin", "wuthering", "zzz", "nte")


def frame(game, n):
    return replace(sample(n, game=game), captured_ns=time.perf_counter_ns() + n * 1_000_000_000)


def sequence(game, *, choice="wait", pending=False, startup=False, signal=None):
    advisor = Mock()
    signal = signal or ("RECONNECT" if game == "nte" else "network_notice")
    scene = {
        "RECONNECT": "RECONNECT",
        "network_notice": "NETWORK_ERROR",
        "update_notice": "UPDATE_REQUIRED",
    }[signal]
    advisor.review.return_value = {
        "choice": choice,
        "scene": scene,
        "reason": "synthetic",
    }
    owner = Supervisor(game, advisor, owned=True)
    w = owner.window("login" if startup else "daily")
    first = frame(game, 1)
    steps = [
        w.interruption.observe(f, signal, startup=startup, pending=pending)
        for f in (first, frame(game, 2), frame(game, 3))
    ]
    return owner, w, first, steps


class Recovery(TestCase):
    def test_wait_can_be_superseded_once_by_a_distinct_network_fault(self):
        advisor = Mock()
        advisor.review.return_value = {
            "choice": "wait",
            "scene": "LOADING",
            "reason": "test",
        }
        w = Supervisor("genshin", advisor).window("login")
        self.assertTrue(w.ask(frame("genshin", 1), "timeout", scene="UNKNOWN", startup=True))
        for i in range(2, 10):
            w.interruption.observe(frame("genshin", i), "network_notice", startup=True)
        self.assertEqual([r.args[2] for r in advisor.review.call_args_list], ["timeout", "network"])

    def test_nte_login_grace_and_review_on_fourth_persistent_failure(self):
        from unittest.mock import patch

        from apps.nte.agent import Login
        from apps.nte.live import Live

        for previous in (0, 3):
            with self.subTest(previous=previous), patch("apps.nte.live.time") as clock:
                clock.monotonic.return_value = 0
                s = Mock()
                advisor = Mock()
                advisor.review.return_value = {
                    "choice": "wait",
                    "scene": "RECONNECT",
                    "reason": "test",
                }
                s.supervisor = Supervisor("nte", advisor, owned=True, restarts=previous)

                def read(timeout, s=s, clock=clock):
                    clock.monotonic.return_value += 1
                    i = clock.monotonic.return_value
                    s.observed = frame("nte", i * 2)
                    s.pair = (frame("nte", i * 2 - 1), s.observed)
                    s.review = s.supervisor.window("login")
                    s.entry_streak.seconds = i - 1 if i <= 61 else i - 62
                    return "RECONNECT" if i <= 61 else "WORLD"

                s.observe.side_effect = read
                result = Live(s, Mock()).login(Login(restarts=previous))
                self.assertEqual(result, "restart" if not previous else "ready")
                self.assertEqual(advisor.review.call_count, int(previous == 3))
                self.assertEqual(s.supervisor.incidents[0]["observed_s"], 60)
                if previous:
                    self.assertNotIn(
                        "restart", advisor.review.call_args.kwargs["control"]["allowed"]
                    )
                    self.assertEqual(s.supervisor.incidents[0]["status"], "recovered")
                s.submit.assert_not_called()

    def test_wait_then_new_evidence(self):
        for game in GAMES:
            with self.subTest(game=game):
                owner, w, first, steps = sequence(game)
                self.assertEqual(steps, ["wait", "wait", "extend"])
                self.assertTrue(w.fresh(frame(game, 4)))
                self.assertFalse(w.fresh(replace(first, captured_ns=w.gate.after - 1)))
                owner.confirm(first, "WORLD", "world")
                self.assertEqual(owner.incidents[0]["status"], "open")
                owner.confirm(frame(game, 5), "WORLD", "world")
                log = {}
                owner.archive(log)
                self.assertEqual(log["incidents"][0]["result"]["frame_id"], 5)
                self.assertIn("已恢复", next(lines(log)))
                review = owner.advisor.review
                review.assert_called_once()
                ctrl = review.call_args.kwargs["control"]
                self.assertNotIn("restart", ctrl["allowed"])
                self.assertEqual(ctrl["fault_frame"]["frame_id"], 1)
                info = context(game, "review", {"local": "network", "control": ctrl})
                self.assertEqual(info["game_id"], game)
                self.assertIn("重", info["guidance"])

    def test_never_retry_paid_pending_or_use_starrail_ack(self):
        for game in GAMES:
            owner, _w, _, steps = sequence(game, choice="reconnect", pending=True)
            self.assertEqual(steps[-1], "stop")
            self.assertEqual(owner.disposition, "hold")
            ctrl = owner.advisor.review.call_args.kwargs["control"]
            self.assertEqual(ctrl["allowed"], ["hold", "escalate"])
            owner.confirm(frame(game, 6), "WORLD", "world")
            owner.finish()
            self.assertEqual(owner.incidents[0]["status"], "unresolved")
            self.assertFalse(
                allowed_review(
                    {
                        "game": game,
                        "pending": False,
                        "control": dict(ctrl, allowed=["reconnect"], relogin_verified=True),
                    },
                    "reconnect",
                    "NETWORK_ERROR",
                )
            )

    def test_restart_only_during_owned_admission_and_never_on_update(self):
        for game in GAMES:
            owner, w, _, steps = sequence(game, choice="restart", startup=True)
            self.assertEqual(steps[-1], "stop")
            self.assertEqual(owner.disposition, "restart")
            owner.restarts = 1
            owner.confirm(replace(frame(game, 1), session_id="new"), "ENTRY", "login")
            self.assertEqual(owner.incidents[0]["status"], "open")
            owner.confirm(replace(frame(game, 2), session_id="new"), "WORLD", "world")
            self.assertEqual(owner.incidents[0]["status"], "recovered")
            owner.restarts = 3
            self.assertNotIn(
                "restart",
                w.context(frame(game, 2), "ENTRY", (), {}, False, True, "L3")["allowed"],
            )
            if game != "nte":
                owner, _, _, _ = sequence(
                    game, choice="restart", startup=True, signal="update_notice"
                )
                self.assertEqual(owner.disposition, "hold")

    def test_one_transient_or_gapped_popup_costs_no_external_call(self):
        for game in GAMES:
            owner = Supervisor(game, Mock())
            wait = owner.window("entry").interruption
            for i in (1, 4, 7, 9):
                self.assertEqual(wait.observe(frame(game, i), "network_notice"), "wait")
            self.assertIsNone(wait.observe(frame(game, 10), None))
            owner.advisor.review.assert_not_called()
            owner.confirm(frame(game, 11), "WORLD", "world")
            self.assertEqual(owner.incidents[0]["status"], "recovered")

    def test_zzz_navigation_and_transaction_are_distinct(self):
        self.assertFalse(
            zzz_pending(
                {
                    "pending": {
                        "scene": "DAILY_200",
                        "intent": "go_lottery",
                        "receipt": {"state": "SENT"},
                    }
                }
            )
        )
        for status in (
            {"farm_pending": True},
            {"pending": {"scene": "DISC_RESULT"}},
            {"rewards": {"pending": "claim_signin"}},
        ):
            self.assertTrue(zzz_pending(status))

    def test_admission_is_game_specific(self):
        owner = Supervisor("genshin")
        entry = Entry(owner)
        self.assertEqual(
            [entry.observe(frame("genshin", i), "genshin") for i in (1, 2)],
            ["wait", "send"],
        )
        entry.sent_once("genshin")
        self.assertEqual(
            [entry.observe(frame("genshin", i), "blessing") for i in (3, 4)],
            ["wait", "send"],
        )
        entry.sent_once("blessing")
        self.assertTrue(entry.pending)
        self.assertEqual(
            [entry.observe(frame("genshin", i), "blessing") for i in (5, 6)],
            ["wait", "wait"],
        )
        self.assertEqual(
            [entry.observe(frame("genshin", i), "WORLD") for i in (7, 8, 9)],
            ["wait", "wait", "finish"],
        )
        wave = Wave(Supervisor("wuthering"))
        wave.sent_once("monthly_card")
        self.assertEqual(wave.expected, {"MONTHLY_RECEIVED"})
        self.assertEqual(claim_scope("CLAIM", 2), ("pay", {"LOOT"}, True))


class Monitor(TestCase):
    def test_all_four_detail_views_escape_and_show_incidents(self):
        from apps.growth import DEFAULTS
        from apps.launcher.monitor import profile_html, summary
        from scripts.field_daily import Journal

        with TemporaryDirectory() as d:
            root = Path(d)
            for game in GAMES:
                owner, _, _, _ = sequence(game)
                owner.confirm(frame(game, 5), "WORLD", "world")
                owner.incidents[0]["reason"] = "<text>"
                row = {"game": game, "day": "2026-12-20", "mode": "production"}
                owner.archive(row)
                if game in ("wuthering", "zzz"):
                    html = profile_html(game, {"current": row, "days": [row]})
                else:
                    path = (
                        root / "nte/latest.json"
                        if game == "nte"
                        else Journal(root / "field", game, DEFAULTS[game]).file
                    )
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(
                        json.dumps(row if game == "nte" else {"x": row}),
                        encoding="utf8",
                    )
                    html = summary(root, game, "default")
                    if game == "genshin":
                        self.assertNotIn("run/1", summary(root, game, "other"))
                self.assertIn("已恢复", html)
                self.assertIn("run/1", html)
                self.assertIn("run/5", html)
                self.assertNotIn("<text>", html)
