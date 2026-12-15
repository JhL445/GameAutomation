from dataclasses import replace
from unittest import TestCase

from apps import combo_data, field_match
from apps.combo_library import CATALOG, HIA_TEAM, ICE_TEAM, Unavailable, select
from apps.field import decision
from apps.wuthering.agent import correction
from apps.zzz.simulator import Policy
from ext_intf import LaunchError
from ext_intf.control import FIELD_COMBAT


class CatalogTests(TestCase):
    def test_only_unique_reviewed_actions(self):
        self.assertEqual(len(CATALOG), len({c.id for c in CATALOG}))
        self.assertEqual(len({c.battle for c in CATALOG}), len(CATALOG))
        for combo in CATALOG:
            self.assertTrue(combo.evidence)
            if not combo.approved:
                with self.assertRaisesRegex(Unavailable, "NEEDS_CALIBRATION"):
                    select(combo.battle)
                continue
            self.assertIs(select(combo.battle), combo)
            for row in combo.steps:
                op, delay = row[-2:]
                if combo.battle.game == "zzz":
                    self.assertIn(
                        op,
                        {
                            "zzz_next",
                            "zzz_hold_attack",
                            "zzz_hold_dodge",
                            "zzz_tap_attack",
                            "zzz_special",
                            "zzz_ultimate",
                        },
                    )
                else:
                    self.assertIn(op, FIELD_COMBAT)
                self.assertTrue(0 <= delay <= 6)

    def test_incompatible_never_falls_back(self):
        for c in CATALOG:
            b = c.battle
            for bad in (
                replace(b, slots=b.slots[::-1]),
                replace(b, version="new"),
                replace(b, stage="other"),
                replace(b, difficulty="unknown"),
                replace(b, opener=b.opener % len(b.slots) + 1),
            ):
                with self.assertRaisesRegex(Unavailable, "NEEDS_CALIBRATION"):
                    select(bad)
            for bad in (replace(b, slots=()), replace(b, slots=(None,)), replace(b, opener=True)):
                with self.assertRaisesRegex(Unavailable, "UNVERIFIED_TEAM_OR_STAGE"):
                    select(bad)

    def test_same_party_different_domain_level(self):
        class Model:
            game = "genshin"
            version = "7.2.0"

        self.assertIs(field_match.choose(Model, "SOLO", ICE_TEAM).steps, combo_data.ICE_I)
        self.assertIs(field_match.choose(Model, "ICE_IV", ICE_TEAM).steps, combo_data.ICE_IV)
        with self.assertRaises(Unavailable):
            field_match.choose(Model, "DOMAIN", ICE_TEAM)

    def test_hia_bind_and_missing_resource(self):
        agent = Policy({"EXP_4": ["click_element", [1716, 1026, 1724, 1034]]}, rotation=True)
        with self.assertRaises(ValueError):
            agent.bind("3.4.0", HIA_TEAM)
        agent.advance("EXP_4")
        with self.assertRaises(Unavailable):
            agent.bind("3.4.0", HIA_TEAM[::-1])
        self.assertIsNone(agent.combo)
        agent.bind("3.4.0", HIA_TEAM)
        agent.phase = "YIXUAN"
        self.assertIsNone(agent.next_action("YIXUAN", None))
        with self.assertRaises(LaunchError):
            agent.next_action("YIXUAN", False)
        self.assertEqual(agent.next_action("YIXUAN", True)[0], "zzz_ultimate")

    def test_recovery_does_not_advance_program(self):
        prev = {"slot": 3, "operation": "field_echo", "completed_ns": 1}
        step = combo_data.ASH_VI[3]

        def read():
            return decision(step, ("ECHO", None), "wuthering", prev, 2_000_000_000, correction)

        self.assertEqual(read(), ("field_echo", True, 0.35))
        prev["correction"] = True
        self.assertIsNone(read())
