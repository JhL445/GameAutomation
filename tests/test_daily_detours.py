"""Post-run boundary tests. No client, OS input, network, or model provider."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.field_routine import Routine
from apps.nte.agent import Login
from apps.nte.live import Live
from apps.recovery import Supervisor
from apps.wuthering import menus, reflex, revive
from apps.zzz import fund
from apps.zzz.supervision import RouteWatch
from ext_intf import LaunchError
from scripts.field_daily import scenario
from tests.test_observation import sample
from tests.test_wuthering_repeat import RepeatPort
from tests.test_zzz_recovery import daily


class FundAndEvents(TestCase):
    def test_claim_receipt_is_not_an_ack_or_a_second_claim(self):
        row = dict(
            intent="claim_levels",
            meter=[32, 300, 6400],
            receipt=dict(state="SENT", completed_ns=3, session_id="run", action="reviewed_click"),
        )
        report = dict(pending=row, pass_rewards="unchecked")
        first, last = [NS(frame=sample(i, game="zzz"), scene="UNKNOWN", facts={}) for i in (4, 5)]
        gate = NS(reading_receipt=True, result={"choice": "hold", "scene": "FUND_PRIZE"})
        review = NS(gate=gate, fresh=lambda f: True)
        region = (950, 720, 1000, 746)
        with patch(
            "visual_processing.games.zzz_menu.free_receipt", return_value=("确认", region)
        ) as check:
            self.assertEqual(fund.reviewed_prize(first, last, [row], report, review), region)
            check.side_effect = [("确认", region), None]
            self.assertIsNone(fund.reviewed_prize(first, last, [row], report, review))
            gate.result["scene"] = "SETTLING"
            self.assertIsNone(fund.reviewed_prize(first, last, [row], report, review))
        last.scene = "FUND_PRIZE"
        self.assertTrue(fund.reconcile(last, [row], report, None, "fund"))
        self.assertEqual(report["pass_rewards"], "unchecked")
        self.assertEqual(fund.action(last, [row])[0], "ack_levels")
        ack = dict(intent="ack_levels", receipt=dict(state="SENT", completed_ns=4))
        report["pending"] = ack
        last.scene = "CITY_FUND_LEVELS"
        self.assertFalse(fund.reconcile(last, [row, ack], report, None, "fund"))
        self.assertTrue(fund.reconcile(last, [row, ack], report, row["meter"], "fund"))
        self.assertEqual(report["pass_rewards"], "claimed")

    def test_optional_overlay_preserves_daily_state(self):
        watch = RouteWatch(Supervisor("zzz", Mock()), daily())
        before = watch.expected

        def feed(n, status=None):
            o = NS(
                frame=sample(n, game="zzz"),
                scene="DAILY_REWARD",
                facts={"reward_prompt": "确认"},
                detail="L3",
            )
            return watch.overlay(o, status or {})

        self.assertIsNone(feed(1, {"rewards": {"pending": {"intent": "claim"}}}))
        self.assertEqual([feed(n) for n in range(2, 5)], ["observe", "observe", "conflict"])
        w = watch.window
        w.attempted = True
        w.gate.result = {"choice": "control"}
        w.gate.delegation = NS(used=True, audit={})
        w.gate.session, w.gate.after = "run", 0
        self.assertEqual(feed(5), "observe")
        self.assertEqual(watch.expected, before)
        self.assertFalse(watch.window.attempted)
        self.assertEqual(watch.confirmed, 0)

    def test_wuwa_reviewer_must_see_a_stable_event_page(self):
        view = {"label": "wu_events", "scene": "menu", "game": "wuthering"}
        for status, changed, expected in [
            ("SIGNIN_CLAIMED", False, "claimed"),
            ("SIGNIN_ABSENT", False, "absent"),
            ("SIGNIN_CLAIMED", True, "unverified"),
            ("SIGNIN_UNVERIFIED", False, "unverified"),
        ]:
            advisor = Mock(mode="live")
            advisor.cfg.tool_access = "full"
            advisor.review.return_value = dict(choice="rejoin", scene=status, reason="模拟证据")
            owner = Supervisor("wuthering", advisor)
            trace = Mock(previous=None)
            cam, port, ctrl = Mock(), Mock(supervisor=owner), Mock()

            def frame(n, light=0):
                return sample(n, game="wuthering", pixels=np.full((1080, 1920, 3), light, np.uint8))

            cam.read.side_effect = lambda: frame(2)
            port._observe.side_effect = lambda *a, **k: (
                view,
                frame(4, 255 if changed else 0),
                trace,
            )
            with patch("apps.agent_recovery.blank_prompt", return_value=None):
                result = menus.inspect_rotation(
                    port, cam, ctrl, view, frame(1), trace, ["示例赠礼"]
                )[3]
            self.assertEqual(result["status"], expected)
            ctx = advisor.review.call_args.kwargs["control"]
            self.assertIn("示例赠礼", ctx["detail"])
            self.assertEqual(ctx["control_intf"], ["click_element", "wu_events_down"])
            ctrl.perform.assert_not_called()

    def test_wuwa_one_event_action_then_readback(self):
        from ext_intf.control import Receipt

        view = {"label": "wu_events", "scene": "menu", "game": "wuthering"}
        advisor = Mock(mode="live")
        advisor.cfg.tool_access = "full"
        advisor.review.side_effect = [
            dict(
                choice="control",
                scene="EVENTS",
                command={"op": "click_element", "x": 115, "y": 700},
            ),
            dict(choice="rejoin", scene="SIGNIN_CLAIMED", reason="模拟当日勾选"),
        ]
        port = Mock(supervisor=Supervisor("wuthering", advisor))
        trace = Mock(previous=None)
        cam, ctrl = Mock(), Mock()
        calls = iter(range(1, 20))

        def frame():
            return sample(next(calls), game="wuthering", pixels=np.zeros((1080, 1920, 3), np.uint8))

        cam.read.side_effect = frame
        port._observe.side_effect = lambda *a, **k: (view, frame(), trace)
        ctrl.perform.side_effect = lambda f, cmd: Receipt(
            f.session_id, f.frame_id, cmd.operation, f.captured_ns + 1, False
        )
        with patch("apps.agent_recovery.blank_prompt", return_value=None), patch("time.sleep"):
            summary = menus.inspect_rotation(port, cam, ctrl, view, frame(), trace, ["示例赠礼"])[3]
        self.assertEqual(summary["status"], "claimed")
        self.assertEqual([s["choice"] for s in summary["steps"]], ["control", "rejoin"])
        ctrl.perform.assert_called_once()
        self.assertEqual(port._observe.call_count, 2)

    def test_daily_fallback_keeps_echo_preference_and_chains(self):
        from apps.wuthering import strategy

        ctx, rows = scenario("wuthering", "waveplate_180")
        ctx.update(prefer_echo=True)
        port = RepeatPort(rows)
        report = Routine(ctx, "production").run(port)
        self.assertEqual(report["selection"]["preferred_stage"], strategy.FARM)
        self.assertEqual(report["selection"]["stage"], strategy.DEFAULT)
        self.assertEqual(report["selection"]["fallback"], "needs_calibration")
        self.assertEqual(port.reentries, [(None, 2), (2, 2), (2, 1)])


class RecoveryEdges(TestCase):
    def test_health_guards_only_verified_opener_and_restored_slots(self):
        for hp, op in [
            ((4333, 17256), None),
            ((0, 17256), None),
            ((3000, 10000), "field_interact"),
            (None, "field_interact"),
        ]:
            with patch.object(reflex, "active_health", return_value=hp):
                self.assertEqual(reflex.opener_action(("START", "field_interact"), None)[1], op)
                self.assertEqual(
                    reflex.opener_action(("START", "field_2"), None), ("START", "field_2")
                )
        m = Mock()
        m.slot.return_value = 2
        with patch.object(
            revive, "active_health", side_effect=[None, (14300, 16000), (16000, 16000)]
        ):
            self.assertIsNone(revive.verify_slots(m, None, 1, require_full=True))
            self.assertIsNone(revive.verify_slots(m, None, 1, require_full=True))
            self.assertEqual(revive.verify_slots(m, None, 1, require_full=True)[1], "field_3")

    def test_nte_login_delivers_bound_control_then_world_verdict(self):
        session = Mock()
        session.trace = None
        agent = Mock(mode="live")
        agent.cfg.tool_access = "full"
        agent.review.side_effect = [
            dict(choice="control", scene="NOTICE", command={"op": "escape"}),
            dict(choice="rejoin", scene="WORLD"),
        ]
        session.supervisor = Supervisor("nte", agent, owned=True)
        session.entry_streak.seconds = 0
        session.review = session.supervisor.window("login")

        def observe(timeout, recovery=None):
            frame = sample(3, game="nte", pixels=np.zeros((1080, 1920, 3), np.uint8))
            session.observed = frame
            if recovery and recovery.gate.result["choice"] == "rejoin":
                session.pair = (frame, sample(4, game="nte"))
                return "WORLD"
            if recovery:
                self.assertIs(recovery.gate.delegation.controller, session.controller)
                recovery.gate.delegation.used = True
                recovery.gate.delegation.completed = frame.captured_ns - 1
            raise LaunchError("UNVERIFIED", "popup")

        session.observe.side_effect = observe
        with patch("apps.agent_recovery.blank_prompt", return_value=None):
            self.assertEqual(Live(session, Mock()).login(Login()), "ready")
        self.assertEqual(agent.review.call_count, 2)
        session.submit.assert_not_called()
