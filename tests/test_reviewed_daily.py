"""Failure injection for local daily exits. All controls and game frames are fakes."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock

from apps.field_routine import Routine, Review, planned_action
from apps.starrail.live import run_task
from apps.starrail.monitor import honor_status
from ext_intf import LaunchError
from scripts.field_daily import Offline, scenario
from tests.test_daily_automation import deficit, route
from tests.test_daily_route import daily, honor
from tests.test_local_agent import obs


def drive(task, views, control, analyst=None):
    camera = Mock()
    camera.capture.side_effect = [v.frame for v in views]
    processor = SimpleNamespace(process=AsyncMock(side_effect=views))
    return asyncio.run(run_task(task, camera, processor, control, max_steps=1, advisor=analyst))


def battle():
    job = route()
    job.phase = "battle"
    job.snapshot["pending_battle"] = dict(
        stage="test",
        cost=120,
        runs=3,
        before=dict(current=300, cap=300, reserve=100),
        payment={"开拓力": 120},
    )
    return job


def grid(n, power=180):
    view = obs(
        "BATTLE_RESULT",
        dict(success=True, runs=3, power=dict(current=power, cap=300, reserve=100)),
        "exit_stage",
        n=n,
    )
    view.issues.append("incomplete_drop_grid")
    return view


class RadioRecovery(TestCase):
    def test_pair_and_controller_do_not_accept_conflicting_radio_evidence(self):
        from apps.field_live import menu_pair

        reader, steps, evidence = Mock(), Mock(), Mock()
        steps.waveplate_rows = set()
        none = dict(
            scene="pass",
            game="wuthering",
            label="radio_off_air",
            pass_off_air=True,
            battle_pass="unavailable",
            pass_rewards="unavailable",
        )
        evidence.pair.return_value = none
        steps.merge.return_value = dict(scene="unknown", game="wuthering", claimable=True)
        self.assertIsNone(menu_pair(reader, steps, evidence, 1, 2, None, "radio"))
        for data, expected in (
            (none, "finish"),
            (dict(none, pass_max=True), "conflicting_radio_status"),
            (dict(none, battle_pass="claimable"), "conflicting_radio_status"),
        ):
            ctx, rows = scenario("wuthering", "already_done")
            port = Offline("wuthering", [dict(view=data)])
            routine = Routine(ctx, "replay")
            routine.report["daily"] = True
            result = routine.run(port)
            self.assertEqual(result["stop"], expected)
            self.assertFalse(result["events"])


class ReviewDeadline(TestCase):
    def test_live_exception_bound_does_not_shorten_planning_or_other_games(self):
        from apps.terra import review_window

        for game in ("starrail", "wuthering", "zzz"):
            self.assertEqual(review_window(game, "review", "live", 75), 15)
            self.assertEqual(review_window(game, "review", "live", 4), 4)
            self.assertEqual(review_window(game, "plan", "live", 75), 75)
            self.assertEqual(review_window(game, "review", "replay", 75), 75)
        self.assertEqual(review_window("other", "review", "live", 75), 75)


class RailRecovery(TestCase):
    def test_weekly_mixed_needs_both_decrements_and_only_exits(self):
        from apps.starrail.route import ECHO

        def weekly():
            job = battle()
            job.origin, job.echo_remaining = ECHO, 3
            job.snapshot["pending_battle"].update(
                origin=ECHO, runs=1, echo_before=3, cost=30, payment={"开拓力": 30}
            )
            return job

        def result(n):
            view = grid(n, 270)
            view.facts.update(runs=1, echo_after=2, reward_layout="weekly_mixed")
            return view

        job, control, advisor = weekly(), Mock(), Mock()
        drive(job, [result(1), result(2)], control, advisor)
        advisor.review.assert_not_called()
        control.perform.assert_called_once()
        self.assertEqual(job.phase, "exited")
        self.assertEqual(job.snapshot["battles"][0]["decisions"], [])
        for delta in (
            {"echo_after": 1},
            {"power": {"current": 300}},
            {"reward_layout": "other"},
            {"runs": 2},
        ):
            job, view = weekly(), result(1)
            view.facts.update(delta)
            self.assertTrue(job.preview_review(view))
            self.assertFalse(job.snapshot["battles"])

    def test_unreadable_claim_never_routes_to_pass_or_paid_stage(self):
        for final in (True, False):
            job = route()
            job.phase, job.final = "daily", final
            data = deficit()
            data["tasks"].append(dict(button="领取", progress=None, reward_activity=200))
            self.assertIsNone(job.step(obs("DAILY_TRAINING", data, "build_tab")).command)
            self.assertEqual(job.phase, "daily")
            self.assertEqual(job.runs, 0)

    def test_missing_tier_while_full_has_no_exit(self):
        job = route()
        job.phase = "daily"
        self.assertEqual(job.step(obs("DAILY_TRAINING", daily(claimed=[100]))).intent, "REVIEW")
        self.assertEqual(job.phase, "daily")

    def test_only_unclaimed_daily_deficit_freezes_plan(self):
        job = route()
        job.phase = "daily"
        job.planning = Mock(frozen=False)
        view = obs("DAILY_TRAINING", deficit(0, 120), "build_tab")
        self.assertIsNone(job.preview_review(view))
        job.planning.freeze.assert_not_called()
        self.assertEqual(job.step(view).intent, "OPEN_BUILD")
        job.planning.freeze.assert_called_once_with(job)
        self.assertEqual(job.runs, 3)

    def test_final_missing_grid_requires_three_local_pairs_and_matched_cost(self):
        control, analyst, job = Mock(), Mock(), battle()
        drive(job, [grid(n) for n in range(1, 7)], control, analyst)
        analyst.review.assert_not_called()
        control.perform.assert_called_once()
        self.assertEqual(control.perform.call_args.args[1].frame_id, 6)
        self.assertEqual(job.snapshot["battles"][0]["drops_status"], "unverified")
        self.assertEqual(job.phase, "exited")
        self.assertNotIn("pending_battle", job.snapshot)
        for balance in (184, 300):
            job = battle()
            job.defer_grid = True
            self.assertEqual(job.step(grid(1, balance)).intent, "REVIEW")
            self.assertIn("pending_battle", job.snapshot)
            self.assertFalse(job.snapshot["battles"])

    def test_no_relogin_after_unconfirmed_claim(self):
        view = obs("NETWORK_ERROR", dict(network_verified=True), "network_ack")
        # A generic network error is not a verified re-login prompt.
        self.assertIsNone(route().step(view).command)
        view.facts["reauth_prompt"] = True
        view.elements[0]["label"] = "确认"
        job = route()
        job.phase = "daily"
        job.pending = ("task", 100)
        self.assertIsNone(job.step(view).command)
        self.assertEqual(job.pending, ("task", 100))
        job = route()
        self.assertEqual(job.step(view).intent, "ACK_DISCONNECT")
        self.assertIsNone(job.step(view).command)

    def test_one_retry_only_with_pre_down_refusal(self):
        for code, change, expected in [
            ("POINT_BLOCKED", False, 2),
            ("INPUT_UNCERTAIN", False, 1),
            ("POINT_BLOCKED", True, 1),
            ("RELEASE_FAILED", False, 1),
        ]:
            job, control = route(), Mock()
            job.phase = "missions"
            job.snapshot["daily"] = daily()
            views = [
                obs(
                    "NAMELESS_HONOR",
                    honor("任务", True, 150 if change and n > 2 else 100),
                    "claim_all",
                    n=n,
                )
                for n in range(1, 5)
            ]
            control.perform.side_effect = [LaunchError(code, code), Mock()]
            if expected == 1:
                with self.assertRaises(LaunchError):
                    drive(job, views, control)
            else:
                drive(job, views, control)
                self.assertEqual(control.perform.call_args.args[1].frame_id, 4)
            self.assertEqual(control.perform.call_count, expected)
            self.assertEqual(job.pending, ("honor", "任务"))

    def test_max_pass_no_claim_even_if_badge_visible(self):
        job = route()
        job.phase = "honor"
        job.snapshot.update(daily=daily(), rewards={"pending": None})
        facts = dict(honor("任务", True), pass_max=True)
        self.assertEqual(job.step(obs("NAMELESS_HONOR", facts, "claim_all")).intent, "COMPLETE")
        self.assertEqual(honor_status(job.snapshot), "已核对")
        self.assertEqual(job.snapshot["rewards"]["battle_pass"], "skipped_max")


class WuRecovery(TestCase):
    def test_no_finish_without_score_and_closed_tiers(self):
        facts = dict(
            game="wuthering", scene="daily", claimed_tiers=5, complete=True, claimable=False
        )
        for change in ({}, {"activity": 90}, {"activity": 100, "claimable": True}):
            self.assertNotEqual(planned_action("wuthering", {**facts, **change}, True), "finish")

    def test_optional_unknown_event_and_confirmed_max_do_not_request_review(self):
        ctx, rows = scenario("wuthering", "missing_event")
        rows[1]["visited"] = True
        opening = next(r for r in rows if r["ack"] == "open_pass")
        opening["view"]["pass_max"] = True
        report = Routine(ctx, "simulation").run(Offline("wuthering", rows))
        self.assertEqual((report["stop"], report["signin"]), ("finish", "unverified"))
        self.assertEqual(report["events"][-1]["action"], "open_pass")
        self.assertEqual(report["pass_rewards"], "skipped_max")
        self.assertIsNone(report["handoff"])

    def test_verified_debit_persists_even_if_daily_read_fails(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        row = next(r for r in rows if r["ack"] == "challenge")
        row.pop("view")
        row["read_daily"] = True
        port = Offline("wuthering", rows)
        port.start = Mock(side_effect=[port.start(), Review("missing_daily_after_settlement")])
        saves = []
        report = Routine(ctx, "simulation", save=lambda s: saves.append(deepcopy(s))).run(port)
        self.assertEqual(report["stop"], "missing_daily_after_settlement")
        self.assertEqual((report["spent"], report["pending"]), (80, None))
        self.assertTrue(saves[-2]["progress_guard"]["verify_first"])
        ctx["progress_guard"] = report["progress_guard"]
        _, more = scenario("wuthering", "waveplate_180")
        resumed = Routine(ctx, "simulation").run(Offline("wuthering", more))
        self.assertEqual(resumed["stop"], "verify_waveplate_progress")
        self.assertEqual(resumed["spent"], 0)

    def test_reobserve_after_payment_has_a_new_counter_before_next_challenge(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        row = next(r for r in rows if r["ack"] == "challenge")
        current = row["view"]

        # The production adapter defers its detailed read until settlement is saved.
        class Delayed(Offline):
            def perform(self, action, before, plan, balance):
                original = super().perform(action, before, plan, balance)
                if original is row:
                    return {
                        **{k: v for k, v in original.items() if k != "view"},
                        "read_daily": True,
                    }
                return original

        port = Delayed("wuthering", rows)
        port.start = Mock(
            side_effect=[port.start(), dict(current, waveplate_task_remaining=None), current]
        )
        r = Routine(ctx, "simulation").run(port)
        self.assertEqual(r["stop"], "finish")
        battles = [event for event in r["events"] if event["action"] == "challenge"]
        self.assertEqual([event["cost"] for event in battles], [80, 80, 40])
        self.assertEqual(battles[0]["unreadable_pairs"], 1)

    def test_unknown_after_payment_does_not_authorize_farm_or_reset_limit(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        row = next(r for r in rows if r["ack"] == "challenge")
        row["view"].update(
            waveplate_task_remaining=None, claimed_tiers=None, task_ready=None, claimable=None
        )
        r = Routine(ctx, "simulation", farm=True).run(Offline("wuthering", rows))
        self.assertEqual((r["stop"], r["spent"]), ("verify_waveplate_progress", 80))

    def test_one_double_is_one_observation_when_progress_is_visible(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        first = next(r for r in rows if r["ack"] == "challenge")
        first["view"]["waveplate_task_remaining"] = 180
        rows = rows[: rows.index(first) + 1]
        r = Routine(ctx, "simulation").run(Offline("wuthering", rows))
        self.assertEqual(r["progress_guard"]["units"], 1)
        self.assertEqual(r["spent"], 80)

    def test_second_verified_dodge_row_explains_seventy_points(self):
        for bundle in (None, "dodge"):
            ctx, rows = scenario("wuthering", "waveplate_180")
            item = next(r for r in rows if r["ack"] == "open_daily")
            item["view"].update(
                activity=20,
                task_ready=True,
                claimed_tiers=1,
                claimable=False,
                label="wu_tasks",
                ready_task="waveplate",
                waveplate_task_remaining=0,
                bundled_task=bundle,
            )
            result = dict(
                item["view"],
                activity=90,
                task_ready=False,
                claimable=True,
                label="tier80_ready",
                ready_task=None,
                bundled_task=None,
            )
            steps = rows[: rows.index(item) + 1] + [dict(ack="claim_activity", view=result)]
            report = Routine(ctx, "simulation").run(Offline("wuthering", steps))
            self.assertEqual(report["stop"] == "unverified_task_points", bundle is None)
            self.assertEqual(report["pending"] == "claim_activity", bundle is None)

    def test_wrong_daily_increment_blocks_repeated_claim(self):
        ctx, rows = scenario("wuthering", "waveplate_180")
        initial = next(r for r in rows if r["ack"] == "open_daily")
        initial["view"].update(
            activity=30,
            task_ready=True,
            claimed_tiers=1,
            claimable=False,
            label="wu_tasks",
            ready_task="liberation",
            waveplate_task_remaining=20,
        )
        result = dict(initial["view"], activity=35)
        rows = rows[: rows.index(initial) + 1] + [dict(ack="claim_activity", view=result)]
        report = Routine(ctx, "simulation").run(Offline("wuthering", rows))
        self.assertEqual(report["stop"], "unverified_task_points")
        self.assertEqual(report["pending"], "claim_activity")
