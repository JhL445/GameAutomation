"""Rehearsal has no live controls, external services or private fixture dependency."""

import unittest
from types import SimpleNamespace

import numpy as np

from apps.combo_library import resource_combo
from apps.silverpalace.combat import Reflex, seek
from apps.silverpalace.daily import Budget, Daily
from visual_processing.games.silverpalace import interpret
from visual_processing.games.silverpalace_hud import ratio, thermal


def hud(heat=1, heavy=False, burst=False, ready=False):
    return {
        "heat": heat,
        "kit": "heat_swords",
        "heavy": heavy,
        "ultimate": burst,
        "q_ready": ready,
    }


class ComboTest(unittest.TestCase):
    def test_only_for_heat_hud(self):
        self.assertFalse(resource_combo("silverpalace", "heat_swords").approved)
        self.assertIsNone(resource_combo("silverpalace", "other"))
        self.assertIsNone(resource_combo("nte", "heat_swords"))
        self.assertEqual(Reflex().step(0, {}), "locate_hud")

    def test_drain_build_burst_and_reset(self):
        c = Reflex()
        self.assertEqual(c.step(0, hud()), "approach_target")
        self.assertEqual(c.step(1, hud(ready=True)), "hold_e")
        self.assertEqual(c.step(1.4, hud(0.05)), "release_e")
        self.assertEqual(c.step(1.6, hud(0.3)), "tap_left")
        self.assertEqual(c.step(1.9, hud()), "tap_left")
        self.assertEqual(c.step(2.4, hud()), "tap_left")
        self.assertEqual(c.step(2.7, hud()), "hold_e")
        self.assertEqual(c.step(3, hud(0.05)), "release_e")
        self.assertEqual(c.step(3.3, hud(0.1, ready=True)), "tap_q")
        self.assertEqual(c.step(3.6, hud(0.1, ready=True)), "verify_q")
        self.assertEqual(c.step(4, hud(1, True, True)), "tap_left")
        self.assertEqual(c.step(4.3, hud(1, True, True)), "hold_left")
        self.assertEqual(c.step(4.6, hud(1, False, True)), "sustain_left")
        self.assertEqual(c.step(5.2, hud(1, False, True)), "sustain_left")
        self.assertEqual(c.step(5.8, hud(1, False, True)), "sustain_left")
        self.assertEqual(c.step(6.1, hud(1, False, True)), "release_left")
        self.assertEqual(c.step(6.4, hud(1, False, True)), "tap_left")
        self.assertEqual(c.step(6.7, hud(1, True, True)), "tap_left")
        self.assertEqual(c.step(7, hud(1, True, True)), "hold_left")
        self.assertEqual(c.step(7.3, hud()), "release_left")
        self.assertFalse(c.ult)
        self.assertEqual(c.casts, 0)

    def test_lost_hud_releases_and_heat_is_separate_from_health(self):
        c = Reflex()
        c.step(0, hud())
        c.step(1, hud())
        self.assertEqual(c.step(1.6, {}), "release_e")
        im = np.zeros((1080, 1920, 3), dtype=np.uint8)
        im[1003:1012, :] = 255
        self.assertEqual(thermal(im), 0)
        im[975:982, 848:983] = (66, 183, 241)
        self.assertAlmostEqual(thermal(im), 0.5)

    def test_no_blind_interaction(self):
        self.assertEqual(seek("SEEK", {}), "scan_reward")
        self.assertEqual(seek("SEEK", {"marker_x": 714}), "turn_left")
        self.assertEqual(seek("SEEK", {"marker_x": 1203}), "turn_right")
        self.assertEqual(seek("SEEK", {"marker_x": 982}), "approach_reward")
        self.assertEqual(seek("PICKUP", {}), "interact_reward")


