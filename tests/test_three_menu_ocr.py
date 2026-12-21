"""Offline checks for the three game-specific L3 menu readers."""

from types import SimpleNamespace as Obj
from unittest import TestCase, skipIf
from unittest.mock import Mock

from tests.test_menu_ocr import Lines
from tests.test_visual_control import cv2


@skipIf(cv2 is None, "needs capture dependencies")
class MenuRules(TestCase):
    def test_incomplete_disc_title_needs_consensus_on_slot_and_stat(self):
        from visual_processing.games.zzz_disc_stats import recover_title

        data = {
            "disc.title.150": "星之碑[5]",
            "disc.title.180": "星之碑[5]",
            "disc.main.150": "攻击力7.5%",
            "disc.main.180": "攻击力7.5%",
        }
        self.assertEqual(recover_title(Lines(data), "星之碑[引", "atk%"), 5)
        for field, value in (
            ("title.180", "星之碑[6]"),
            ("title.150", "赤翼夜曲[5]"),
            ("main.150", "攻击力7.6%"),
            ("main.180", "生命值7.5%"),
        ):
            lines = Lines({**data, "disc." + field: value})
            self.assertIsNone(recover_title(lines, "星之碑[引", "atk%"))

    def test_zero_requires_two_counters_and_a_real_gift_row(self):
        import numpy as np
        from visual_processing.games.genshin_menu import handbook

        data = {
            "daily.commissions": "每日委托奖励",
            "daily.done": "14",
            "daily.done.151": "0/4",
            "daily.done.173": "0/4",
            "daily.resin": "原粹树脂消耗",
            "daily.spent": "0/120",
            "daily.bonus": "领取奖励",
            "daily.gifts": "历练点阶段奖励",
        }
        lines = Lines(data)
        lines.image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        out = Obj(facts={}, issues=[])
        handbook(lines, out)
        self.assertEqual(out.facts["commission_rewards"], 0)
        self.assertNotIn("claimable", out.facts)
        data["daily.done.173"] = "4/4"
        out = Obj(facts={}, issues=[])
        handbook(lines, out)
        self.assertNotIn("commission_rewards", out.facts)

    def test_no_login_without_local_genshin_anchors(self):
        from visual_processing.games.genshin_menu import login

        lines = Lines({"entry": "点击进入"})
        self.assertIsNone(login(lines, None))

    def test_fund_price_and_bad_xp_do_not_enable_claim(self):
        from visual_processing.games.zzz_menu import fund

        data = {
            "fund.level": "28",
            "fund.xp": "400/10000",
            "fund.week": "10001/10000",
            "fund.right": "计划升级",
        }
        self.assertEqual(fund(Lines(data)), {"pass_level": 28})
        data["fund.left"] = "全部领取"
        self.assertEqual(fund(Lines(data))["claim_prompt"], "全部领取")
        data["fund.right"] = "全部领取"
        self.assertNotIn("claim_prompt", fund(Lines(data)))

    def test_handbook_fractions_need_labels_and_valid_denominators(self):
        from visual_processing.games.genshin_menu import handbook

        out = Obj(facts={}, issues=[])
        data = {
            "daily.commissions": "每日委托奖励",
            "daily.done": "414",
            "daily.resin": "原粹树脂消耗",
            "daily.spent": "120/200",
        }
        handbook(Lines(data), out)
        self.assertEqual(out.facts, {})
        out.facts.update(commission_rewards=4, complete=True, claimable=False)
        data.update({"daily.done": "3/4", "daily.spent": "120/120"})
        handbook(Lines(data), out)
        self.assertEqual(out.issues, ["conflicting_anchors"])
        self.assertEqual(
            out.facts,
            {
                "commission_counter": "3/4",
                "resin_progress": 120,
                "resin_counter": "120/120",
            },
        )

    def test_blessing_and_receipt_require_two_anchors(self):
        from visual_processing.games.genshin_menu import blessing
        from visual_processing.games.nte_menu import free_prompt

        data = {"blessing.prompt": "点击领取今日空月祝福奖励"}
        self.assertIsNone(blessing(Lines(data)))
        data["blessing.duration"] = "剩余25天"
        self.assertEqual(blessing(Lines(data))["duration"], "剩余25天")
        reward = Lines({"reward.close": "点击空白区域关闭"})
        self.assertIsNone(free_prompt(reward, "GIFT_RECEIPT"))
        reward.entries["reward.title"] = "获得物品"
        self.assertIsNone(free_prompt(reward, "PAY"))
        self.assertEqual(free_prompt(reward, "GIFT_RECEIPT"), "点击空白区域关闭")

    def test_pass_text_without_calibration_is_review_only(self):
        from visual_processing.games.genshin_menu import pass_candidate

        out = Obj(facts={}, issues=[])
        lines = Mock()
        lines.candidates.return_value = ["购买", "一键领取"]
        lines.centered.return_value = ["纪行"]
        pass_candidate(lines, out)
        self.assertFalse(out.facts)
        lines.candidates.assert_not_called()
        lines.centered.return_value = ["纪行任务"]
        pass_candidate(lines, out)
        self.assertEqual(out.issues, ["unverified_pass_layout"])
        self.assertEqual(out.facts, {"pass_tab": "纪行任务", "pass_prompt": "一键领取"})

    def test_nte_max_does_not_hide_tasks(self):
        from visual_processing.games.nte_menu import pass_panel

        data = {
            "pass.level": "80",
            "pass.xp": "1000/1000",
            "pass.tab": "每日任务",
            "pass.claim": "全部领取",
        }
        self.assertNotIn("pass_max", pass_panel(Lines(data)))
        data["pass.cap"] = "MAX"
        facts = pass_panel(Lines(data))
        self.assertTrue(facts["pass_max"])
        self.assertEqual(facts["claim_prompt"], "全部领取")

    def test_inconsistent_signin_order_blocks_claim(self):
        from visual_processing.games.nte_menu import sign_in

        entries = {"event.title": "环期赠礼", "event.caption": "签到领取奖励"}
        entries.update({f"event.day{i}": "未解锁" for i in range(1, 8)})
        entries["event.day3"] = "可领取"
        self.assertEqual(sign_in(Lines(entries)), {"signin_conflict": True})
        entries["event.day1"] = "可领取"
        self.assertEqual(sign_in(Lines(entries)), {"signin_conflict": True})

    def test_contradictory_activity_does_not_release_boxes(self):
        from visual_processing.games.nte_menu import daily

        out = Obj(scene="DAILY_DONE", facts={"boxes": 5, "activity": 100}, issues=[])
        daily(Lines({"daily.activity": "20"}), out)
        self.assertEqual(out.facts, {})
        self.assertIn("conflicting_anchors", out.issues)
