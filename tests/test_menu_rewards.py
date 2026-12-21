"""Scripted observations exercise unseen menus without a game, camera or real input."""

import sys
from collections import deque
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from apps.menu_rewards import MenuRewards, fund_action, rewards
from apps.starrail.monitor import daily_lines, load, publish
from apps.starrail.planning import history_lines, skip_today
from apps.starrail.route import DailyRoute
from apps.zzz import daily as zzz
from ext_intf import LaunchError
from tests.test_daily_route import NOW, STRATEGY, daily, honor
from tests.test_local_agent import obs


class RewardTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.frames = deque()
        self.number = 0
        self.sent = []
        self.saved = []
        self.status = {"run_id": "offline"}
        self.window = Obj(
            game="zzz",
            pid=1,
            process_started=1,
            hwnd=5,
            thread_id=8,
            window_class="fake",
            client_rect=(0, 0, 1920, 1080),
            window_rect=(0, 0, 1920, 1080),
            dpi=96,
            monitor="test",
            display_key="display",
            client_size=(1920, 1080),
            window_mode="fullscreen_like",
            is_foreground=True,
        )
        self.menu = MenuRewards(
            "zzz",
            "3.4.0",
            self.status,
            self.frames.popleft,
            self,
            lambda: self.saved.append(self.status["rewards"]["pending"]),
            lambda: None,
            root=self.root,
        )
        self.pages = {}
        self.routes = {}
        self.menu.steps = Obj(
            pages=self.pages,
            routes=self.routes,
            identify=lambda x: x if x in self.pages else None,
        )
        self.r = self.status["rewards"]

    def frame(self, label):
        self.number += 1
        now = self.number * 1_000_000_000
        return Obj(
            session_id="test",
            frame_id=self.number,
            origin="WGC",
            input_ready=True,
            received_ns=now,
            ready_ns=now,
            captured_ns=now,
            pixels=label,
            window=self.window,
        )

    def perform(self, frame, cmd):
        self.sent.append((frame.pixels, cmd.operation, self.saved[-1]))
        return Obj(
            state="SENT",
            session_id=frame.session_id,
            frame_id=frame.frame_id,
            completed_ns=frame.ready_ns + 10,
        )

    def path(self, action, start, end):
        move = "escape" if action == "return_world" else (100, 100, 125, 130)
        self.routes[action, start] = ([start, end], [move])
        self.frames.extend(self.frame(k) for k in (start, start, end, end))

    def test_missing_calibration_no_hud_click(self):
        self.menu.hud = Mock()
        self.menu.hud.pair.return_value = {"events": {"badge": True}}
        self.assertFalse(self.menu.signin(self.frame("w"), "WORLD"))
        self.assertFalse(self.menu.signin(self.frame("w"), "WORLD"))
        self.menu.city_fund(self.frame("done"))
        self.assertEqual(self.r["signin"], "unverified")
        self.assertEqual(self.r["handoff"], "codex")
        self.assertEqual(len(self.r["review"]), 2)
        self.assertFalse(self.sent)

    def test_rail_travel_verifies_claim_and_return_before_starting_detour(self):
        self.menu.game = self.window.game = "starrail"
        self.r.update(
            signin="unverified",
            signin_evidence="phone_entry",
            review=["needs_calibration_open_signin"],
            handoff="codex",
        )
        self.pages.update(
            w=("world", {}),
            s=("signin", {"signin": "claimable"}),
            c=("signin", {"signin": "claimed"}),
        )
        self.assertFalse(self.menu.signin(self.frame("s"), "TRAVEL_LOG"))
        self.assertEqual(self.sent, [])
        first, second = self.frame("s"), self.frame("s")
        self.path("claim_signin", "s", "c")
        self.path("return_world", "c", "w")
        self.assertTrue(self.menu.signin(first, "TRAVEL_LOG"))
        self.assertTrue(self.menu.signin(second, "TRAVEL_LOG"))
        self.assertEqual(self.r["signin"], "claimed")
        self.assertEqual(self.r["review"], [])
        self.assertNotIn("handoff", self.r)
        self.assertFalse(self.menu.signin(self.frame("s"), "TRAVEL_LOG"))
        self.assertEqual(len(self.sent), 2)

    def test_signin_claim_and_return(self):
        self.pages.update(
            w=("world", {}),
            s=("signin", {"signin": "claimable"}),
            c=("signin", {"signin": "claimed"}),
        )
        self.assertFalse(self.menu.signin(self.frame("s"), "MONTHLY"))
        first, f = self.frame("w"), self.frame("w")
        self.path("open_signin", "w", "s")
        self.path("claim_signin", "s", "c")
        self.path("return_world", "c", "w")
        self.assertTrue(self.menu.signin(first, "WORLD"))
        self.assertTrue(self.menu.signin(f, "WORLD"))
        self.assertFalse(self.menu.signin(self.frame("w"), "WORLD"))
        self.assertEqual(self.r["signin"], "claimed")
        self.assertEqual(self.r["claims"], ["claim_signin"])
        self.assertEqual(self.sent[1], ("s", "click_element", "claim_signin"))
        self.assertIsNone(self.r["pending"])
        self.assertFalse(self.frames)

    def test_star_rail_no_event_returns_without_claim(self):
        self.menu.game = self.window.game = "starrail"
        self.pages.update(w=("world", {}), s=("signin", {"signin": "absent"}))
        self.assertTrue(self.menu.signin(self.frame("s"), "UNKNOWN"))
        f = self.frame("s")
        self.path("return_world", "s", "w")
        self.assertTrue(self.menu.signin(f, "UNKNOWN"))
        self.assertEqual(self.r["signin"], "absent")
        self.assertEqual(self.sent, [("s", "escape", None)])

    def test_fund_free_task_xp_and_levels(self):
        self.pages.update(
            d=("daily", {}),
            t=("pass", {"battle_pass": "incomplete", "free_task_ready": True}),
            m=("pass", {"battle_pass": "claimable"}),
            c=("pass", {"battle_pass": "claimed"}),
            l=("pass", {"pass_rewards": "claimable"}),
            r=("pass", {"pass_rewards": "claimed"}),
        )
        f = self.frame("d")
        self.path("open_pass", "d", "t")
        self.path("complete_pass_task", "t", "m")
        self.path("claim_battle_pass", "m", "c")
        self.path("open_pass_rewards", "c", "l")
        self.path("claim_pass_rewards", "l", "r")
        self.menu.city_fund(f)
        self.assertEqual(self.r["claims"], ["claim_battle_pass", "claim_pass_rewards"])
        self.assertEqual(self.r["battle_pass"], "claimed")
        self.assertEqual(self.r["pass_rewards"], "claimed")
        self.assertFalse(self.r["review"])
        self.assertIsNone(self.r["pending"])
        self.assertFalse(self.frames)
        with self.assertRaises(LaunchError) as error:
            self.menu._route(f, "l", "claim_pass_rewards")
        self.assertEqual(error.exception.code, "REWARD_REPEAT")

    def test_untrained_tasks_cannot_trigger_claim(self):
        self.assertIsNone(
            fund_action({"battle_pass": "incomplete", "pass_rewards": "unavailable"}, self.r)
        )
        self.assertIn("battle_pass_incomplete", self.r["review"])
        with self.assertRaises(LaunchError):
            fund_action({}, rewards({}))

    def test_receipt_without_postcondition_blocks_restart(self):
        self.pages.update(
            s=("signin", {"signin": "claimable"}), c=("signin", {"signin": "claimed"})
        )
        f = self.frame("s")
        self.path("claim_signin", "s", "c")
        self.frames[2].session_id = "new_window"
        with self.assertRaises(LaunchError):
            self.menu._route(f, "s", "claim_signin")
        self.assertEqual(self.r["pending"], "claim_signin")
        self.assertFalse(self.r["claims"])
        with (
            patch.object(zzz, "STATE", self.root),
            patch.object(zzz.windows, "launch_lock"),
            patch.object(sys, "argv", ["daily", "--execute"]),
            patch.object(zzz, "Manager") as manager,
            patch("builtins.print"),
        ):
            zzz.save(self.status)
            self.assertEqual(zzz.main(), 1)
            manager.assert_not_called()

    @skipUnless(find_spec("cv2"), "capture environment")
    def test_zzz_host_keeps_two_frame_daily_path_without_event_labels(self):
        from apps.zzz.agent import Policy
        from visual_processing.games.zzz import Reading

        world = Reading("WORLD", 1, {})
        done = Reading("DONE", 1, {"engagement": 400, "rewards_claimed": True})
        model = Mock()
        model.read.side_effect = [world, world, done, done]
        policy = Policy(
            {
                "WORLD": {
                    "intent": "open_daily",
                    "operation": "f2",
                    "point": None,
                    "next": ["DONE"],
                },
                "DONE": {
                    "intent": "verified",
                    "operation": "finish",
                    "point": None,
                    "next": [],
                },
            }
        )
        self.status["actions"] = []
        frames = [self.frame(x) for x in ("w", "w", "d", "d")]
        with (
            patch.object(zzz, "FrameCapture") as capture,
            patch.object(zzz, "InputController") as controller,
            patch.object(zzz, "MenuRewards", return_value=self.menu),
            patch.object(zzz, "save"),
            patch("builtins.print"),
        ):
            capture.return_value.__enter__.return_value.read.side_effect = frames
            ctrl = controller.return_value.__enter__.return_value
            ctrl.perform.return_value = Obj(
                state="SENT",
                session_id="test",
                frame_id=2,
                completed_ns=frames[1].ready_ns + 10,
            )
            zzz.run(None, self.window, model, policy, "3.4.0", self.status, None)
            ctrl.perform.assert_called_once()
        self.assertTrue(self.status["daily_verified"])
        self.assertEqual(self.status["actions"][0]["result"], "DONE")
        self.assertEqual(
            self.r["review"],
            ["needs_calibration_open_signin", "needs_calibration_open_pass"],
        )

    def test_honor_monitor(self):
        task = DailyRoute(STRATEGY, build_first=True, now=lambda: NOW)
        task.phase = "missions"
        data = task.snapshot
        data.update(
            daily=daily(),
            run_id="offline",
            selection={"account": "demo", "source": "manual", "reason": "test"},
        )
        report = rewards(data)
        report["signin"] = "claimed"
        for scene, facts, button, intent in [
            ("NAMELESS_HONOR", honor("任务", True, 100), "claim_all", "CLAIM_HONOR"),
            (
                "NAMELESS_HONOR",
                honor("任务", False, 450),
                "rewards_tab",
                "OPEN_REWARDS",
            ),
            ("NAMELESS_HONOR", honor("奖励", True, 450), "claim_all", "CLAIM_HONOR"),
            ("REWARDS", {}, "dismiss", "CLOSE_HONOR_REWARD"),
            ("NAMELESS_HONOR", honor("奖励", False, 450), "", "COMPLETE"),
        ]:
            self.assertEqual(task.step(obs(scene, facts, button)).intent, intent)
        self.assertEqual(report["mission_xp"], 350)
        self.assertEqual(report["claims"], ["claim_battle_pass", "claim_pass_rewards"])
        publish(data, "COMPLETE", "done", self.root)
        days = load(self.root / "history.json")
        self.assertTrue(skip_today(days, task.day, "demo"))
        self.assertIn("经验 +350", " ".join(history_lines(days[task.day.isoformat()])))
        self.assertIn("活动签到 已领", " ".join(daily_lines(data)))

    def test_honor_no_popup_no_success(self):
        task = DailyRoute(STRATEGY, build_first=True, now=lambda: NOW)
        task.phase = "rewards"
        r = rewards(task.snapshot)
        task.step(obs("NAMELESS_HONOR", honor("奖励", True), "claim_all"))
        self.assertEqual(task.step(obs("NAMELESS_HONOR", honor("奖励"))).intent, "REVIEW")
        self.assertFalse(r["claims"])
        self.assertEqual(r["pending"], "claim_pass_rewards")
