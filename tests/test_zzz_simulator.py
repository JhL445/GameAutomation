from dataclasses import asdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from apps.zzz.simulator import Policy, ROTATION, CLEANUP
from apps.zzz.build import SUNBRINGER
from apps.zzz.strategy import EXPERIENCE, history_rows, record_run, resolve
from visual_processing.games.zzz_simulator import ultimate_ready, sufficient

try:
    import numpy as np
except ImportError:
    np = None


class StrategyTest(unittest.TestCase):
    def setUp(self):
        self.context = dict(
            account="a",
            day=date(2026, 12, 15),
            target="挽昼",
            version="3.4.0",
            farm=True,
            budget=100,
            available=(SUNBRINGER, EXPERIENCE),
        )
        self.record = dict(
            day="2026-12-08",
            account="a",
            target="挽昼",
            version="3.4.0",
            stage=SUNBRINGER.stage,
            cost=60,
            leader="蕾米埃尔",
            settled=True,
            pending=False,
            mode="production",
        )

    def test_budget_and_daily(self):
        for change in (
            dict(farm=False),
            dict(version="3.5.0"),
            dict(budget=99),
            dict(available=(SUNBRINGER,)),
            dict(budget=True),
        ):
            self.assertIsNone(resolve(**(self.context | change)))

    def test_no_plan(self):
        self.assertEqual(resolve(**self.context).plan, EXPERIENCE)
        self.assertEqual(resolve(**self.context, history=[self.record]).plan, SUNBRINGER)
        self.assertEqual(
            resolve(**self.context, history=[self.record], external=EXPERIENCE).source, "external"
        )
        self.assertIsNone(resolve(**(self.context | dict(target="新目标")), external=SUNBRINGER))

    def test_exclude_trials_and_failed_results(self):
        for change in (
            dict(day="2026-12-07"),
            dict(day="2026-12-16"),
            dict(day="bad"),
            dict(mode="experiment"),
            dict(target="new"),
            dict(account="b"),
            dict(pending=True),
            dict(settled=False),
            dict(version="other"),
            dict(leader="other"),
            dict(cost=20),
        ):
            self.assertEqual(
                resolve(**self.context, history=[self.record | change]).source, "default_material"
            )

    def test_persistence(self):
        report = dict(
            selection=dict(plan=asdict(EXPERIENCE), source="default_material"),
            settled=True,
            returned=True,
            rewards={"资深调查员记录": 15},
            version="3.4.0",
        )
        with TemporaryDirectory() as d:
            dest = Path(d)
            record_run(dest, self.context, report)
            record_run(dest, self.context, report | dict(stop="failed"), mode="production")
            self.assertEqual(
                resolve(**self.context, history=history_rows(dest)).source, "default_material"
            )
            record_run(dest, self.context, report, mode="production")
            self.assertEqual(resolve(**self.context, history=history_rows(dest)).source, "history")


