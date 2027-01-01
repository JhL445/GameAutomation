"""The published cases must agree with the live lookup and local policy."""

from unittest import TestCase
from unittest.mock import Mock

from apps.combo_library import CATALOG
from examples.teams import case
from visual_processing.games.wuthering import Wuthering
from visual_processing.games.zzz_patrol import PatrolVision


class TeamExamplesTest(TestCase):
    def test_support_and_fourth_line(self):
        sample = case("starrail")
        self.assertEqual(sample["slots"][sample["support_slot"] - 1], sample["target"])
        self.assertEqual(
            sample["synthetic_drops"], {"暴击伤害6.4%": "MARK_LOCK", "效果抵抗4.3%": "MARK_DISCARD"}
        )

    def test_only_approved_routines_are_listed(self):
        rows = [row for game in ("zzz", "genshin", "wuthering") for row in case(game)["routines"]]
        self.assertCountEqual(
            [row["id"] for row in rows],
            [c.id for c in CATALOG if c.approved and c.battle.game != "nte"],
        )

    def test_formation_names_match_detector_output(self):
        # Here the region matches are simulated. Only the label mapping is tested.
        patrol = Mock()
        patrol.matches.return_value = patrol.ready.return_value = True
        wu = Mock()
        wu.match.return_value = True
        zzz = case("zzz")
        entry = next(r for r in zzz["routines"] if r["stage"] == zzz["refine"])
        self.assertEqual(PatrolVision.party(patrol, None), entry["slots"])
        rows = {r["mode"]: r for r in case("wuthering")["routines"]}
        for mode, role in (("standard", "莉莉"), ("main", "心")):
            with self.subTest(mode=mode):
                row = rows[mode]
                self.assertEqual(Wuthering.party(wu, None), row["slots"])
                self.assertEqual(row["slots"][row["opener"] - 1], role)

    def test_suggested_stages_still_require_calibration(self):
        for game in ("genshin", "wuthering"):
            sample = case(game)
            self.assertFalse(sample["has_stage_entry"])
            self.assertNotIn(sample["suggested"], [r["stage"] for r in sample["routines"]])
