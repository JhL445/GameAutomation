"""Regression and negative controls independent of private recordings."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.field_policy import select
from apps.wuthering import strategy
from apps.wuthering.controller import repeat_candidate
from apps.zzz.build import SUNBRINGER
from apps.zzz.submachines import LocalAgent, Patrol, stable
from apps.zzz.supervision import RouteWatch
from scripts.simulate_field import fixture
from tests.test_zzz_ia import obs, propose, receipt
from visual_processing.games.zzz_menu import login_text, training_link


def rules():
    return {
        "ENTRY": {
            "intent": "enter",
            "operation": "click_element",
            "point": [960, 890],
            "next": ["READY"],
        },
        "READY": {
            "intent": "enter_world",
            "operation": "click_element",
            "point": [960, 888],
            "next": ["WORLD"],
        },
        "DAILY_200": {
            "intent": "go_lottery",
            "operation": "click_element",
            "point": [966, 870],
            "next": ["BOX_COUNTER"],
        },
        "BOX_COUNTER": {
            "intent": "talk_box",
            "operation": "interact",
            "point": None,
            "next": ["FREE_BOX"],
        },
    }


class Login(TestCase):
    def setUp(self):
        with patch("apps.zzz.submachines.policy", return_value={"rules": rules()}):
            self.agent = LocalAgent(None)

    def test_class_and_central_text_both_required(self):
        lines = Mock()
        for raw in ("点击切换账号", "点击购买", "点击领取", "点击"):
            lines.line.return_value = raw
            self.assertIsNone(login_text(lines))
        lines.line.return_value = "点击 开始 游戏"
        self.assertEqual(login_text(lines), "点击进入游戏")
        self.assertFalse(stable(obs("ENTRY", 1), obs("ENTRY", 2), "daily"))
        self.assertFalse(
            stable(
                obs("ENTRY", 1, login_prompt="点击登录"),
                obs("ENTRY", 2, login_prompt="点击进入游戏"),
                "daily",
            )
        )

    def test_same_hint_two_retries_then_review_no_spinning(self):
        a = self.agent
        for n in (1, 34, 67, 100):
            first = obs("ENTRY", n, login_prompt="点击登录")
            second = obs("ENTRY", n + 1, login_prompt="点击登录")
            self.assertIsNone(propose(a, first))
            p = propose(a, second)
            if n == 100:
                self.assertIsNone(p)
                self.assertEqual(a.controller.feedback["decision"], "exhausted")
            else:
                self.assertEqual(p.intent, "enter")
                a.confirm(receipt(second))
        self.assertEqual(a.controller.login_retry.retries, 2)

    def test_changed_prompt_does_not_wait_for_same_text_backoff(self):
        a = self.agent
        for i, (scene, hint, intent) in enumerate(
            [
                ("ENTRY", "点击登录", "enter"),
                ("ENTRY", "点击进入游戏", "enter"),
                ("READY", "点击进入游戏", "enter_world"),
            ]
        ):
            self.assertIsNone(propose(a, obs(scene, i * 2 + 1, login_prompt=hint)))
            second = obs(scene, i * 2 + 2, login_prompt=hint)
            self.assertEqual(propose(a, second).intent, intent)
            a.confirm(receipt(second))
        self.assertTrue(a.controller.agent.accepts("WORLD"))

    def test_local_anchor_wins_only_on_matching_enter_text(self):
        watch = RouteWatch.__new__(RouteWatch)
        watch.agent, watch.preflight = self.agent, True
        watch.window = SimpleNamespace(agrees=lambda scene: scene == "READY")
        self.assertTrue(watch.agrees(obs("ENTRY", login_prompt="点击进入游戏")))
        self.assertFalse(watch.agrees(obs("ENTRY", login_prompt="点击登录")))
        watch.preflight = False
        self.assertFalse(watch.agrees(obs("ENTRY", login_prompt="点击进入游戏")))

    def test_shortcut_requires_confirmed_fresh_travel_and_f(self):
        c = self.agent.controller
        screen = obs("WORLD", 43, interact_ready=True)
        c.resolve_shortcut(screen)
        self.assertEqual(screen.scene, "WORLD")
        travel = obs("DAILY_200", 1, engagement=200)
        c.sent(travel, c.propose(travel), 100_000_000)
        for other in (
            obs("WORLD", 2, interact_ready=True),
            obs("WORLD", 42),
            obs("WORLD", 1300, interact_ready=True),
            obs("LOADING", 45, interact_ready=True),
        ):
            c.resolve_shortcut(other)
            self.assertNotEqual(other.scene, "BOX_COUNTER")
        c.resolve_shortcut(screen)
        self.assertEqual(screen.facts["source_scene"], "WORLD")
        self.assertEqual(c.propose(screen).operation, "interact")


class Training(TestCase):
    def test_target_link_only_after_stalled_disc_list(self):
        patrol = Patrol(60)
        patrol.phase = "TRAINING"
        screen = obs(
            "DISC_TRAINING",
            1,
            training={"target": SUNBRINGER.target, "stage": SUNBRINGER.stage},
        )
        patrol.sent(screen, patrol.propose(screen), 100_000_000)
        link = {"kind": "disc", "stage": SUNBRINGER.stage, "cost": 60}
        screen.facts.update(training_link=link)
        self.assertIsNone(patrol.propose(screen))
        for change in [{"kind": "material"}, {"cost": 40}, {"stage": "other"}]:
            other = obs(
                "DISC_TRAINING",
                70,
                training=screen.facts["training"],
                training_link={**link, **change},
            )
            self.assertIsNone(patrol.propose(other))
        late = obs("DISC_TRAINING", 70, **screen.facts)
        p = patrol.propose(late)
        self.assertEqual(p.intent, "DISC_TARGET_LINK")
        self.assertEqual(p.point, (1476, 652))
        patrol.sent(late, p, late.frame.captured_ns + 1)
        self.assertEqual(patrol.phase, "TRANSFER")
        self.assertIsNone(patrol.propose(late))
        self.assertEqual(patrol.budget, 60)

    def test_target_link_never_selects_auto_combat(self):
        lines = Mock()
        lines.line.side_effect = ["驱动盘", SUNBRINGER.stage, "60", "自动战斗"]
        self.assertIsNone(training_link(lines))
        lines.line.side_effect = ["养成材料", "调查专项", "100", "前往"]
        self.assertEqual(training_link(lines)["kind"], "material")


class Wuthering(TestCase):
    def test_echo_task_moves_between_rows_without_combining_neighbours(self):
        import numpy as np

        from visual_processing.games.wuthering_daily import echo_objective

        im = np.zeros((1080, 1920, 3), dtype=np.uint8)
        im[215:334, 850:1500] = im[497:616, 850:1500] = 220
        lines = Mock()
        lines.line.side_effect = ["烹饪", "获得任意1个声骸", "0/1", "+20"]
        self.assertEqual(echo_objective(im, lines), 497)
        lines.line.side_effect = ["获得任意1个声骸", "1/1", "烹饪"]
        self.assertIsNone(echo_objective(im, lines))

    def test_preference_requires_approved_available_price(self):
        data = fixture("wuthering", "history")
        ctx = dict(data["ctx"], prefer_echo=True)
        ctx["available"] = {strategy.DEFAULT: 40, strategy.FARM: 60}
        history = data["history"]
        self.assertEqual(select(ctx, history=history).stage, strategy.FARM)
        ctx["available"][strategy.FARM] = 80
        self.assertEqual(select(ctx, history=history).source, "history")
        self.assertEqual(select(ctx, history=history).stage, strategy.DEFAULT)

    def test_unproven_rechallenge_never_counts_a_payment(self):
        args = {
            "paid_from": 200,
            "cost": 80,
            "budget": 160,
            "remaining": 100,
            "readings": [120, 120],
        }
        self.assertEqual(repeat_candidate(**args), "rechallenge")
        for field in (
            {"readings": [120, 121]},
            {"readings": [121, 121]},
            {"readings": None},
            {"remaining": None},
            {"cost": True},
        ):
            self.assertEqual(repeat_candidate(**{**args, **field}), "verify")
        for field in ({"remaining": 80}, {"budget": 119}):
            self.assertEqual(repeat_candidate(**{**args, **field}), "return_daily")