class CombatTest(unittest.TestCase):
    def policy(self, rotation=False):
        p = Policy(
            {
                "EXP_4": ["click_element", [1700, 1018, 1708, 1026]],
                "YIXUAN_TEAM": ["click_element", [1716, 1026, 1724, 1034]],
                "YIXUAN": ["zzz_hold_attack", None],
                "MATERIAL_CLEAR": ["click_element", [1684, 1022, 1692, 1030]],
            },
            ["zzz_ultimate", "zzz_hold_dodge"],
            rotation=rotation,
        )
        self.assertIsNone(p.combat(True))
        p.advance("EXP_4")
        p.advance("YIXUAN_TEAM")
        self.assertIsNone(p.decide("MATERIAL_CLEAR"))
        return p

    def test_correct_sequence_and_no_retry(self):
        p = self.policy()
        self.assertIsNone(p.combat(None))
        self.assertEqual(p.combat(True)[0], "zzz_ultimate")
        p.advance("YIXUAN", "zzz_ultimate")
        self.assertIsNone(p.combat(True))
        self.assertEqual(p.combat(False)[0], "zzz_hold_dodge")
        p.advance("YIXUAN", "zzz_hold_dodge")
        self.assertEqual(p.combat(False)[0], "zzz_hold_attack")
        p.advance("MATERIAL_CLEAR")
        self.assertIsNone(p.combat(True))
        self.assertIsNone(p.decide("EXP_4"))

    def test_fallback_and_cap(self):
        p = self.policy()
        for i in range(12):
            self.assertEqual(p.combat(False)[0], "zzz_hold_attack")
            p.advance("YIXUAN", "zzz_hold_attack")
        self.assertIsNone(p.combat(False))
        self.assertTrue(p.decide("MATERIAL_CLEAR"))

    def test_party_roles_and_budget(self):
        p = self.policy(rotation=True)
        self.assertIsNone(p.next_action("YIXUAN", None))
        for i, (role, key, delay) in enumerate(ROTATION + CLEANUP):
            q = i == 0
            if i == 1:
                self.assertIsNone(p.next_action(role, True))
            for other in {"YIXUAN", "LUCIA", "FUFU", None} - {role}:
                self.assertIsNone(p.next_action(other, q))
            self.assertEqual(p.next_action(role, q), [key, None])
            p.advance(role, key)
            self.assertEqual(p.delay, delay)
        self.assertEqual(p.attacks, 17)
        self.assertIsNone(p.next_action("YIXUAN", False))
        self.assertTrue(p.next_action("MATERIAL_CLEAR", None))

    def test_party_no_q_or_early_end(self):
        p = self.policy(rotation=True)
        self.assertEqual(p.next_action("YIXUAN", False), ["zzz_hold_attack", None])
        p.advance("YIXUAN", "zzz_hold_attack")
        self.assertFalse(p.rotation)
        self.assertEqual(p.limit, 12)
        p = self.policy(rotation=True)
        with self.assertRaises(ValueError):
            p.advance("FUFU", "zzz_special")
        p.advance("YIXUAN", "zzz_ultimate")
        p.advance("MATERIAL_CLEAR", "click_element")
        for label in ("YIXUAN", "FUFU", "LUCIA", "EXP_4", "MATERIAL_CLEAR"):
            self.assertIsNone(p.next_action(label, False))

    def test_rewards_cross_check(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from visual_processing.games.zzz_simulator import read_rewards

        for first, second, valid in (
            ("15 16", "15 16", True),
            ("15 16", "16 15", False),
            ("15 21", "15 21", False),
            ("15 x16", "15 x16", False),
            ("", "15 16", False),
        ):
            with (
                patch("visual_processing.games.zzz_simulator.WindowsOCR") as ocr,
                patch("visual_processing.games.zzz_simulator.Region"),
            ):

                async def read(area, scale, **kwargs):
                    return [SimpleNamespace(text={3: first, 4: second}[scale])]

                ocr.return_value.read = read
                self.assertEqual(bool(read_rewards(None)), valid)

    def test_unreviewed_action(self):
        with self.assertRaises(ValueError):
            Policy({}, ["click_element"])
        p = self.policy()
        p.rules["YIXUAN"] = ["click_element", [1, 2, 3, 4]]
        self.assertIsNone(p.combat(True))

    @unittest.skipIf(np is None, "capture environment")
    def test_power_and_q(self):
        im = np.zeros((1080, 1920, 3), np.uint8)
        self.assertFalse(ultimate_ready(im))
        im[792:860, 1742:1814] = (0, 140, 255)
        self.assertTrue(ultimate_ready(im))
        im[1019:1039, 1504:1546] = (10, 10, 230)
        self.assertFalse(sufficient(im, "EXP_4"))
        im[1019:1039, 1504:1546] = 255
        self.assertTrue(sufficient(im, "EXP_4"))
