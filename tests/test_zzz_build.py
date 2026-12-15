import unittest
from dataclasses import replace

from apps.zzz.build import SUNBRINGER, choose, evaluate
from visual_processing.games.zzz_patrol import Disc, PatrolVision

try:
    import numpy as np
except ImportError:
    np = None


class BuildTest(unittest.TestCase):
    disc = Disc("star", 4, "new", "01")

    def test_no_implicit_refarming(self):
        args = ("挽昼", "扈从与私兵", 60, "蕾米埃尔")
        self.assertIsNone(choose(*args, completed=True))
        self.assertEqual(choose(*args, completed=True, refine=True), SUNBRINGER)
        for i, alt in enumerate(("其他", "其他", 59, "仪玄")):
            self.assertIsNone(choose(*args[:i], alt, *args[i + 1 :], completed=True, refine=True))

    def test_material_has_no_marking_even_with_disc_like_data(self):
        self.assertEqual(
            evaluate(replace(SUNBRINGER, kind="material"), replace(self.disc, lines=3)), "skip"
        )

    def test_perfect_disc_depends_on_set(self):
        subs = ["cr", "cd", "def%", "pen"]
        self.assertEqual(evaluate(SUNBRINGER, self.disc, slot=5, main="fire", subs=subs), "lock")
        wing = replace(self.disc, series="wing")
        self.assertEqual(evaluate(SUNBRINGER, wing, slot=5, main="fire", subs=subs), "discard")
        self.assertEqual(
            evaluate(SUNBRINGER, wing, slot=6, main="impact", subs=["cr", "cd", "atk%", "pen"]),
            "lock",
        )
        self.assertEqual(
            evaluate(SUNBRINGER, self.disc, slot=4, main="cr", subs=["def%", "def", "pen", "cd"]),
            "lock",
        )

    def test_three_lines_and_wrong_main(self):
        self.assertEqual(evaluate(SUNBRINGER, replace(self.disc, lines=3)), "discard")
        self.assertEqual(evaluate(SUNBRINGER, self.disc, slot=4, main="def%"), "discard")

    def test_ood_incomplete_or_previously_marked(self):
        for fields in (
            {"mark": "discard"},
            {"mark": "lock"},
            {"series": "future"},
            {"lines": 2},
            {},
        ):
            self.assertEqual(evaluate(SUNBRINGER, replace(self.disc, **fields)), "review")
        for fields in (
            {"slot": 5, "main": "unknown"},
            {"slot": 4, "main": "impact"},
            {"slot": 1, "main": "hp", "subs": ["cr", "cd", "pen", "pen"]},
        ):
            self.assertEqual(evaluate(SUNBRINGER, self.disc, **fields), "review")

    @unittest.skipIf(np is None, "capture interpreter only")
    def test_empty_or_partial_cell_is_not_a_three_line_drop(self):
        im = np.zeros((1080, 1920, 3), np.uint8)
        self.assertIsNone(PatrolVision.count(im))
        for x, y in ((640, 570), (982, 570), (640, 624)):
            im[y : y + 10, x : x + 12] = 255
        self.assertEqual(PatrolVision.count(im), 3)
        im[624, 982] = 255
        self.assertIsNone(PatrolVision.count(im))
        im[624:634, 982:994] = 255
        self.assertEqual(PatrolVision.count(im), 4)
