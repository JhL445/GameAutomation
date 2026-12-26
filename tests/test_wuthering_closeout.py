"""Regression checks for the two independent reward ledgers and post-battle UI."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apps.wuthering.growth import day_totals
from apps.wuthering.menus import bundled_score, calendar_changed, calendar_index
from apps.wuthering.radio import local_step, next_step
from apps.wuthering.tacet_daily import Claim
from apps.wuthering.update import patch_receipt


class Closeout(unittest.TestCase):
    def test_calendar_only_accepts_one_current_day_and_same_event(self):
        cards = ["已领取"] * 2 + ["可领取"] + ["待签到"] * 4
        old = dict(label="events_unknown", event_name="七日签到", calendar=cards)
        new = dict(old, calendar=["已领取"] * 3 + ["待签到"] * 4)
        self.assertEqual(calendar_index(old), 2)
        self.assertTrue(calendar_changed(old, new))
        self.assertFalse(calendar_changed(old, dict(new, event_name="其他活动")))
        self.assertFalse(calendar_changed(old, old))
        self.assertIsNone(calendar_index(new))
        self.assertIsNone(calendar_index(dict(old, calendar=cards[:3] + ["可领取"] + cards[4:])))

    @patch("apps.wuthering.radio.radio_result", side_effect=lambda pixels: pixels)
    def test_radio_reobserves_unstable_pairs_without_reissuing_input(self, _):
        before = dict(pass_level=8, pass_xp="850/1000")
        page = dict(
            pass_level=10, pass_xp="200/1000", label="radio_tasks", ticks=True, collect_all=False
        )
        frames = iter(
            SimpleNamespace(session_id=s, frame_id=i, pixels=p, captured_ns=i * 250_000_000)
            for i, (s, p) in enumerate(
                [("a", None), ("a", page), ("a", page), ("b", page), ("b", page), ("b", page)]
            )
        )
        trace = Mock()
        _, _, action = local_step(frames.__next__, before, [], trace)
        self.assertEqual(action, "open_track")
        self.assertEqual(trace.append.call_count, 3)
        trace.send.assert_not_called()

    def test_checked_task_reentry_does_not_require_new_xp_or_repeat_task(self):
        before = dict(
            pass_level=10, pass_xp="200/1000", battle_pass="claimed", pass_rewards="check_track"
        )
        page = dict(before, label="radio_track", collect_all=True)
        self.assertEqual(next_step(before, page, ["open_track"]), "free_levels")
        self.assertIsNone(next_step(before, dict(page, pass_level=9), ["open_track"]))
        self.assertIsNone(next_step(before, page, ["open_track", "free_levels"]))
        from apps.field_routine import Routine
        from scripts.field_daily import Offline, scenario

        ctx, rows = scenario("wuthering", "already_done")
        del rows[-2]
        rows[-2]["view"].update(before, label="radio_tasks", collect_all=False)
        result = Routine(ctx, "simulation").run(Offline("wuthering", rows))
        self.assertEqual(result["stop"], "finish")
        self.assertEqual(result["events"][-1]["action"], "claim_pass_rewards")
        self.assertNotIn("claim_battle_pass", [row["action"] for row in result["events"]])

    def test_radio_returns_to_local_after_one_assisted_popup(self):
        from contextlib import ExitStack
        from apps.wuthering.radio import collect

        port = Mock(game="wuthering")
        view = dict(pass_level=8, pass_xp="850/1000", label="radio_tasks", collect_all=True)
        done = dict(
            pass_level=10,
            pass_xp="200/1000",
            label="radio_track",
            collect_all=False,
            current_checked=True,
        )
        review = port.supervisor.window.return_value
        review.gate.result = {"choice": "control"}
        review.gate.delegation.completed = 2
        review.admit.return_value = True
        with ExitStack() as stack:
            for name in (
                "apps.wuthering.radio.sleep",
                "ext_intf.control.InputController",
                "ext_intf.control.Command.for_frame",
            ):
                stack.enter_context(patch(name))
            cam = stack.enter_context(
                patch("ext_intf.FrameCapture")
            ).return_value.__enter__.return_value
            trace = stack.enter_context(patch("visual_processing.demonstration.Trace")).return_value
            trace.send.return_value = SimpleNamespace(completed_ns=1)
            frame = SimpleNamespace(session_id="offline", captured_ns=3)
            cam.read.return_value = frame
            port._observe.return_value = view, frame, trace
            steps = [
                (frame, None, None),
                (frame, None, "open_track"),
                (frame, None, "free_levels"),
                (frame, None, "confirm_free"),
                (frame, done, "finish"),
            ]
            stack.enter_context(patch("apps.wuthering.radio.local_step", side_effect=steps))
            self.assertEqual(collect(port, view)["view"]["pass_rewards"], "claimed")
            review.ask.assert_called_once()
            self.assertEqual(
                [call.args[-1] for call in trace.send.call_args_list],
                ["claim_battle_pass", "open_track", "free_levels", "confirm_free"],
            )

    def test_score_requires_new_tiers_and_stable_cost(self):
        old = dict(
            label="wu_tasks",
            activity=40,
            claimed_tiers=2,
            task_ready=True,
            ready_task="calamity",
            waveplate_task_remaining=180,
        )
        new = dict(old, activity=80, claimable=True, task_ready=False, due=[3, 4])
        self.assertTrue(bundled_score(old, new))
        for override in [
            dict(due=[3]),
            dict(waveplate_task_remaining=120),
            dict(activity=40),
            dict(task_ready=True),
        ]:
            self.assertFalse(bundled_score(old, {**new, **override}))

    def test_track_is_separate_from_xp(self):
        before = dict(pass_level=8, pass_xp="850/1000")
        page = dict(
            pass_level=10, pass_xp="200/1000", label="radio_tasks", ticks=True, collect_all=False
        )
        self.assertIsNone(next_step(before, dict(page, **before), []))
        self.assertEqual(next_step(before, dict(page, label="radio_level_up"), []), "close_level")
        self.assertEqual(next_step(before, page, ["close_level"]), "open_track")
        track = dict(page, label="radio_track", collect_all=True)
        self.assertIsNone(next_step(before, track, []))
        self.assertEqual(next_step(before, track, ["open_track"]), "free_levels")
        sent = ["open_track", "free_levels"]
        self.assertIsNone(next_step(before, track, sent))
        confirm = dict(label="free_receipt")
        self.assertIsNone(next_step(before, confirm, []))
        self.assertEqual(next_step(before, confirm, sent), "confirm_free")
        self.assertIsNone(next_step(before, confirm, sent + ["confirm_free"]))
        track.update(collect_all=False)
        self.assertIsNone(next_step(before, track, sent))
        self.assertEqual(next_step(before, dict(track, current_checked=True), sent), "finish")

    @patch("apps.wuthering.tacet_daily.vp.reward", return_value=False)
    @patch("apps.wuthering.tacet_daily.vp.obstructed_marker", return_value=(763, 287))
    def test_no_interaction_on_competing_f_prompt(self, weak, reward):
        model = SimpleNamespace(match=lambda *a: False, _chest_marker=lambda *a: None)
        run = Claim(model, 120, 1)
        self.assertIsNone(run.seek(None, 0))
        run.tracker.action = "field_right"
        for _ in range(2):
            self.assertEqual(run.seek(None, 2), ("CHEST", "field_right"))
        self.assertIsNone(run.seek(None, 3))
        reward.return_value = True
        self.assertEqual(run.seek(None, 3), ("IN_RANGE", None))

    def test_day_total_does_not_mutate_or_double_count_the_journal(self):
        now = dict(day="2026-12-24", run_id="now", spent=0, rounds=0, budget=60)
        previous = dict(
            now,
            game="wuthering",
            mode="production",
            run_id="paid",
            daily=False,
            selection=dict(stage="沉心域无音区"),
            pending=None,
            stop="settlement_verified",
            spent=180,
            budget=240,
            events=[
                dict(action="challenge", verified=True, balance=240, balance_after=120),
                dict(action="challenge", verified=True, balance=120, balance_after=60),
            ],
        )
        out = day_totals(
            now,
            [
                previous,
                dict(previous, run_id="now"),
                dict(previous, day="2026-12-23"),
                dict(previous, pending="challenge"),
            ],
        )
        self.assertEqual(
            (out["spent"], out["power"], out["rounds"], out["before"]), (180, 60, 2, 240)
        )
        self.assertEqual(now["spent"], 0)

    def test_restart_requires_exact_external_control_receipt(self):
        basis = dict(session_id="x", frame_id=4)
        review = dict(basis, id="r", choice="control", scene="UPDATE_RESTART", pending=False)
        decision = dict(
            decision=review, operation="click_element", delivery="sent_unverified", completed_ns=10
        )
        incident = dict(
            phase="A2.entry",
            startup=True,
            reply_valid=True,
            pending=False,
            delegation=decision,
            frame=basis,
            at="2026-12-24T10:00:00+00:00",
            ended_at="2026-12-24T10:00:04+00:00",
        )
        report = dict(
            day="2026-12-24",
            game="wuthering",
            node="login",
            mode="production",
            pending=None,
            spent=0,
            events=[],
            stop="WAITING_WINDOW",
            incidents=[incident],
            external_reviews=[review],
        )
        self.assertTrue(patch_receipt(report, report["day"]))
        self.assertIsNone(patch_receipt(dict(report, spent=60), report["day"]))
        self.assertIsNone(patch_receipt(dict(report, pending="challenge"), report["day"]))
        self.assertIsNone(patch_receipt(report, "2026-12-25"))
        decision["delivery"] = "not_sent"
        self.assertIsNone(patch_receipt(report, report["day"]))
