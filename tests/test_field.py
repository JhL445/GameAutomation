from unittest import TestCase

from apps.genshin import agent as gen
from apps.wuthering import agent as wu
from ext_intf.control import FIELD_COMBAT


class PublicFieldTemplates(TestCase):
    def test_missing_local_anchors_are_not_receipts(self):
        import numpy as np
        from unittest.mock import patch
        from visual_processing.games.wuthering import Wuthering
        from visual_processing.games.genshin import Genshin

        blank = np.zeros((1080, 1920, 3), np.uint8)
        wuwa = Wuthering(client_version="4.0.0")
        for key in ("RESERVE", "DOUBLE", "DOUBLE_MARKS"):
            wuwa.templates.pop(key, None)
            self.assertFalse(wuwa.match(blank, key))
        self.assertFalse(wuwa.match(blank, "GUIDE"))
        with patch.object(wuwa, "match", return_value=True):
            for multiplier in (1, 2):
                self.assertFalse(wuwa.settlement(blank, multiplier))
        genshin = Genshin()
        genshin.templates.pop("LOGIN", None)
        self.assertFalse(genshin.match(blank, "LOGIN"))


class Policies(TestCase):
    def test_no_assumption_from_spending(self):
        s = {"game": "genshin", "resin_progress": 120}
        self.assertEqual(gen.daily_plan(s), "check_rewards")
        self.assertEqual(
            gen.daily_plan(dict(s, complete=True, commission_rewards=4, bonus_claimed=True)),
            "finish",
        )
        self.assertEqual(gen.daily_plan(dict(s, resin_progress=60)), "inspect_points")
        self.assertEqual(
            gen.daily_plan(dict(s, resin_progress=60, long_term_points=2, material_domain="test"))[
                "remaining_resin"
            ],
            60,
        )

    def test_waves(self):
        s = {
            "game": "wuthering",
            "activity": 60,
            "waveplate_task_remaining": 100,
            "waveplates": 85,
            "target": {"name": "莉莉", "gold": [1, 12]},
        }
        self.assertEqual(wu.daily_plan(s)["cost"], 80)
        self.assertEqual(wu.daily_plan(dict(s, waveplates=53))["cost"], 40)
        self.assertEqual(wu.daily_plan(dict(s, waveplates=33)), "inspect_balance")
        self.assertEqual(wu.daily_plan(dict(s, target=None)), "review_target")
        self.assertEqual(wu.daily_plan(dict(s, activity=100)), "check_rewards")
        self.assertEqual(wu.daily_plan(dict(s, waveplate_task_remaining=0)), "inspect_other_tasks")
        self.assertEqual(wu.daily_plan(dict(s, complete=True, claimed_tiers=5)), "finish")
        self.assertEqual(gen.daily_plan(s), "review")

    def test_recover_at_most_once(self):
        last = {"operation": "field_2", "slot": 3}
        for state in [("CLEAR", None), ("FIGHT", 2), (None, 3), ("FIGHT", 1)]:
            self.assertIsNone(wu.correction("wuthering", last, state, 3))
        self.assertIsNone(wu.correction("wuthering", last, ("FIGHT", 3), 1))
        self.assertIsNone(wu.correction("genshin", last, ("FIGHT", 3), 3))
        for op, state in [("field_2", ("FIGHT", 3)), ("field_echo", ("ECHO", None))]:
            last["operation"] = op
            self.assertEqual(wu.correction("wuthering", last, state, 3), op)
            self.assertIsNone(wu.correction("wuthering", dict(last, correction=True), state, 3))

    def test_reviewed_rotations(self):
        for a, slots in ((gen, 4), (wu, 3)):
            expected = a.ROTATION[0][1]
            for scene, role, op, delay in a.ROTATION:
                self.assertEqual((scene, role), ("FIGHT", expected))
                self.assertIn(op, FIELD_COMBAT)
                self.assertIn(role, range(1, slots + 1))
                self.assertTrue(0 < delay < 5)
                if op[-1].isdigit():
                    expected = int(op[-1])
                if a == gen:
                    self.assertNotEqual(op, "field_echo")