class DailyTest(unittest.TestCase):
    def setUp(self):
        self.t = 0
        self.la = Daily(Budget(180))

    def step(self, s, n=1, **f):
        for _ in range(n):
            self.t += 0.25
            result = self.la.observe(self.t, s, f)
        return result["intent"]

    def test_overflow_is_allowed_but_needs_ticks(self):
        page, facts, _, issues = interpret(
            [
                SimpleNamespace(text=s, box_client=(0, 0, 10, 10))
                for s in ("城中漫游", "足迹130/100")
            ]
        )
        self.assertFalse(issues)
        self.assertEqual(facts["steps"]["value"], 130)
        self.step("WORLD", 2)
        self.step(page, 2, **facts)
        self.assertEqual(self.la.sm.current, "rewards")
        self.step(page, 2, **facts, checked=[20, 40, 60, 80, 100], tasks=[{"claim": True}])
        self.assertEqual(self.la.sm.current, "pass")
        self.step("RECEIPT", 3)
        self.assertEqual(self.la.sm.current, "pass")
        self.step("PASS", 3, daily_ticks=4)
        self.step("PASS_REWARDS", 2)
        self.step("RECEIPT", 2)
        self.assertEqual(self.la.sm.current, "end")
        with self.assertRaises(ValueError):
            self.la.observe(self.t, "WORLD", {})

    def test_budget_and_observed_progress(self):
        self.assertEqual(Budget().rounds(150, 30, 240), 0)
        self.assertEqual(Budget(180).rounds(150, 30, 240), 3)
        self.assertEqual(Budget(180).rounds(90, 30, 120), 2)
        self.assertEqual(Budget(180).rounds(150, 30, 50), 0)
        self.assertIsNone(ratio("99/65"))
        self.assertEqual(ratio("进度60/150")["value"], 60)

    def _enter(self, rounds=2):
        self.step("WORLD", 2)
        self.step(
            "DAILY",
            2,
            steps={"value": 20},
            checked=[20],
            tasks=[
                {
                    "name": "累计消耗150点精力",
                    "progress": {"value": 60, "limit": 150},
                    "claim": False,
                }
            ],
        )
        self.step("TRIALS", 2, target_label="测试", gear=True, vitality={"value": 140})
        self.step("STAGE", base_cost=30, stage="其他关卡")
        self.assertEqual(self.la.farm["rounds"], rounds)
        self.step("FIGHT", **hud())
        self.step("SEEK", marker_x=991)

    def test_recorded_actions_beyond_budget_do_not_count(self):
        self.la = Daily(Budget(60))
        self._enter(1)
        self.step("PICKUP")
        self.step("PAY", 2, costs=[30, 60], multiplier=2, vitality={"value": 140})
        self.assertEqual(self.step("SETTLEMENT", 2, again=True, double=True), "leave_trial")
        self.step("FIGHT", 2, **hud())
        self.assertIn("trace_diverged", self.la.notices)
        self.assertEqual(
            self.step("DAILY", 2, steps={"value": 130}, checked=[20, 40, 60, 80, 100]),
            "stop_scoring",
        )
        self.assertNotIn("all_tiers", self.la.flags)

    def test_prompt_gap_is_not_an_inferred_f(self):
        self.la = Daily(Budget(180), allow_resync=False)
        self._enter()
        self.step("PAY", 3, costs=[30, 60], multiplier=2, vitality={"value": 140})
        self.assertEqual(self.la.sm.current, "seek")
        self.assertIn("prompt_not_observed_1", self.la.notices)
        self.assertFalse(self.la.ledger)

    def test_price_receipt_and_repeat(self):
        self._enter()
        self.assertEqual(self.step("PICKUP"), "interact_reward")
        pay = {"costs": [30, 60], "vitality": {"value": 140}}
        self.assertEqual(self.step("PAY", multiplier=1, **pay), "select_multiplier")
        self.assertEqual(self.step("PAY", multiplier=2, **pay), "recheck_multiplier")
        self.assertEqual(self.step("PAY", multiplier=None, **pay), "recheck_multiplier")
        self.assertEqual(self.step("PAY", 2, multiplier=2, **pay), "confirm_reward")
        self.assertEqual(self.step("PAY", multiplier=2, **pay), "wait_receipt")
        self.step("SETTLEMENT", 2, again=True, double=False)
        self.assertFalse(self.la.ledger)
        self.assertEqual(self.step("SETTLEMENT", again=True, double=True), "repeat")
        self.step("SETTLEMENT", 3, again=True, double=True)
        self.assertEqual(len(self.la.ledger), 1)
        self.step("FIGHT", **hud())
        self.step("SEEK", marker_x=980)
        self.step("PICKUP")
        self.step("PAY", 3, multiplier=2, **pay)
        self.assertIn("balance_or_price", self.la.notices)
        self.assertFalse(self.la.closed)
