"""Daily navigation, verified rewards, resource limits and persistence. No game required."""

from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, Mock
from dataclasses import replace
import asyncio
import json
import time
from unittest.mock import patch

from apps.starrail.monitor import publish, read, details
from apps.starrail.live import run_task
from apps.starrail.agent import Step
from apps.starrail.daily import resume_result
from apps.starrail.route import DailyRoute, check_stage, complete, plan_runs, verified_cost
from tests.test_local_agent import obs

STRATEGY = dict(target="目标", stage="测试·侵蚀隧洞", difficulty="VI")
NOW = datetime(2026, 12, 15, 5, tzinfo=timezone.utc)


def daily(value=500, claimed=None, pending=None, tasks=None):
    return dict(
        activity=dict(current=value, track_end=500),
        tasks=tasks or [],
        milestones_claimed=list(range(100, value + 1, 100)) if claimed is None else claimed,
        milestones_claimable=pending or [],
    )


def honor(tab, available=False, xp=100):
    return dict(
        tab=tab,
        level=50,
        xp=dict(current=xp, target=800),
        weekly_xp=dict(current=xp, target=8000),
        claim_all=available,
        claim_active=available,
        missions_badge=available and tab == "任务",
        rewards_badge=available and tab == "奖励",
    )


class PlanTest(TestCase):
    def setUp(self):
        self.power = dict(current=7, reserve=317, cap=300)
        self.payment = {"开拓力": 7, "后备开拓力": 33}
        self.stage = dict(
            stage=STRATEGY["stage"],
            difficulty="VI",
            runs=1,
            cost=40,
            origin="侵蚀隧洞",
            quick_refill=True,
            power=self.power,
            payment=self.payment,
            reserve_cost=33,
        )

    def test_exact_cost(self):
        self.assertEqual(check_stage(STRATEGY, obs("STAGE", self.stage)), self.payment)
        cash = dict(self.stage, power=dict(self.power, current=40))
        for key in ("quick_refill", "payment", "reserve_cost"):
            del cash[key]
        self.assertEqual(check_stage(STRATEGY, obs("STAGE", cash)), {"开拓力": 40})

    def test_reject_mixed_currency_wrong_instance_and_cost(self):
        for updates in (
            dict(payment={**self.payment, "星琼": 1}),
            dict(payment={"后备开拓力": 40}),
            dict(payment=None),
            dict(reserve_cost=32),
            dict(stage="其他"),
            dict(power=dict(self.power, reserve=10)),
            dict(quick_refill=False),
            dict(cost=80),
            dict(runs=2),
            dict(difficulty="V"),
        ):
            with self.subTest(updates=updates):
                self.assertIsNone(check_stage(STRATEGY, obs("STAGE", {**self.stage, **updates})))

    def test_spend_proof(self):
        for reserve in (284, 285):
            self.assertTrue(
                verified_cost(
                    self.power, dict(self.power, current=0, reserve=reserve), self.payment
                )
            )
        for reserve in (275, 283, 286, 317):
            self.assertFalse(
                verified_cost(
                    self.power, dict(self.power, current=0, reserve=reserve), self.payment
                )
            )

    def test_budget_not_recursive(self):
        need = daily(
            100, tasks=[dict(title="累计消耗120点开拓力", progress=dict(current=0, target=120))]
        )
        self.assertEqual(plan_runs(need, dict(spent_daily=dict(current=0, target=180))), 5)
        self.assertEqual(plan_runs(need, dict(spent_week=dict(current=0, target=1400))), 3)
        self.assertEqual(plan_runs(daily(), dict(spent_week=dict(current=560, target=600))), 0)
        self.assertEqual(plan_runs(daily(100), {}), 0)
        with self.assertRaises(ValueError):
            DailyRoute(STRATEGY, trial=True, max_runs=2)

    def test_game_day_changed(self):
        clock = [NOW]
        task = DailyRoute(STRATEGY, now=lambda: clock[0])
        clock[0] += timedelta(days=1)
        self.assertEqual(task.step(obs("WORLD", {})).intent, "REVIEW")


