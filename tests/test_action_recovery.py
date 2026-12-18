"""Historical/synthetic observation tests. No capture, launch or control backend."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.recovery import Supervisor
from apps.terra import allowed_review
from apps.terra_context import context
from apps.wuthering.supervision import Entry, claim_scope
from apps.zzz import vision_policy
from apps.zzz.submachines import LocalAgent
from apps.zzz.supervision import RouteWatch, destinations, pending
from tests.test_observation import sample
from tests.test_zzz_live_v2 import live


def frame(i):
    return replace(sample(i, game="wuthering"), captured_ns=i * 250_000_000)


class WaveTests(TestCase):
    def setUp(self):
        self.supervisor = Supervisor("wuthering", Mock(), owned=True)
        self.entry = Entry(self.supervisor)

    def test_world_no_prompt_requires_three_seconds(self):
        for i in [1, 2, *range(4, 16)]:
            self.assertEqual(self.entry.observe(frame(i), "WORLD"), "wait")
        self.assertEqual(self.entry.observe(frame(16), "WORLD"), "finish")

    def test_cross_session_never_confirms(self):
        self.entry.observe(frame(1), "monthly_card")
        self.assertEqual(
            self.entry.observe(replace(frame(2), session_id="other"), "monthly_card"),
            "wait",
        )

    def test_prompt_after_transient_world_does_not_need_entry_click(self):
        a = self.entry
        for i in range(1, 6):
            self.assertEqual(a.observe(frame(i), "WORLD"), "wait")
        self.assertEqual(a.observe(frame(6), "monthly_card"), "wait")
        self.assertEqual(a.observe(frame(7), "monthly_card"), "send")
        a.sent_once("monthly_card")
        self.assertTrue(a.pending)
        for i in range(8, 12):
            self.assertEqual(a.observe(frame(i), "monthly_card"), "wait")
        self.assertEqual(a.observe(frame(12), "monthly_received"), "wait")
        self.assertEqual(a.observe(frame(13), "monthly_received"), "send")
        a.sent_once("monthly_received")
        self.assertFalse(a.pending)
        self.assertEqual(a.observe(frame(14), "WORLD"), "wait")
        self.assertEqual(a.observe(frame(15), "WORLD"), "finish")

    def test_lost_claim_receipt_cannot_reenter_or_restart(self):
        a = self.entry
        a.sent_once("wuthering")
        a.sent_once("monthly_card")
        self.assertEqual(
            [a.observe(frame(i), "WORLD") for i in range(3)],
            ["wait", "wait", "conflict"],
        )
        self.supervisor.advisor.review.return_value = {
            "choice": "restart",
            "scene": "ENTRY",
        }
        self.assertFalse(a.recover(frame(3), "WORLD", "conflict"))
        self.assertTrue(self.supervisor.preserve)
        self.assertEqual(
            self.supervisor.advisor.review.call_args.kwargs["control"]["allowed"],
            ["hold", "escalate"],
        )
        self.assertFalse(a.recover(frame(4), "WORLD", "timeout"))
        self.supervisor.advisor.review.assert_called_once()

    def test_loading_uses_deadline_and_restart_budget(self):
        for i in range(60):
            self.assertEqual(self.entry.observe(frame(i), None), "wait")
        self.supervisor.advisor.review.assert_not_called()
        for count, owned, ok in [(0, True, True), (3, True, False), (0, False, False)]:
            s = Supervisor("wuthering", Mock(), owned=owned, restarts=count)
            s.advisor.review.return_value = {"choice": "restart", "scene": "UNKNOWN"}
            self.assertFalse(Entry(s).recover(frame(60), None, "timeout"))
            self.assertEqual(s.disposition, "restart" if ok else "hold")

    def test_chest_payment_and_receipt_have_different_powers(self):
        self.assertEqual(claim_scope("CHEST", 7, 1), ("C4.seek", {"IN_RANGE", "CHEST"}, False))
        self.assertEqual(claim_scope("CLAIM", 1, 2), ("C4.cost", {"DOUBLE"}, False))
        self.assertEqual(claim_scope("CLAIM", 2, 1), ("C5.result", {"SETTLED"}, True))

    def test_replay_and_bad_focus_never_contact_a_live_advisor(self):
        for f in (
            replace(frame(1), origin="REPLAY"),
            sample(1, game="wuthering", is_foreground=False),
        ):
            self.assertFalse(self.entry.recover(f, None, "timeout"))
        self.supervisor.advisor.review.assert_not_called()


class ZenTests(TestCase):
    def setUp(self):
        self.supervisor = Supervisor("zzz", Mock(), owned=True)
        with patch(
            "apps.zzz.submachines.policy",
            return_value={
                "rules": {
                    "WORLD": {
                        "intent": "open_daily",
                        "operation": "f2",
                        "point": None,
                        "next": ["DAILY_FULL"],
                    }
                }
            },
        ):
            self.agent = LocalAgent(Path("."))
        self.watch = RouteWatch(self.supervisor, self.agent)
        self.loc = self.agent.workflow.locator

    def test_f2_needs_world_receipt_and_four_claims_are_separate(self):
        self.assertNotIn("F2_COMBAT", destinations(self.agent))
        self.agent.controller.sent(live("WORLD", 1), None, 0)
        self.assertIn("F2_COMBAT", destinations(self.agent))
        self.assertIsNone(self.agent.controller.propose(live("DONE", 2, engagement=400)))
        self.assertEqual(
            self.agent.controller.propose(live("F2_COMBAT", 3)).intent,
            "select_daily_tab",
        )

    def test_three_conflicts_and_progress_not_fps(self):
        self.watch.sent("WORLD", "open_daily")
        outputs = []
        for i in range(1, 4):
            o = live("ENTRY", i)
            point = self.loc.observe(o, vision_policy.decide(o))
            outputs.append(self.watch.inspect(o, point, i))
        self.assertEqual(outputs, [None, None, "conflict"])
        self.assertEqual(self.watch.inspect(o, point, 62), "timeout")

    def test_recovery_discards_old_pair_not_receipt_or_ledger(self):
        o = live("WORLD", 1)
        point = self.loc.observe(o, vision_policy.decide(o))
        self.agent.previous = o
        self.loc.blocked = True
        self.loc.after = 1
        self.supervisor.advisor.review.return_value = {
            "choice": "recover",
            "scene": "WORLD",
        }
        with patch("apps.terra.time.perf_counter_ns", return_value=70_000_000):
            self.assertTrue(self.watch.recover(o, point, "timeout", {}))
        self.assertIsNone(self.agent.previous)
        self.assertFalse(self.watch.window.fresh(o.frame))
        self.assertFalse(self.watch.window.agrees("F2_COMBAT"))
        self.assertEqual(self.loc.after, 1)
        self.assertFalse(self.loc.blocked)
        for i in (2, 3):
            fresh = live("WORLD", i)
            self.assertTrue(self.watch.window.fresh(fresh.frame))
            point = self.loc.observe(fresh, vision_policy.decide(fresh))
            action = self.agent.observe(fresh, point)
            self.assertEqual(action is not None, i == 3)
        self.assertFalse(self.watch.recover(o, point, "timeout", {}))
        self.supervisor.advisor.review.assert_called_once()
        self.assertTrue(self.supervisor.preserve)

    def test_actual_driver_three_pre_emit_expiries_one_review_never_uses_the_old_pair(
        self,
    ):
        from apps.zzz.live_v2 import Live
        from ext_intf import LaunchError

        with (
            TemporaryDirectory() as folder,
            patch("apps.zzz.live_v2.MenuRewards") as menus,
            patch("apps.zzz.live_v2.LEDGER", Path(folder) / "ledger.json"),
        ):
            menus.return_value.signin.return_value = False
            stream, ctrl, advisor = Mock(), Mock(), Mock()
            inputs = [live("WORLD", i) for i in range(1, 10)]
            stream.take.side_effect = [
                SimpleNamespace(
                    observation=o,
                    decision=vision_policy.decide(o),
                    request=vision_policy.STANDARD,
                )
                for o in inputs
            ]
            ctrl.perform.side_effect = [
                *(LaunchError("STALE_FRAME", "expired") for _ in range(3)),
                LaunchError("INPUT_UNCERTAIN", "ambiguous"),
            ]
            advisor.review.return_value = {"choice": "recover", "scene": "WORLD"}
            session = Live(None, inputs[0].frame.window, Path(folder), {})
            session.supervisor.advisor = advisor
            with (
                patch("apps.terra.time.perf_counter_ns", return_value=360_000_000),
                self.assertRaises(LaunchError) as error,
            ):
                session.drive(self.agent, {"actions": []}, stream, ctrl, Mock())
            self.assertEqual(error.exception.code, "INPUT_UNCERTAIN")
            self.assertEqual(
                [c.args[0].frame_id for c in ctrl.perform.call_args_list], [2, 4, 6, 9]
            )
            self.assertEqual(advisor.review.call_args.args[2:5], ("exhausted", 3, 3))
            advisor.review.assert_called_once()
            self.assertEqual(session.status["pending"]["pair"], 8)

    def test_monitor_does_not_label_recovery_as_pause(self):
        from apps.launcher.monitor import profile_html

        report = {
            "activity": 400,
            "external_reviews": [
                {
                    "choice": "recover",
                    "scene": "F2_COMBAT",
                    "phase": "daily.WORLD",
                    "reason": "verified",
                }
            ],
        }
        html = profile_html("zzz", {"current": report})
        self.assertIn("400 / 400", html)
        self.assertIn("daily.WORLD · 恢复核验", html)

    def test_transaction_interlocks_are_stricter_than_navigation(self):
        self.assertFalse(pending({"pending": {"scene": "WORLD"}}))
        for status in [
            {"farm_pending": True},
            {"pending": {"scene": "MONTHLY"}},
            {"pending": {"scene": "DISC_DETAIL"}},
            {"rewards": {"pending": "claim"}},
        ]:
            self.assertTrue(pending(status))
            o = live("DISC_DETAIL", 1)
            owner = Supervisor("zzz", Mock(), owned=True)
            watch = RouteWatch(owner, self.agent)
            owner.advisor.review.return_value = {"choice": "recover", "scene": "WORLD"}
            self.assertFalse(
                watch.recover(o, SimpleNamespace(attempts=3, reason="test"), "exhausted", status)
            )
            self.assertTrue(owner.preserve)
            self.assertEqual(owner.advisor.review.call_args.kwargs["control"]["targets"], {})

    def test_game_scoped_context_and_destinations(self):
        for game, phase in [("wuthering", "C4.seek"), ("zzz", "disc.detail")]:
            ctx = context(game, "review", {"phase": phase})
            self.assertIn(phase, ctx["nodes"])
            self.assertIn("levels", ctx)
            self.assertIn("web", ctx["tools"])
            req = {
                "game": game,
                "pending": False,
                "control": {"targets": {"recover": ["WORLD"]}, "allowed": ["recover"]},
            }
            self.assertFalse(allowed_review(req, "recover", "PHONE"))
            self.assertTrue(allowed_review(req, "recover", "WORLD"))

    def test_startup_disc_and_material_cannot_switch_after_freeze(self):
        from uuid import uuid4

        from apps.terra import Terra
        from apps.zzz.build import SUNBRINGER
        from apps.zzz.campaign import Campaign
        from apps.zzz.monitor import Monitor
        from visual_processing.levels.zzz import VERSION

        for kind in ("material", "disc"):
            with TemporaryDirectory() as tmp:
                monitor = Monitor(Path(tmp), "offline", VERSION)
                monitor.refresh_snapshot({"target": SUNBRINGER.target})
                c = Campaign(monitor)
                port = Terra(str(uuid4()), "replay", root=Path(tmp))
                with patch.object(port, "_ask", return_value={"choice": kind, "reason": "test"}):
                    c.start(port)
                    c.future.result(timeout=3)
                    c.authorize(daily=True, pending=False, power=180)
                self.assertEqual(c.selection.source, "external")
                self.assertEqual(c.selection.plan.kind, kind)
                self.assertIs(c.advisor, port)
