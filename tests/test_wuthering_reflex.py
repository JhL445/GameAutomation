"""Slot transitions never authorize a payment, a retry or a different roster."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock

from apps.combo_library import ASH_TEAM, Unavailable, select
from apps.field_match import choose, ready
from apps.wuthering.controller import recovered_during_payment
from apps.wuthering.reflex import activation, combat_view, rotation_step


class AshReplay(TestCase):
    def setUp(self):
        self.model = Mock(game="wuthering", version="3.8.0")
        self.combo = choose(self.model, "DOMAIN", ASH_TEAM, mode="main")

    def test_open_on_confirmed_main_only(self):
        self.model.party.return_value = ASH_TEAM
        for scene, slot in (("START", 2), ("START", None), ("FIGHT", 1), ("START", 3)):
            self.model.read.return_value = scene, slot
            self.assertFalse(ready(self.model, None, self.combo))
        self.model.read.return_value = "START", 1
        self.assertTrue(ready(self.model, None, self.combo))
        self.model.party.return_value = ASH_TEAM[::-1]
        self.assertFalse(ready(self.model, None, self.combo))
        with self.assertRaises(Unavailable):
            select(replace(self.combo.battle, slots=ASH_TEAM[::-1]))

    def test_activation_corrects_wrong_slot_and_never_repeats_interact(self):
        self.model.party.return_value = ASH_TEAM
        self.model.read.return_value = "START", 2
        self.assertEqual(activation(self.model, None, self.combo, 0), ("START", "field_1"))
        self.assertIsNone(activation(self.model, None, self.combo, 2))
        self.model.read.return_value = "START", 1
        self.assertEqual(activation(self.model, None, self.combo, 2), ("START", "field_interact"))
        self.assertIsNone(activation(self.model, None, self.combo, 3, interacted=True))
        self.model.read.return_value = "FIGHT", 3
        self.assertEqual(
            activation(self.model, None, self.combo, 3, interacted=True), ("FIGHT", None)
        )
        self.model.party.return_value = ASH_TEAM[::-1]
        self.model.read.return_value = "START", 2
        self.assertIsNone(activation(self.model, None, self.combo, 0))

    def test_occluded_slot_requires_all_combat_anchors(self):
        self.model.read.return_value = None, None
        for missing in ("CLOCK", "FIGHT", "HUD", None):
            self.model.match.side_effect = lambda im, key, threshold, absent=missing: key != absent
            scene, _ = combat_view(self.model, None)
            self.assertEqual(scene, None if missing else "COMBAT_HUD")
        self.model.read.return_value = "CLEAR", None
        self.assertEqual(combat_view(self.model, None), ("CLEAR", None))

    def test_any_slot_can_rejoin_instead_of_waiting(self):
        for cursor in range(len(self.combo.steps)):
            for slot in (1, 2, 3):
                i, op, delay = rotation_step(self.combo, slot, cursor)
                self.assertEqual(self.combo.steps[i], ("FIGHT", slot, op, delay))
                if cursor != i:
                    self.assertIn(op, {"field_skill", "field_heavy", "field_attack"})
            for unknown in (0, 4, None):
                self.assertIsNone(rotation_step(self.combo, unknown, cursor))

    def test_recovery_requires_matching_task_progress(self):
        self.assertTrue(recovered_during_payment(225, 146, 80, 180, 100))
        for bad in (
            (225, 146, 80, 180, 99),
            (225, 146, 80, None, 100),
            (225, 147, 80, 180, 100),
            (66, 27, 40, 20, 0),
        ):
            self.assertFalse(recovered_during_payment(*bad))
