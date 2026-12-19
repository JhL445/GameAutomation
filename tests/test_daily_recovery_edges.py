"""Regression cases for the calibrated CN daily supplement and login."""

from unittest import TestCase
from unittest.mock import patch

from apps.field_routine import planned_action
from apps.wuthering import echo_box
from apps.zzz import vision_policy
from tests.test_zzz_ia import obs


class DailyRecoveryEdges(TestCase):
    def test_echo_gap_only_after_four_checked_tiers(self):
        view = {
            "game": "wuthering",
            "scene": "daily",
            "label": "echo_gap",
            "activity": 90,
            "claimed_tiers": 4,
            "claimable": False,
            "task_ready": False,
            "echo_obtained": False,
        }
        self.assertEqual(planned_action("wuthering", view, False), "obtain_echo")
        for wrong in [
            {"activity": 80},
            {"claimed_tiers": 3},
            {"claimable": True},
            {"echo_obtained": True},
            {"task_ready": True},
            {"pending": True},
        ]:
            self.assertNotEqual(
                planned_action("wuthering", {**view, **wrong}, False), "obtain_echo"
            )

    def test_repeat_quantity_can_only_cancel(self):
        with patch.object(echo_box, "single", return_value=True):
            memo = {"before": 10}
            self.assertEqual(echo_box.decide(None, None, "quantity", memo)[0], "obtained")
            memo["used"] = True
            self.assertIsNone(echo_box.decide(None, None, "quantity", memo))
            self.assertEqual(
                echo_box.decide(None, None, "debit", memo),
                ("stock", (288, 391), "cancel_repeat"),
            )

    def test_no_unverified_quantity_or_selection(self):
        with patch.object(echo_box, "for_image") as read:
            for pos, invalid in enumerate(
                ["购买数量", "自选声骸", "使用数目:10", "9", "兑换", "其他"]
            ):
                fields = [
                    "开启数量",
                    "未完型的声骸",
                    "使用数目:1",
                    "10",
                    "确认",
                    "取消",
                ]
                fields[pos] = invalid
                read.return_value.line.side_effect = fields
                self.assertFalse(echo_box.single(None, 10))

    def test_preserve_detail_for_login_pair(self):
        self.assertEqual(
            vision_policy.select(obs("ENTRY", login_prompt="点击登录")),
            vision_policy.DETAIL,
        )
        self.assertEqual(vision_policy.select(obs("WORLD")), vision_policy.STANDARD)

    def test_same_tv_new_prompt_advances_once(self):
        from apps.zzz.submachines import Daily

        actions = {
            "ENTRY": {
                "intent": "enter",
                "operation": "click_element",
                "point": [960, 890],
                "next": ["READY"],
            }
        }
        with patch("apps.zzz.submachines.policy", return_value={"rules": actions}):
            controller = Daily(None)
        login = obs("ENTRY", login_prompt="点击登录")
        enter = obs("ENTRY", login_prompt="点击进入游戏")
        controller.sent(login, controller.propose(login), 1)
        self.assertIsNone(controller.propose(login))
        self.assertTrue(controller.agent.accepts("READY"))
        offer = controller.propose(enter)
        self.assertEqual(offer.intent, "enter")
        controller.sent(enter, offer, 2)
        self.assertIsNone(controller.propose(enter))
        self.assertIsNone(controller.propose(login))
