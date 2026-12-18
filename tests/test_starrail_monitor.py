"""No game, GUI input, real history or live captures in these tests."""

import asyncio
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

from apps.starrail import daily as worker, monitor
from apps.starrail.agent import Step
from apps.starrail.live import run_task
from apps.starrail.route import DailyRoute
from ext_intf import LaunchError
from tests.test_daily_route import NOW, STRATEGY, daily, honor
from tests.test_local_agent import obs


class HistoryTest(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.day = monitor.game_day(NOW)

    def publish(self, offset=0, **values):
        snapshot = dict(game_day=(self.day + timedelta(days=offset)).isoformat(), **values)
        monitor.publish(snapshot, "COMPLETE", "", self.root)

    def view(self, now=NOW):
        return monitor.dashboard(self.root, now=now)

    def test_rollover_duplicate_heartbeats_and_unobserved_days(self):
        self.assertEqual(self.view()["today"], {})
        self.assertEqual(len(self.view()["previous"]), 7)
        self.publish(-9, daily=daily())
        self.publish(-7, daily=daily(300))
        self.publish(-1, daily=daily(claimed=[100, 200, 300, 400], pending=[500]))
        self.publish(daily=daily(), missions=honor("任务"), honor=honor("奖励"))
        self.publish()
        v = self.view()
        self.assertEqual(v["today"]["honor"], "已核对")
        self.assertTrue(v["today"]["complete"])
        self.assertEqual(v["previous"][0][1]["activity"], 300)
        self.assertFalse(v["previous"][-1][1]["complete"])
        self.assertEqual(v["previous"][1][1], {})
        self.assertEqual(len(monitor.load(self.root / "history.json")), 3)
        self.assertEqual(v["daily"]["game_day"], self.day.isoformat())
        before_reset = NOW.replace(hour=19, minute=59)
        self.assertTrue(self.view(before_reset)["today"]["complete"])
        new = self.view(before_reset + timedelta(minutes=1))
        self.assertEqual(new["today"], {})
        self.assertFalse(new["daily"])
        self.assertEqual(new["previous"][-1][1], v["today"])

    def test_complete_script_does_not_mean_completed_day(self):
        self.publish()
        self.assertFalse(self.view()["today"])
        self.publish(daily=daily(claimed=[]), missions=honor("任务", True), honor=honor("奖励"))
        self.assertFalse(self.view()["today"]["complete"])
        self.assertEqual(self.view()["today"]["honor"], "有待领取")
        self.publish(daily=daily(400))
        self.assertFalse(self.view()["today"]["complete"])

    def test_build_does_not_replace_daily_and_stale_or_changed_target_is_flagged(self):
        self.publish(daily=daily(300))
        first = monitor.read(self.root)[0]
        self.publish(
            mode="build",
            build=dict(target="甲"),
            character={},
            equipped=[],
            build_verified_at=NOW.isoformat(),
        )
        self.assertEqual(self.view()["target"], "甲")
        self.assertFalse(self.view()["stale"])
        self.assertTrue(self.view(NOW + timedelta(days=1))["stale"])
        self.publish(mode="build", build=dict(target="乙"))
        self.assertEqual(self.view()["target"], "乙")
        self.assertFalse(self.view()["build"])
        self.assertEqual(monitor.read(self.root)[0], first)
        self.assertEqual(self.view()["today"]["activity"], 300)

    def test_ambiguous_alias_does_not_erase_verified_build(self):
        self.publish(
            mode="build",
            account="starrail",
            build=dict(target="星神★阿哈"),
            character={},
            equipped=[dict(slot="头部")],
            build_verified_at=NOW.isoformat(),
        )
        original = monitor.load(self.root / "build.json")
        self.publish(mode="daily", account="starrail", build=dict(target="星神女阿哈"))
        self.assertEqual(monitor.load(self.root / "build.json"), original)
        self.publish(mode="daily", account="different", build=dict(target="星神女阿哈"))
        self.assertEqual(monitor.load(self.root / "build.json")["account"], "different")

    def test_dead_worker_and_unreadable_state_are_not_running(self):
        monitor.publish(
            dict(worker_pid=123, worker_started=1), "RUNNING", "READY", self.root, run_only=True
        )
        with patch("psutil.Process") as proc:
            proc.return_value.create_time.return_value = 2
            self.assertEqual(self.view()["run"]["status"], "INTERRUPTED")
        (self.root / "run.json").write_text("broken", encoding="utf8")
        self.assertFalse(self.view()["run"])

    def test_full_manual_refresh_skips_daily_claims_and_battles(self):
        task = DailyRoute(STRATEGY, refresh_only=True, now=lambda: NOW)
        claimable = daily(
            100,
            tasks=[dict(button="领取", reward_activity=100, progress=dict(current=1, target=1))],
        )
        build = dict(target="新目标", effective_substats=6, relic_grade="S")
        panel = obs("CHARACTER", dict(target="新目标", effective_substats=6), "first_equipped")
        screens = [
            obs("ENTRY", {}, "enter"),
            obs("WORLD", {}),
            obs("DAILY_TRAINING", claimable, "build_tab", "claim_task_0"),
            obs("BUILD_PLAN", build, "inspect"),
            panel,
        ]
        for i in range(1, 7):
            screens.append(
                obs("EQUIPPED_RELIC", dict(slot=str(i), position=i, hits=[1]), "next_equipped")
            )
        screens.extend([panel, obs("BUILD_PLAN", build, "cavern")])
        intents = [task.step(o).intent for o in screens]
        self.assertEqual(
            intents,
            ["ENTER", "OPEN_GUIDE", "OPEN_BUILD", "READ_CHARACTER", "READ_EQUIPPED"]
            + ["NEXT_EQUIPPED"] * 5
            + ["CLOSE_EQUIPPED", "CLOSE_CHARACTER", "COMPLETE"],
        )
        self.assertTrue(task.snapshot["build_verified_at"])
        self.assertEqual(task.snapshot["build"]["target"], "新目标")
        self.assertFalse(task.snapshot["battles"] or task.snapshot["claims"])
        self.assertNotIn("daily", task.snapshot)

    def test_cancel_between_recognition_and_commit(self):
        frames = [obs("ENTRY", {}, "enter", n=i) for i in (1, 2)]
        task = DailyRoute(STRATEGY)
        camera, control, processor = Mock(), Mock(), Mock()
        camera.capture.side_effect = [o.frame for o in frames]
        processor.process = AsyncMock(side_effect=frames)
        cancel = Mock()

        def report(*args):
            cancel.side_effect = LaunchError("CANCELLED", "停止")

        with self.assertRaises(LaunchError) as err:
            asyncio.run(
                run_task(task, camera, processor, control, report=report, check_stop=cancel)
            )
        self.assertEqual(err.exception.code, "CANCELLED")
        control.perform.assert_not_called()


class SessionTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = Mock()
        self.args = SimpleNamespace(
            launcher_run=None,
            launch=False,
            launch_if_needed=True,
            relic_model=None,
            guide_model=None,
            resume_battle=None,
        )
        self.task = DailyRoute(STRATEGY, feedback_dir=self.root / "feedback")
        self.ready = dict(pid=123, state="ON_TARGET")
        self.off = dict(state="NOT_RUNNING")
        self.manager.status.return_value = self.ready
        self.manager.launch.return_value = dict(self.ready, action="launched")

    def run_worker(self, result):
        def publish(*args, **kw):
            monitor.publish(*args, root=self.root, **kw)

        with (
            patch.object(worker, "identity", return_value=dict(pid=123)),
            patch.object(worker, "output"),
            patch.object(worker, "VisualProcessor"),
            patch.object(worker, "publish", side_effect=publish),
            patch.object(worker, "execute", new=AsyncMock(return_value=result)),
        ):
            return worker.run_session(self.args, self.task, Mock(), self.manager)

    def test_reuses_existing_and_never_closes_it(self):
        self.assertEqual(self.run_worker(Step("COMPLETE")), 0)
        self.manager.launch.assert_not_called()
        self.manager.close.assert_not_called()

    def test_update_stops_before_daily_or_network_recovery(self):
        self.manager.status.return_value = self.off
        self.manager.launch.side_effect = LaunchError("UPDATE_REQUIRED", "请更新星铁")
        self.assertEqual(self.run_worker(Step("COMPLETE")), 1)
        self.manager.launch.assert_called_once()
        self.manager.close.assert_not_called()
        run = monitor.current_run(self.root)
        self.assertEqual(run["status"], "STOPPED")
        self.assertEqual(run["events"][-1]["code"], "UPDATE_REQUIRED")
        self.assertEqual(run["restarts"], 0)

    def test_competing_game_launch_is_attached_and_kept(self):
        self.manager.status.return_value = self.off
        self.manager.launch.return_value = dict(self.ready, action="attached")
        self.assertEqual(self.run_worker(Step("COMPLETE")), 0)
        self.manager.close.assert_not_called()

    def test_stops_and_closes_owned_instance_with_agent_feedback(self):
        self.manager.status.side_effect = [self.off, self.ready, self.off]
        self.assertEqual(self.run_worker(Step("REVIEW", reason="未确认关卡")), 1)
        self.manager.close.assert_called_once_with(expected_pid=123)
        state = monitor.dashboard(self.root)["run"]
        self.assertEqual(state["status"], "REVIEW")
        note = monitor.load(self.root / "feedback" / state["agent_review"]["note"])
        self.assertEqual(note["reason"], "未确认关卡")

    def test_changed_pid_is_never_closed(self):
        other = dict(self.ready, pid=888)
        self.manager.status.side_effect = [self.off, other, other]
        self.assertEqual(self.run_worker(Step("COMPLETE")), 1)
        self.manager.close.assert_not_called()
        self.assertIn("收尾失败", monitor.dashboard(self.root)["run"]["message"])
