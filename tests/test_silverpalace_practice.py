"""Synthetic observations only. No running window, account or external session."""

import unittest

from apps.silverpalace.practice import POINTS, STAGE, Practice
from ext_intf.control import SP_POINTS


class PracticeTest(unittest.TestCase):
    def setUp(self):
        self.la = Practice({})
        self.t = 0

    def page(self, name, **facts):
        self.t += 2
        first = self.la.decide(self.t, name, facts)
        return first or self.la.decide(self.t + 0.2, name, facts)

    def enter(self):
        self.assertEqual(self.page("LOGIN").name, "login")
        self.t += 4
        self.assertEqual(self.page("WORLD").name, "guide")
        self.page("TRIALS")
        self.assertEqual(self.page("TRIALS", vitality={"value": 80}).name, "gear")
        self.assertEqual(
            self.page(
                "TRIALS",
                vitality={"value": 80},
                gear=True,
                first=STAGE,
                category="行装整顿",
            ).name,
            "wolf",
        )
        self.assertEqual(self.page("MAP", destination=STAGE, button="快速移动").name, "travel")
        self.assertEqual(self.page("CLOCK", gate=310).name, "walk")
        self.assertEqual(self.page("CLOCK", gate=460).name, "gate")
        self.assertEqual(
            self.page("STAGE", stage=STAGE + "·三阶", base_cost=30, button="进入历练").name,
            "enter",
        )
        self.la.decide(self.t + 1, "FIGHT", {})
        self.assertEqual(self.la.phase, "battle")

    def test_approach_is_not_a_receipt(self):
        self.enter()
        self.assertIsNone(self.page("SEEK", marker_x=1210))
        self.assertEqual(self.page("SEEK", marker_x=1205).name, "right")
        self.assertEqual(self.page("SEEK", marker_x=856).name, "trim_left")
        self.assertEqual(self.page("SEEK", marker_x=906, marker_y=255).name, "advance")
        self.assertEqual(self.page("SEEK", marker_x=970, marker_y=165).name, "step")
        self.assertIsNone(self.page("PICKUP", f_visible=False))
        self.assertEqual(self.page("PICKUP", f_visible=True).reason, "reward_prompt_no_interaction")

    def test_residual_is_never_new_combat(self):
        self.la.phase = "arrival"
        self.page("SEEK", marker_x=817)
        self.assertEqual(self.la.phase, "seek")
        self.assertNotIn("gate", self.la.counts)
        self.assertNotIn("enter", self.la.counts)
        self.assertEqual(self.page("PICKUP", f_visible=True).reason, "reward_prompt_no_interaction")

    def test_reward_pages_and_prompt_not_actionable(self):
        self.enter()
        self.assertEqual(self.page("PICKUP", f_visible=True).name, "stop")
        for page in ("PAY", "SETTLEMENT"):
            self.assertEqual(Practice({}).decide(0, page, {}).name, "stop")
        for name in (*POINTS, "gate", "guide"):
            la = Practice({})
            la.entered = True
            self.assertEqual(la.emit(0, name, "test").name, "stop")

    def test_bearing_and_short_occlusion(self):
        self.enter()
        self.page("SEEK", marker_x=1650, marker_y=460)
        self.assertEqual(self.page("SEEK", marker_x=1652, marker_y=462).name, "sweep_right")
        self.page("SEEK", marker_x=998, marker_y=181)
        self.assertEqual(self.page("SEEK", marker_x=998, marker_y=181).name, "step")
        for offset in (1, 1.1, 1.2):
            self.assertIsNone(self.la.decide(self.t + offset, "WORLD", {"close_glow": True}))
        self.assertEqual(self.la.decide(self.t + 1.3, "WORLD", {"close_glow": True}).name, "step")
        self.assertEqual(self.page("PICKUP", f_visible=True).reason, "reward_prompt_no_interaction")

    def test_menus_only(self):
        self.la = Practice({}, menus_only=True)
        self.page("WORLD")
        self.page("TRIALS")
        self.assertIsNone(self.page("TRIALS", vitality={"value": 81}))
        self.assertEqual(self.page("TRIALS", vitality={"value": 81}).name, "tasks")
        self.assertIsNone(self.page("DAILY", steps={"value": 130}, checked=[20, 40, 60, 80, 100]))
        end = self.page("DAILY", steps={"value": 130}, checked=[20, 40, 60, 80, 100])
        self.assertEqual(end.reason, "menus_verified")
        for name in ("enter", "travel", "gate", "hold_e", "gear", "walk"):
            self.assertEqual(Practice({}, menus_only=True).emit(0, name, "test").name, "stop")

    def test_require_matching_stage_and_clock(self):
        self.la.phase = "arrival"
        self.assertIsNone(self.page("WORLD"))
        self.assertIsNone(
            self.page("STAGE", stage=STAGE + "·一阶", base_cost=30, button="进入历练")
        )
        self.assertIsNone(
            self.page("STAGE", stage=STAGE + "·三阶", base_cost=30, button="领取奖励")
        )
        self.assertFalse(self.la.entered)

    def test_control_points_have_no_claim_button(self):
        self.assertEqual(set(POINTS.values()), SP_POINTS)
        self.assertFalse(any(970 <= x <= 1290 and 700 <= y <= 810 for x, y in SP_POINTS))
