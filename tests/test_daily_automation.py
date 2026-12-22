"""Offline tests of the normal route, with no access to a live controller or user state."""

import asyncio
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

from apps.starrail import daily as worker, monitor, planning
from apps.starrail.agent import FriendSupport, Step
from apps.starrail.live import run_task
from apps.starrail.policy import game_day
from ext_intf import LaunchError
from apps.starrail.route import DailyRoute, check_stage, verified_cost
from tests.test_daily_route import STRATEGY, NOW, daily, honor
from tests.test_local_agent import obs
from visual_processing.games.starrail_guide import interruption


def route(now=NOW, **updates):
    return DailyRoute(
        dict(STRATEGY, **updates), build_first=True, now=lambda: now, feedback_dir=None
    )


class Planning(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.day = game_day(NOW)
        self.plan, source = planning.choose(self.root, NOW, "test", local_only=True)
        self.assertEqual(source["source"], "local_default")
        self.snapshot = dict(
            run_id="first",
            game_day=str(self.day),
            selection=source,
            strategy=self.plan,
            daily=daily(),
            missions=honor("任务"),
            honor=honor("奖励"),
            battles=[
                dict(
                    stage=self.plan["stage"],
                    difficulty=self.plan["difficulty"],
                    after=dict(current=100),
                )
            ],
        )

    def test_demo_checks_daily_first_with_frozen_default(self):
        self.save()
        provider = Mock()
        args = SimpleNamespace(
            strategy=None,
            account="test",
            local_only=False,
            refresh_build=False,
            trial=False,
            resume_battle=None,
            max_runs=5,
        )
        args.demo_default = True
        quick = worker.prepare(args, self.root, lambda: NOW, provider)
        args.demo_default = False
        provider.assert_not_called()
        self.assertEqual(quick.snapshot["selection"]["source"], "local_default")
        self.assertEqual(quick.step(obs("DAILY_TRAINING", daily(0), "build_tab")).intent, "REVIEW")
        self.assertNotIn("build_verified_at", quick.snapshot)
        normal = worker.prepare(args, self.root, lambda: NOW)
        self.assertEqual(
            normal.step(obs("DAILY_TRAINING", daily(0), "build_tab")).intent, "OPEN_BUILD"
        )

    def test_missing_farm_file_still_has_a_reviewed_cavern(self):
        plan, meta = planning.choose(self.root, NOW, "test", fallback=self.root / "absent.json")
        self.assertEqual(meta["source"], "local_default")
        self.assertEqual((plan["stage"], plan["difficulty"]), ("密伶之径·侵蚀隧洞", "VI"))
        self.assertEqual(plan["relic_rules"], {})
        self.assertFalse(plan["target_sets_complete"])

    def save(self, status="COMPLETE", **updates):
        monitor.publish(dict(self.snapshot, **updates), status, "", self.root)
        return monitor.load(self.root / "history.json")

    def test_skip_precedes_models_and_launch_and_keeps_original_evidence(self):
        self.save("RUNNING")
        self.save()
        args = SimpleNamespace(
            launcher_run=None,
            refresh_build=False,
            trial=False,
            force_check=False,
            resume_battle=None,
            account="test",
        )
        with (
            patch.object(worker, "load_profile") as profile,
            patch.object(worker, "run_session") as run,
            patch.object(worker, "output"),
        ):
            self.assertEqual(worker.start_daily(args, self.root, lambda: NOW), 0)
            profile.assert_not_called()
            run.assert_not_called()
        days = monitor.load(self.root / "history.json")
        rows = days[str(self.day)]["runs"]
        self.assertEqual([r["source"] for r in rows], ["local_default", "skip"])
        self.assertTrue(planning.skip_today(days, self.day, "test"))
        self.assertFalse(planning.skip_today(days, self.day, "other"))
        self.assertEqual(monitor.read(self.root)[0]["run_id"], "first")
        self.assertIn("已完成跳过", "\n".join(planning.history_lines(days[str(self.day)])))

    def test_only_verified_nontrial_success_is_reused(self):
        for updates in [
            dict(trial=True),
            dict(pending_action="START_BATTLE"),
            dict(battles=[]),
            dict(battles=[dict(stage="其他", after={"current": 1})]),
        ]:
            self.save(**updates)
            self.assertEqual(planning.choose(self.root, NOW, "test")[1]["source"], "local_default")
        self.save("STOPPED")
        self.assertEqual(planning.choose(self.root, NOW, "test")[1]["source"], "local_default")
        for updates in [dict(daily=daily(400)), dict(honor={}), dict(pending_action="CLAIM_HONOR")]:
            self.assertFalse(planning.skip_today(self.save(**updates), self.day, "test"))
        self.save()
        for n, expected in [(1, "history"), (7, "history"), (8, "local_default")]:
            selection = planning.choose(self.root, NOW + timedelta(days=n), "test")[1]
            self.assertEqual(selection["source"], expected)

    def test_plan_priority_expiry_and_changed_target(self):
        self.save()
        proposal = dict(
            account="test", game_day=str(self.day), strategy=dict(self.plan, revision="external")
        )
        monitor.write(self.root / "agent-plan.json", proposal)
        self.assertEqual(planning.choose(self.root, NOW, "test")[0]["revision"], "external")
        self.assertEqual(planning.choose(self.root, NOW, "other")[1]["source"], "local_default")
        self.assertEqual(
            planning.choose(self.root, NOW + timedelta(days=1), "test")[1]["source"], "history"
        )
        self.assertEqual(
            planning.choose(self.root, NOW, "test", local_only=True)[1]["source"], "history"
        )
        self.assertEqual(
            planning.choose(self.root, NOW, "test", override=planning.DEFAULT)[1]["source"],
            "manual",
        )
        provider = Mock(side_effect=TimeoutError())
        self.assertEqual(
            planning.choose(self.root, NOW, "test", provider=provider)[1]["source"], "history"
        )
        monitor.write(self.root / "build.json", dict(account="test", build=dict(target="新角色")))
        plan, source = planning.choose(self.root, NOW, "test")
        self.assertEqual(
            (plan["target"], plan["relic_rules"], source["source"]), ("新角色", {}, "local_default")
        )


def deficit(used=0, target=180):
    task = dict(
        title=f"累计消耗{target}点开拓力",
        progress=dict(current=used, target=target),
        button="前往",
        reward_activity=200,
    )
    return daily(100, tasks=[task])


class Route(TestCase):
    def test_changed_target_keeps_frozen_plan_and_partial_read_does_not_certify(self):
        for grade in ("S", None):
            task = route()
            task.phase = "return_build"
            build = dict(target="另一个", effective_substats=15, relic_grade=grade)
            task.snapshot["build"] = build
            self.assertEqual(
                task.step(obs("BUILD_PLAN", build, "daily_tab")).intent, "OPEN_DAILY_TAB"
            )
            self.assertEqual(task.strategy["target"], STRATEGY["target"])
            self.assertEqual("build_verified_at" in task.snapshot, bool(grade))
            self.assertEqual(
                task.snapshot["events"][-1]["code"], "NEXT_TARGET" if grade else "BUILD_PARTIAL"
            )

    def test_replan_after_each_settlement_and_stop_on_stagnation(self):
        task = route()
        for i in range(3):
            task.phase, task.final = "daily", bool(i)
            task.snapshot["battles"] = [{}] * i
            step = task.step(obs("DAILY_TRAINING", deficit(), "build_tab"))
            self.assertEqual(step.intent, "REVIEW" if i == 2 else "OPEN_BUILD")
            self.assertEqual(task.runs, 5)
        self.assertIn("连续两场", step.reason)

    def test_rolling_weekly_goal_cannot_trigger_extra_spending(self):
        for spent, goal in [(0, 40), (40, 80)]:
            task = route()
            task.snapshot.update(
                daily=daily(100),
                missions=dict(honor("任务"), spent_week=dict(current=spent, target=goal)),
            )
            task.phase = "rewards"
            self.assertEqual(task.step(obs("NAMELESS_HONOR", honor("奖励"))).intent, "REVIEW")
            self.assertEqual(task.runs, 0)

    def test_finish_before_considering_remaining_budget(self):
        task = route()
        task.phase = "rewards"
        task.snapshot.update(daily=daily(), missions=honor("任务"))
        self.assertEqual(task.step(obs("NAMELESS_HONOR", honor("奖励"))).intent, "COMPLETE")
        self.assertFalse(task.snapshot["battles"])

    def test_weekly_target_and_first_row_check_remaining_on_exit(self):
        for need, name in [(True, "材料本"), (False, "首行本")]:
            task = route(NOW - timedelta(days=1), needs_echo=need, echo_stage="材料本")
            task.phase, task.runs = "select_stage", 3
            self.assertEqual(task.step(obs("BUILD_PLAN", {}, "echo_tab")).intent, "ECHO_LIST")
            view = dict(remaining=3, at_top=True, first_row="首行本")
            self.assertEqual(task.step(obs("ECHO_LIST", view, "echo:" + name)).intent, "OPEN_ECHO")
            stage = dict(
                stage=name,
                difficulty="VI",
                origin="历战余响",
                cost=30,
                runs=1,
                remaining=3,
                power=dict(current=120, cap=300, reserve=0),
            )
            self.assertEqual(task.step(obs("STAGE", stage, "challenge")).intent, "OPEN_TEAM")
            task.phase, task.echo_expected = "exited", 2
            task.snapshot["battles"].append(task.snapshot.pop("pending_battle"))
            stage["remaining"] = 2 if need else 3
            self.assertEqual(
                task.step(obs("STAGE", stage)).intent, "RETURN_WORLD" if need else "REVIEW"
            )

    def test_exhausted_weekly_returns_to_cavern(self):
        task = route(NOW - timedelta(days=1), needs_echo=False)
        task.phase = "echo_list"
        self.assertEqual(
            task.step(obs("ECHO_LIST", dict(remaining=0), "category_list")).command.operation,
            "guide_up",
        )
        self.assertEqual(task.step(obs("GUIDE_CATEGORIES", {}, "back_build")).intent, "BACK_BUILD")
        self.assertEqual(task.step(obs("BUILD_PLAN", {}, "cavern")).intent, "OPEN_CAVERN")

    def test_last_open_guide_page_can_be_weekly(self):
        task = route(NOW - timedelta(days=1), needs_echo=False)
        self.assertEqual(task.step(obs("ECHO_LIST", {}, "back_build")).intent, "BACK_BUILD")
        self.assertEqual(
            task.step(obs("BUILD_PLAN", dict(target="甲"), "inspect")).intent, "READ_CHARACTER"
        )
        task.phase, task.final = "daily", True
        self.assertEqual(task.step(obs("ECHO_LIST", {}, "daily_tab")).intent, "OPEN_DAILY_TAB")

    def test_ambiguous_weekly_remaining_and_increase_block_challenge(self):
        for value in (None, True, 4, 3):
            task = route(NOW - timedelta(days=1), needs_echo=False)
            task.phase, task.echo_remaining = "echo_list", 2
            view = dict(remaining=value, at_top=True, first_row="首行本")
            step = task.step(obs("ECHO_LIST", view, "echo:首行本"))
            self.assertEqual(step.intent, "REVIEW")
            self.assertIsNone(step.command)

    def test_partial_reward_without_challenge_and_positive_second_round(self):
        task = route()
        task.phase = "daily"
        claim = daily(100, claimed=[], pending=[100])
        self.assertEqual(
            task.step(obs("DAILY_TRAINING", claim, "milestone_100")).intent, "CLAIM_MILESTONES"
        )
        self.assertEqual(task.step(obs("DAILY_TRAINING", daily(100))).intent, "REVIEW")
        self.assertEqual(task.snapshot["claims"], [["milestone", 100]])
        task = route()
        for count in range(2):
            task.phase, task.final = "daily", bool(count)
            task.snapshot["battles"] = [{}] * count
            self.assertEqual(
                task.step(obs("DAILY_TRAINING", deficit(count * 40, 80), "build_tab")).intent,
                "OPEN_BUILD",
            )
            self.assertEqual(task.runs, 2)
        self.assertEqual(task.no_progress, 0)

    def test_fuel_requires_item_only_breakdown_and_correct_balance(self):
        power = dict(current=0, reserve=0, cap=300, fuel=3)
        stage = dict(
            STRATEGY,
            origin="侵蚀隧洞",
            runs=1,
            cost=40,
            power=power,
            payment={"燃料": 1},
            quick_refill=True,
        )
        self.assertIsNone(check_stage(STRATEGY, obs("STAGE", stage)))
        stage.update(fuel_verified=True)
        self.assertEqual(check_stage(STRATEGY, obs("STAGE", stage)), {"燃料": 1})
        self.assertTrue(verified_cost(power, dict(power, current=20), stage["payment"]))
        stage["payment"]["星琼"] = 1
        self.assertIsNone(check_stage(STRATEGY, obs("STAGE", stage)))

    def test_last_slot_needs_positive_vacancy_and_stable_friend(self):
        for changes in [
            {},
            dict(empty_slot=None),
            dict(first_friend_portrait="changed"),
            dict(message="队伍角色已满"),
        ]:
            task = FriendSupport()
            facts = dict(
                members=list("甲乙丙丁"),
                support=False,
                swap_rows=[],
                friend_rows=[2, 3],
                first_friend_portrait="face",
            )
            self.assertEqual(
                task.step(obs("SUPPORT", facts, "remove_last", "friend_2")).intent, "VACATE_LAST"
            )
            vacant = dict(facts, members=["甲", "乙", "丙", None], empty_slot=4)
            vacant.update(changes)
            step = task.step(obs("SUPPORT", vacant, "friend_2"))
            if changes:
                self.assertEqual(step.intent, "REVIEW")
                continue
            self.assertEqual(step.intent, "PICK_FRIEND")
            replacement = dict(
                facts,
                members=list("甲乙丙戊"),
                support=True,
                support_name="戊",
                support_slot=4,
                selected_row=2,
            )
            self.assertEqual(
                task.step(obs("SUPPORT", replacement, "confirm")).intent, "CONFIRM_SWAP"
            )
            self.assertEqual(task.step(obs("TEAM", replacement)).intent, "COMPLETE")


class Interruptions(TestCase):
    def test_modal_classification(self):
        for text, scene in [
            ("遗器背包已满", "RELIC_BAG_FULL"),
            ("网络连接已断开", "NETWORK_ERROR"),
            ("领取成功", "UNKNOWN"),
        ]:
            result = obs("UNKNOWN", {})
            reader = SimpleNamespace(
                result=result, text=AsyncMock(side_effect=["提示", text, "", ""])
            )
            self.assertTrue(asyncio.run(interruption(reader)))
            self.assertEqual(result.scene, scene)
            if scene != "UNKNOWN":
                action = route().step(result)
                self.assertEqual(
                    action.intent, "NETWORK_FAILURE" if scene == "NETWORK_ERROR" else "REVIEW"
                )
                self.assertIsNone(action.command)

    def test_demo_three_fresh_pairs_before_review_no_extra_input(self):
        task = route()
        task.phase = "daily"
        pairs = [obs("DAILY_TRAINING", daily(99), n=i) for i in range(1, 7)]
        camera, processor, control = Mock(), Mock(), Mock()
        camera.capture.side_effect = [o.frame for o in pairs]
        processor.process = AsyncMock(side_effect=pairs)
        listener = Mock()
        with worker.inspection.observe_with(listener):
            result = asyncio.run(run_task(task, camera, processor, control))
        self.assertEqual(result.intent, "REVIEW")
        self.assertEqual(
            [c.kwargs["attempt"] for c in listener.call_args_list if c.args[0] == "recheck"],
            [1, 2, 3],
        )
        self.assertEqual(camera.capture.call_count, 6)
        control.perform.assert_not_called()

    def test_demo_read_recovers_before_review(self):
        task = route()
        task.phase = "daily"
        task.pending = ("task", 100)
        frames = [
            obs("DAILY_TRAINING", daily(99) if i < 5 else deficit(), "build_tab", n=i)
            for i in range(1, 7)
        ]
        camera, processor, control = Mock(), Mock(), Mock()
        camera.capture.side_effect = [o.frame for o in frames]
        processor.process = AsyncMock(side_effect=frames)
        with worker.inspection.observe_with(Mock()):
            asyncio.run(run_task(task, camera, processor, control, max_steps=1))
        self.assertEqual(task.snapshot["claims"], [["task", 100]])
        control.perform.assert_called_once()
        self.assertEqual(control.perform.call_args.args[0].frame_id, 6)

    def test_milestone_animation_must_settle_before_decision(self):
        frames = [obs("DAILY_TRAINING", daily(100, claimed=[]), n=i) for i in range(1, 6)]
        for i, f in enumerate(frames):
            if i < 3:
                f.issues.append("uncertain_milestone")
            else:
                f.facts["milestones_claimable"] = [100]
        camera, processor, control, task = Mock(), Mock(), Mock(), Mock()
        camera.capture.side_effect = [o.frame for o in frames]
        processor.process = AsyncMock(side_effect=frames)
        task.step.return_value = Step("COMPLETE")
        asyncio.run(run_task(task, camera, processor, control))
        task.step.assert_called_once_with(frames[-1])
        control.perform.assert_not_called()

    def test_unconfirmed_network_ack_is_not_clicked_twice(self):
        frames = [
            obs(
                "LOGIN_NETWORK_ERROR",
                dict(error_code="1001_0", network_verified=True),
                "network_ack",
                n=i,
            )
            for i in range(1, 5)
        ]
        for item in frames:
            item.elements[0]["label"] = "确认"
        camera, processor, control = Mock(), Mock(), Mock()
        camera.capture.side_effect = [o.frame for o in frames]
        processor.process = AsyncMock(side_effect=frames)
        control.perform.return_value = SimpleNamespace(completed_ns=0)
        with self.assertRaises(LaunchError) as error:
            asyncio.run(run_task(route(), camera, processor, control, waits=worker.WAITS))
        self.assertEqual(error.exception.code, "UNCONFIRMED")
        control.perform.assert_called_once()

    def simulate(self, task, intents, *, owned=True):
        manager = Mock()
        off = dict(state="NOT_RUNNING")
        manager.status.return_value = off if owned else dict(pid=7, state="ON_TARGET")

        def launch(*, cancel):
            manager.status.return_value = dict(
                pid=100 + manager.launch.call_count, state="ON_TARGET", action="launched"
            )
            return manager.status.return_value

        def close(expected_pid):
            self.assertEqual(expected_pid, manager.status.return_value["pid"])
            manager.status.return_value = off

        manager.launch.side_effect, manager.close.side_effect = launch, close
        args = SimpleNamespace(
            launcher_run=None,
            launch=False,
            launch_if_needed=True,
            relic_model=None,
            guide_model=None,
            resume_battle=None,
        )
        with (
            patch.object(worker, "Event") as event,
            patch.object(worker, "VisualProcessor"),
            patch.object(worker, "publish"),
            patch.object(worker, "output"),
            patch.object(worker, "identity", side_effect=lambda profile, pid: dict(pid=pid)),
            patch.object(worker, "execute", new=AsyncMock(side_effect=[Step(i) for i in intents])),
        ):
            event.return_value.is_set.return_value = event.return_value.wait.return_value = False
            status = worker.run_session(args, task, Mock(), manager)
        return status, manager.launch.call_count, manager.close.call_count

    def test_three_restarts_for_owned_instance_only(self):
        task = route()
        self.assertEqual(self.simulate(task, ["NETWORK_FAILURE"] * 4), (1, 4, 4))
        self.assertEqual(task.snapshot["restarts"], 3)
        self.assertIn("三次", task.snapshot["events"][-1]["message"])
        self.assertEqual(self.simulate(route(), ["NETWORK_FAILURE"], owned=False), (1, 0, 0))

    def test_uncertain_actions_stop_without_retry(self):
        for phase in ("battle", "drops", "daily", "friend"):
            task = route()
            task.phase = phase
            if phase == "daily":
                task.pending = ("task", 100)
            if phase == "friend":
                task.snapshot["pending_action"] = "VACATE_LAST"
            self.assertEqual(self.simulate(task, ["NETWORK_FAILURE"]), (1, 1, 1))
            self.assertEqual(task.snapshot["restarts"], 0)
            self.assertIn("禁止自动重发", task.snapshot["events"][-1]["message"])

    def test_recovery_keeps_budget(self):
        task = route()
        task.snapshot["battles"].append({"stage": "verified"})
        self.assertEqual(self.simulate(task, ["NETWORK_FAILURE", "COMPLETE"]), (0, 2, 2))
        self.assertEqual(len(task.snapshot["battles"]), 1)
        self.assertEqual(task.snapshot["events"][-1]["code"], "RECOVERED")
