"""Offline direction changes and bounded correction at a reward marker."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from apps.genshin.tree_tracking import drift_correction
from apps.nte.battle import SouvenirApproach
from apps.silverpalace.circuit import Circuit
from apps.silverpalace.practice import Practice
from apps.wuthering.controller import ChestTracker
from ext_intf import LaunchError
from ext_intf.control import Command, InputController
from scripts.silverpalace_practice import KEYS
from tests.test_observation import sample


def marker(x=963, y=185):
    return {"marker_x": x, "marker_y": y}


class BeaconTests(TestCase):
    def approach(self, daily=False, send=True):
        agent = Circuit({}, 60) if daily else Practice({})
        agent.change(0, "seek")
        agent.battled = True
        if daily:
            agent.armed = True
            agent.planned = 1
        for t in (0.1, 0.2):
            self.assertIsNone(agent.decide(t, "SEEK", marker()))
        self.assertEqual(agent.decide(0.3, "SEEK", marker()).name, "step")
        if send:
            agent.motion_sent("step", 0.8)
        return agent

    def test_first_sighting_or_unconfirmed_walk_only_turns(self):
        for t, la in ((1.4, self.approach(send=False)), (5, self.approach())):
            self.assertIsNone(la.decide(t, "SEEK", marker(1010, 823)))
            self.assertEqual(la.decide(t + 0.15, "SEEK", marker(1030, 820)).name, "sweep_right")

    def test_recent_front_to_back_one_reverse_then_turn(self):
        for daily in (True, False):
            la = self.approach(daily)
            self.assertIsNone(la.decide(1.35, "SEEK", marker(1010, 823)))
            move = la.decide(1.50, "SEEK", marker(1030, 820))
            self.assertEqual(move.name, "backstep")
            la.motion_sent(move.name, 1.9)
            self.assertIsNone(la.decide(2.02, "SEEK", marker(1030, 820)))
            self.assertIsNone(la.decide(2.55, "SEEK", marker(1030, 820)))
            self.assertEqual(la.decide(2.75, "SEEK", marker(1030, 820)).name, "sweep_right")
            self.assertEqual(la.counts["backstep"], 1)

    def test_key_during_coast_is_not_stationary_evidence(self):
        la = self.approach(daily=True)
        for t in (0.96, 1.07, 1.21, 1.35):
            self.assertIsNone(la.decide(t, "PICKUP", {"f_visible": True}))
        self.assertEqual(la.decide(1.55, "PICKUP", {"f_visible": True}).name, "pickup")
        self.assertIsNone(la.decide(2.0, "PAY", {}))
        la.decide(4.0, "SEEK", marker(1010, 823))
        self.assertEqual(la.phase, "pay")
        self.assertFalse(la.restore(5.0, "reacquire"))

    def test_prompt_loss_and_occlusion_cannot_command_reverse(self):
        la = self.approach()
        la.decide(1.1, "PICKUP", {"f_visible": True})
        la.decide(1.5, "SEEK", marker(1010, 823))
        la.decide(1.6, "WORLD", {"close_glow": False})
        self.assertIsNone(la.decide(1.7, "SEEK", marker(1010, 823)))
        self.assertIsNone(la.decide(1.8, "SEEK", marker(1110, 184)))
        self.assertNotIn("backstep", la.counts)

    def test_realign_after_step_does_not_spend(self):
        la = self.approach()
        la.decide(1.4, "SEEK", marker(1010, 823))
        move = la.decide(1.5, "SEEK", marker(1010, 823))
        la.motion_sent(move.name, 1.9)
        self.assertIsNone(la.decide(2.7, "PICKUP", {"f_visible": True}))
        self.assertEqual(
            la.decide(2.85, "PICKUP", {"f_visible": True}).reason,
            "reward_prompt_no_interaction",
        )

    def test_no_carry_between_fights(self):
        la = self.approach()
        la.beacon.corrected = True
        la.change(1, "battle")
        self.assertFalse(la.beacon.corrected)
        self.assertIsNone(la.beacon.forward_at)


class BearingTests(TestCase):
    def test_rear_arrow_at_start_is_not_proof_of_overshoot(self):
        n = SouvenirApproach()
        self.assertEqual(n.steer((430, 470)), "field_left")
        n.sent("field_left", (430, 470))
        self.assertEqual(n.steer((520, 465)), "field_left")
        self.assertEqual(n.steer(None), "field_left")
        self.assertEqual(n.steer((502, 195)), "field_walk")
        self.assertEqual(n.steer((502, 265)), "nte_step")

    def test_souvenir_needs_a_walk_and_reverse_is_bounded(self):
        n = SouvenirApproach()
        n.sent("nte_step", (471, 265))
        self.assertNotEqual(n.steer(None), "field_back")
        self.assertEqual(n.steer((535, 470)), "field_back")
        n.sent("field_back", (535, 470))
        self.assertEqual(n.steer((540, 470)), "field_right")
        n.sent("nte_step", (471, 265))
        self.assertNotEqual(n.steer((535, 470)), "field_back")

    def test_stale_motion_cannot_prove_overshoot(self):
        n = SouvenirApproach()
        n.sent("nte_step", (471, 265), 100_000)
        self.assertEqual(n.steer((535, 470), 1_000_000_000), "field_back")
        for t in (0, 100_000, 5_000_000_000):
            self.assertEqual(n.steer((535, 470), t), "field_right")

    def test_chest_seam_latch_releases_in_front(self):
        tracker = ChestTracker()
        for i, (x, y, op) in enumerate(
            [
                (405, 338, "field_walk"),
                (316, 392, "field_left"),
                (468, 377, "field_left"),
                (555, 380, "field_left"),
                (470, 376, "field_left"),
                (538, 300, "field_walk"),
            ]
        ):
            for _ in range(2):
                self.assertEqual(tracker.move((x, y), i), op)

    def test_near_tree_requires_fresh_consistent_side(self):
        change = drift_correction
        self.assertEqual(change(("a", -87), "a", 373, 373, 400_000_000), "field_fine_left")
        self.assertEqual(change(("a", -99), "a", 566, 568, 400_000_000), "field_fine_right")
        for session, x, y, t in (
            ("a", 373, 500, 1),
            ("a", 395, 396, 1),
            ("b", 373, 373, 1),
            ("a", 373, 373, 3_000_000_000),
        ):
            self.assertIsNone(change(("a", -87), session, x, y, t))

    def test_short_gestures_are_game_scoped(self):
        for game, op in (("silverpalace", KEYS["backstep"]), ("nte", "nte_step")):
            for current in (game, "genshin", "wuthering"):
                f = sample(game=current)
                ctrl = InputController(SimpleNamespace(game=current))
                with patch.object(ctrl, "_send") as send:
                    if game == current:
                        ctrl.perform(f, Command.for_frame(f, op))
                        send.assert_called_once_with(f, op, 0, 0)
                    else:
                        with self.assertRaises(LaunchError):
                            ctrl.perform(f, Command.for_frame(f, op))
                        send.assert_not_called()