class DailyTest(TestCase):
    def setUp(self):
        self.task = DailyRoute(STRATEGY, now=lambda: NOW)

    def test_final_daily_cannot_leave_with_unknown_claim_or_incomplete_progress(self):
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        task.phase, task.final = "daily", True
        unknown = dict(title="消耗", progress=None, reward_activity=200, button="领取")
        self.assertEqual(
            task.step(obs("DAILY_TRAINING", daily(400, tasks=[unknown]))).intent, "REVIEW"
        )
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        task.phase, task.final = "daily", True
        self.assertEqual(task.step(obs("DAILY_TRAINING", daily(400))).intent, "REVIEW")
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        task.phase = "daily"
        self.assertEqual(task.step(obs("DAILY_TRAINING", daily(100))).intent, "REVIEW")
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        task.phase, task.final = "daily", True
        self.assertEqual(task.step(obs("DAILY_TRAINING", daily())).intent, "CLOSE_DAILY")

    def test_blocked_navigation_keeps_pending_until_honor_matches(self):
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        expected = honor("任务", available=True, xp=100)
        task.blocked_honor = dict(facts=expected)
        task.snapshot.update(
            rewards=dict(pending="claim_battle_pass", review=["pending_reward"]),
            blocked_input_recheck=dict(state="awaiting_honor"),
        )
        task.phase = "blocked_world"
        self.assertEqual(task.step(obs("WORLD", {"world_hud": True})).intent, "OPEN_PHONE")
        self.assertEqual(task.snapshot["rewards"]["pending"], "claim_battle_pass")
        self.assertEqual(task.step(obs("PHONE", {}, "nameless_honor")).intent, "OPEN_HONOR")
        self.assertEqual(
            task.step(obs("NAMELESS_HONOR", honor("奖励"), "missions_tab")).intent, "OPEN_MISSIONS"
        )
        changed = dict(expected, xp=dict(current=200, target=800))
        self.assertEqual(task.step(obs("NAMELESS_HONOR", changed, "claim_all")).intent, "REVIEW")
        self.assertEqual(task.snapshot["rewards"]["pending"], "claim_battle_pass")

    def test_network_relogin_requires_verified_confirmation(self):
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        task.phase = "network_relogin"
        bad = obs("NETWORK_ERROR", {"network_verified": False}, "network_ack")
        self.assertEqual(task.step(bad).intent, "REVIEW")
        task = DailyRoute(STRATEGY, now=lambda: NOW)
        task.phase = "network_relogin"
        good = obs(
            "NETWORK_ERROR", {"network_verified": True, "reauth_prompt": True}, "network_ack"
        )
        good.elements[0]["label"] = "确认"
        self.assertEqual(task.step(good).intent, "ACK_DISCONNECT")
        self.assertEqual(task.phase, "entry")

    def test_resume_requires_receipt_and_identity_and_is_result_only(self):
        instance = dict(pid=123, started=1.0)
        sid = "a" * 32
        source = dict(
            session_id=sid,
            frame_id=20,
            pid=123,
            process_started=1.0,
            hwnd=22,
            ready_ns=time.perf_counter_ns() - 1_000_000_000,
            source="WGC",
        )
        before = dict(current=40, reserve=80, cap=300)
        battle = dict(
            stage=STRATEGY["stage"],
            difficulty="VI",
            before=before,
            support_slot=3,
            payment={"开拓力": 40},
        )
        snapshot = dict(
            pending_battle=battle,
            build_verified_at=NOW.isoformat(),
            status="STOPPED",
            game_day=self.task.day.isoformat(),
            revision="x",
            build=dict(target="目标"),
            battles=[],
        )
        log = [
            dict(instance=instance, revision="x"),
            dict(
                intent="OPEN_TEAM",
                facts=dict(stage=STRATEGY["stage"], power=before, cost=40, runs=1),
            ),
            dict(
                frame=20,
                scene="TEAM",
                intent="START_BATTLE",
                facts=dict(support=True, support_slot=3),
            ),
            dict(
                receipt=dict(
                    action="reviewed_click",
                    state="SENT",
                    session_id=sid,
                    frame_id=20,
                    completed_ns=time.perf_counter_ns(),
                )
            ),
        ]
        with TemporaryDirectory() as folder, patch("apps.starrail.daily.TRACE_ROOT", Path(folder)):
            path = Path(folder) / "starrail" / sid / "000020"
            path.mkdir(parents=True)
            (path / "sample.json").write_text(json.dumps(dict(source=source)), encoding="utf8")
            task = DailyRoute(dict(STRATEGY, revision="x"), now=lambda: NOW)
            for events, hwnd in (
                (log, 99),
                (log[:-1], 22),
                (log + [dict(intent="OPEN_DROPS")], 22),
            ):
                with self.assertRaises(ValueError):
                    resume_result(task, snapshot, events, instance, hwnd)
            resume_result(task, snapshot, log + [dict(intent="TIMEOUT")], instance, 22)
            self.assertEqual((task.phase, task.runs), ("battle", 1))
            self.assertEqual(task.step(obs("TEAM", {}, "start")).intent, "REVIEW")

    def test_modern_resume_requires_bound_plan_and_matching_prior(self):
        from apps.terra import fingerprint

        instance, sid = dict(pid=123, started=1.0), "b" * 32
        strategy = dict(STRATEGY, revision="x")
        before = dict(current=120, reserve=80, cap=300)
        battle = dict(
            stage=strategy["stage"],
            difficulty="VI",
            before=before,
            support_slot=3,
            payment={"开拓力": 120},
            runs=3,
            cost=120,
        )
        prior = dict(target="目标", checked_at=NOW.isoformat(), build={"target": "目标"})
        snapshot = dict(
            pending_battle=battle,
            status="STOPPED",
            game_day=self.task.day.isoformat(),
            revision="x",
            strategy=strategy,
            account="starrail",
            run_limit=5,
            planned_runs=3,
            growth=dict(version="1", target="目标", planner="ready", analysis="test"),
            selection=dict(account="starrail", source="external_plan", selected_for="目标"),
            battles=[],
        )
        request = dict(
            schema="terra/v1",
            id="c" * 32,
            kind="plan",
            mode="live",
            game="starrail",
            identity=dict(
                game="starrail", day=self.task.day.isoformat(), version="1", target="目标"
            ),
            snapshot=dict(target="目标", build=prior["build"]),
            candidate=dict(strategy=strategy),
        )
        answer = dict(
            id=request["id"],
            binding=fingerprint(request),
            choice="adopt",
            scene=None,
            reason="test",
        )
        log = [
            dict(instance=instance, revision="x"),
            dict(
                intent="OPEN_TEAM",
                facts=dict(stage=strategy["stage"], power=before, cost=120, runs=3),
            ),
            dict(
                frame=20,
                scene="TEAM",
                intent="START_BATTLE",
                facts=dict(support=True, support_slot=3),
            ),
            dict(
                receipt=dict(
                    action="reviewed_click",
                    state="SENT",
                    session_id=sid,
                    frame_id=20,
                    completed_ns=time.perf_counter_ns(),
                )
            ),
        ]
        source = dict(
            session_id=sid,
            frame_id=20,
            pid=123,
            process_started=1.0,
            hwnd=22,
            ready_ns=time.perf_counter_ns() - 1_000_000_000,
            source="WGC",
        )
        with TemporaryDirectory() as folder, patch("apps.starrail.daily.TRACE_ROOT", Path(folder)):
            path = Path(folder) / "starrail" / sid / "000020"
            path.mkdir(parents=True)
            (path / "sample.json").write_text(json.dumps(dict(source=source)), encoding="utf8")

            def attempt(prior_value, request_value=request, answer_value=answer):
                return resume_result(
                    DailyRoute(strategy, now=lambda: NOW),
                    snapshot,
                    log,
                    instance,
                    22,
                    prior=prior_value,
                    plan_request=request_value,
                    plan_answer=answer_value,
                )

            self.assertTrue(attempt(prior))
            for invalid in (
                dict(prior, target="其他"),
                dict(prior, checked_at=None),
                dict(prior, build={}),
            ):
                with self.assertRaises(ValueError):
                    attempt(invalid)
            with self.assertRaises(ValueError):
                attempt(prior, dict(request, candidate={}), answer)

    def test_confusable_star_only_when_crosschecked(self):
        from visual_processing.games.starrail_guide import character_name

        self.assertEqual(character_name("星神女阿哈", "/星神*阿哈"), "星神★阿哈")
        self.assertIsNone(character_name("星神女阿哈", "其他阿哈"))
        self.assertIsNone(character_name("星神★阿哈", "阿哈"))
        self.assertEqual(character_name("女主", "女主"), "女主")

    def test_recognized_alias_is_local_other_conflict_is_queued(self):
        with TemporaryDirectory() as out:
            route = DailyRoute(STRATEGY, feedback_dir=Path(out))
            route.snapshot["build"] = dict(target="星神★阿哈", effective_substats=28)
            route.phase = "panel"
            panel = obs(
                "CHARACTER", dict(target="星神女阿哈", effective_substats=28), "first_equipped"
            )
            self.assertEqual(route.step(panel).intent, "READ_EQUIPPED")
            self.assertEqual(route.snapshot["character"]["target"], "星神★阿哈")
            self.assertEqual(route.snapshot["name_review"]["raw"], ["星神女阿哈"])
            self.assertFalse(list(Path(out).glob("*.json")))
            route.phase = "panel_back"
            panel.facts["target"] = "新角色阿哈"
            self.assertEqual(route.step(panel).intent, "REVIEW")
            self.assertTrue((Path(out) / route.snapshot["agent_review"]["note"]).is_file())

    def test_background_loading_requests_focus_once_on_expected_scene_only(self):
        frames = [
            obs(name, {}, n=i) for i, name in enumerate(["UNKNOWN", "ENTRY", "ENTRY", "ENTRY"], 1)
        ]
        for o in frames[:2]:
            o.frame = replace(o.frame, window=replace(o.frame.window, is_foreground=False))
        camera, task, control, processor = Mock(), Mock(), Mock(), Mock()
        task.step.return_value = Step("COMPLETE")
        camera.capture.side_effect = [o.frame for o in frames]
        processor.process = AsyncMock(side_effect=frames)
        asyncio.run(
            run_task(
                task,
                camera,
                processor,
                control,
                focus_result=control.request_foreground,
                waits={None: (5, {"ENTRY"})},
            )
        )
        control.request_foreground.assert_called_once_with(frames[1].frame)
        task.step.assert_called_once_with(frames[-1])
        control.perform.assert_not_called()

    def test_completed_day_prevents_repeating_normal_battle(self):
        task = self.task
        self.assertEqual(task.step(obs("DAILY_TRAINING", daily())).intent, "CLOSE_DAILY")
        self.assertEqual(task.step(obs("WORLD", {})).intent, "OPEN_PHONE")
        self.assertEqual(task.step(obs("PHONE", {}, "nameless_honor")).intent, "OPEN_HONOR")
        self.assertEqual(
            task.step(obs("NAMELESS_HONOR", honor("奖励"), "missions_tab")).intent, "OPEN_MISSIONS"
        )
        self.assertEqual(
            task.step(obs("NAMELESS_HONOR", honor("任务"), "rewards_tab")).intent, "OPEN_REWARDS"
        )
        self.assertEqual(task.step(obs("NAMELESS_HONOR", honor("奖励"))).intent, "CLOSE_HONOR")
        self.assertEqual(task.runs, 0)
        self.assertEqual(task.step(obs("PHONE", {}, "guide")).intent, "OPEN_GUIDE")
        build = dict(target="目标", effective_substats=6, relic_grade="S")
        self.assertEqual(task.step(obs("BUILD_PLAN", build, "inspect")).intent, "READ_CHARACTER")
        panel = obs("CHARACTER", dict(target="目标", effective_substats=6), "first_equipped")
        self.assertEqual(task.step(panel).intent, "READ_EQUIPPED")
        for i in range(1, 7):
            gear = dict(slot=str(i), position=i, hits=[0, 0, 0, 1])
            self.assertEqual(
                task.step(obs("EQUIPPED_RELIC", gear, "next_equipped")).intent,
                "NEXT_EQUIPPED" if i < 6 else "CLOSE_EQUIPPED",
            )
        self.assertEqual(task.step(panel).intent, "CLOSE_CHARACTER")
        self.assertEqual(task.step(obs("BUILD_PLAN", build, "cavern")).intent, "COMPLETE")

    def test_do_not_assign_completion_on_activity_alone(self):
        self.assertFalse(complete(daily(claimed=[])))
        self.assertFalse(complete(daily(pending=[500])))
        self.assertTrue(complete(daily()))
        item = daily(claimed=[], pending=[100, 200, 300, 400, 500])
        self.assertEqual(
            self.task.step(obs("DAILY_TRAINING", item, "milestone_100")).intent, "CLAIM_MILESTONES"
        )
        self.assertEqual(self.task.step(obs("REWARDS", {}, "dismiss")).intent, "CLOSE_DAILY_REWARD")
        self.assertEqual(self.task.step(obs("DAILY_TRAINING", daily())).intent, "CLOSE_DAILY")
        self.assertEqual(self.task.snapshot["claims"], [["milestone", 100]])

    def test_partial_no_resubmit(self):
        item = daily(
            100,
            tasks=[dict(button="领取", progress=dict(current=1, target=1), reward_activity=200)],
        )
        first = obs("DAILY_TRAINING", item, "claim_task_0")
        self.assertEqual(self.task.step(first).intent, "CLAIM_TASK")
        self.assertEqual(self.task.step(first).intent, "REVIEW")
        self.assertIsNone(self.task.step(first).command)

    def test_honor_requires_verified_button_and_experience(self):
        self.task.phase = "missions"
        first = obs("NAMELESS_HONOR", honor("任务", True), "claim_all")
        self.assertEqual(self.task.step(first).intent, "CLAIM_HONOR")
        self.assertEqual(
            self.task.step(obs("NAMELESS_HONOR", honor("任务"), "rewards_tab")).intent, "REVIEW"
        )
        task = DailyRoute(STRATEGY)
        task.phase = "missions"
        first.facts["claim_active"] = False
        self.assertEqual(task.step(first).intent, "REVIEW")

    def test_unexpected_popup_stops(self):
        self.task.phase = "rewards"
        self.assertEqual(self.task.step(obs("REWARDS", {}, "dismiss")).intent, "REVIEW")

    def test_verified_login_failure_keeps_one_budget_across_entry_returns(self):
        popup = obs(
            "LOGIN_NETWORK_ERROR", {"error_code": "1001_0", "network_verified": True}, "network_ack"
        )
        popup.elements[0]["label"] = "确认"
        for attempt in range(1, 4):
            self.assertEqual(self.task.step(popup).intent, "ACK_NETWORK")
            self.assertEqual(self.task.snapshot["login_retries"], attempt)
            self.assertEqual(self.task.step(obs("ENTRY", {}, "enter")).intent, "ENTER")
        self.task.reenter()
        self.assertEqual(self.task.step(popup).intent, "REVIEW")
        for other in ("", "1001_1", "1002_0"):
            task = DailyRoute(STRATEGY)
            verified = replace(popup, facts=dict(network_verified=True, error_code=other))
            self.assertEqual(task.step(verified).intent, "ACK_NETWORK")
            invalid = replace(popup, facts=dict(error_code=other))
            self.assertIsNone(task.step(invalid).command)
        task = DailyRoute(STRATEGY)
        task.phase = "missions"
        self.assertIsNone(task.step(popup).command)

    def test_login_ack_is_specific_and_never_repeats_a_transaction(self):
        item = obs(
            "LOGIN_NETWORK_ERROR", dict(error_code="1001_0", network_verified=True), "network_ack"
        )
        item.elements[0]["label"] = "确认"
        for invalid in (
            replace(item, elements=item.elements * 2),
            replace(item, elements=item.elements + [dict(id="cancel", label="取消")]),
            replace(item, elements=[dict(item.elements[0], label="取消")]),
            replace(item, issues=["unhandled_modal"]),
            replace(item, facts={"error_code": "1001_0"}),
            replace(item, facts=dict(item.facts, resource_retry=True)),
        ):
            self.assertIsNone(DailyRoute(STRATEGY).step(invalid).command)
        task = DailyRoute(STRATEGY)
        task.pending = ("supply", 30)
        self.assertIsNone(task.step(item).command)
        self.assertNotIn("login_retries", task.snapshot)

    def test_new_session_reads_free_login_claim_before_continuing(self):
        info = dict(
            title="登录游戏", button="领取", progress=dict(current=1, target=1), reward_activity=100
        )
        for page, key, intent in (
            (daily(0, tasks=[info]), "claim_task_0", "CLAIM_TASK"),
            (daily(100, claimed=[], pending=[100]), "milestone_100", "CLAIM_MILESTONES"),
            (daily(0), "claim_task_0", "REVIEW"),
        ):
            task = DailyRoute(STRATEGY, now=lambda: NOW)
            task.phase = "daily"
            task.snapshot["login_claim_readback"] = dict(expected=100)
            self.assertEqual(task.step(obs("DAILY_TRAINING", page, key)).intent, intent)
            self.assertEqual(bool(task.snapshot["claims"]), intent == "CLAIM_MILESTONES")

    def test_login_and_download_confirmations_have_separate_budgets(self):
        login = obs(
            "LOGIN_NETWORK_ERROR", dict(error_code="1001_0", network_verified=True), "network_ack"
        )
        login.elements[0]["label"] = "确认"
        download = replace(login, facts=dict(resource_retry=True, network_verified=True))
        for _ in range(3):
            for popup in (login, download):
                self.assertTrue(self.task.local_network_action(popup))
                self.assertEqual(self.task.step(popup).intent, "ACK_NETWORK")
        for popup in (login, download):
            self.assertFalse(self.task.local_network_action(popup))
        self.assertEqual(self.task.snapshot["login_retries"], 3)
        self.assertEqual(self.task.snapshot["resource_retries"], 3)

    def test_equipment_cannot_be_marked_or_used_as_new_drops(self):
        self.task.phase = "equip"
        self.task.snapshot["equipped"] = []
        self.assertEqual(self.task.step(obs("RELIC", {}, "lock", "discard")).intent, "REVIEW")

    def test_target_change_removes_prior_equipment(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            old = dict(
                game_day="2026-12-14",
                build=dict(target="旧目标"),
                character={},
                equipped=[],
                build_verified_at=NOW.isoformat(),
            )
            publish(old, "COMPLETE", "", root)
            publish(dict(game_day="2026-12-15", build=dict(target="新目标")), "REVIEW", "", root)
            latest, previous = read(root)
            self.assertFalse(previous)
            self.assertIn("新目标", details(root))
            self.assertNotIn("旧目标", details(root))
