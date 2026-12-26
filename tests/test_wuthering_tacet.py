"""No client or input bridge needed for these combat checks."""

from dataclasses import replace
from unittest import TestCase

import numpy as np

from apps.combo_library import HUMAN, demonstrated
from apps.wuthering.reflex import Move, Rotation
from apps.wuthering.tacet import (
    agrees,
    approach,
    bearing,
    cadence,
    enemy_bar,
    may_hold,
    next_gate,
    pursuit,
    same_target,
)
from apps.wuthering.tacet import absent, confirmed_pointer, obscured_fight, reacquire
from visual_processing.games.wuthering_targets import lock_marker, pointers


class TacetPractice(TestCase):
    def setUp(self):
        from tests.combo_fixtures import synthetic_rotations

        synthetic_rotations(self)
        self.raw = demonstrated(HUMAN["tacet"])
        self.combo = cadence(self.raw, flurry=True)

    def at_echo(self, relay=True):
        rot = Rotation(self.combo, relay=relay)
        for i, (scene, slot, op, _) in enumerate(rot.combo.steps):
            move = rot.propose((scene, slot), 1 + i * 10**9)
            self.assertEqual(move.operation, op)
            rot.sent(move, slot, 2 + i * 10**9)
            if slot == 3 and op == "field_echo":
                return rot, rot.last_ns + 2 * 10**9
        self.fail("missing transform")

    def test_holds_scoped_to_exact_team(self):
        ops = [(s, op) for _, s, op, _ in self.combo.steps]
        self.assertEqual(ops.count((3, "wu_sustain")), 1)
        self.assertIn((1, "wu_charge"), ops)
        self.assertNotIn((1, "wu_sustain"), ops)
        with self.assertRaises(ValueError):
            cadence(replace(self.raw, battle=HUMAN["keto"]))

    def test_macro_keeps_anchors_and_uses_short_openers(self):
        steps = cadence(self.raw, macro=True).steps
        ops = [op for _, _, op, _ in steps]
        self.assertEqual(ops[:4], ["wu_pair", "wu_charge", "wu_series", "field_echo"])
        i = ops.index("field_3")
        self.assertEqual(ops[i + 1 : i + 5], ["wu_pair", "field_skill", "wu_link", "wu_sustain"])
        self.assertEqual(ops[ops.index("field_burst") + 1], "field_1")
        self.assertEqual(ops.count("wu_charge"), 1)
        self.assertEqual(ops[ops.index("wu_sustain") + 2], "wu_flurry")

    def test_direct_swap_only_on_prompt_after_transform(self):
        rot, t = self.at_echo()
        state = ("ECHO", None)
        self.assertIsNone(rot.propose(state, rot.last_ns + 100))
        self.assertEqual(rot.propose(("FIGHT", 3), t).operation, "wu_flurry")
        move = rot.propose(state, t)
        self.assertEqual(move.operation, "field_2")
        self.assertEqual(move, rot.propose(state, t + 1))
        rot.sent(move, None, t + 2)
        self.assertEqual(rot.swap.source, 3)
        self.assertEqual(rot.propose(("FIGHT", 2), t + 3).step, move.step + 1)
        self.assertEqual(rot.propose(("FIGHT", 3), t + 3).reason, "cover_swap")
        legacy, t = self.at_echo(False)
        self.assertEqual(legacy.propose(state, t).reason, "exit_echo")

    def test_stuck_transform_gets_one_exit(self):
        rot, t = self.at_echo()
        state = ("ECHO", None)
        rot.sent(rot.propose(state, t), None, t + 1)
        self.assertIsNone(rot.propose(state, t + 600_000_000))
        exit_move = rot.propose(state, t + 900_000_000)
        self.assertEqual(exit_move.reason, "exit_echo")
        rot.sent(exit_move, None, t + 900_000_001)
        self.assertIsNone(rot.propose(state, t + 2_000_000_000))
        self.assertEqual(rot.propose(("FIGHT", 3), t + 2_000_000_000).reason, "retry_swap")

    def test_transform_persists_while_other_slots_are_active(self):
        rot, t = self.at_echo()
        state = ("ECHO", None)
        rot.sent(rot.propose(state, t), None, t + 1)
        for i in range(1, 40):
            slot = rot.combo.steps[rot.cursor][1]
            move = rot.propose(("FIGHT", slot), t + 2 * i)
            rot.sent(move, slot, t + 2 * i + 1)
            if move.operation == "field_3":
                break
        self.assertEqual(move.operation, "field_3")
        cursor = rot.cursor
        end = rot.propose(state, t + 100)
        self.assertEqual(end.reason, "exit_echo")
        rot.sent(end, None, t + 101)
        self.assertIsNone(rot.propose(state, t + 102))
        self.assertEqual(rot.propose(("FIGHT", 3), t + 103).step, cursor)

    def test_target_needs_consistent_bearing(self):
        im = np.zeros((1080, 1920, 3), np.uint8)
        im[975:981, 300:500] = (70, 90, 224)
        self.assertIsNone(enemy_bar(im))
        im[315:321, 300:500] = (70, 90, 224)
        bar = enemy_bar(im)
        self.assertEqual(bearing(bar), "wu_strafe_left")
        self.assertTrue(agrees(bar, (420, 324, 200)))
        self.assertFalse(agrees(bar, (650, 324, 200)))
        self.assertFalse(agrees(bar, None))
        self.assertEqual(bearing(None), "wu_flurry")

    def test_icon_checks_are_bounded_and_do_not_skip_swaps(self):
        rot = Rotation(cadence(self.raw, adaptive=True), adaptive=True)
        im = np.zeros((1080, 1920, 3), np.uint8)
        im[927:947, 1563:1588] = 255
        im[927:962, 1778:1818] = 255
        im[902:912, 1754:1867] = (255, 215, 130)
        one, two = ("FIGHT", 1), ("FIGHT", 2)
        rot.sent(rot.propose(one, 1), 1, 2)
        prep = rot.propose(one, 3, im)
        self.assertEqual(prep.reason, "prepare_form")
        rot.sent(prep, 1, 4)
        self.assertEqual(rot.propose(one, 5, im).operation, "wu_charge")
        im[902:1015, 1754:1867] = 0
        for t in range(5, 55, 2):
            slot = rot.combo.steps[rot.cursor][1]
            move = rot.propose(("FIGHT", slot), t, im)
            rot.sent(move, slot, t + 1)
            if move.reason == "charge_second":
                break
        self.assertEqual(move.reason, "charge_second")
        self.assertEqual(rot.cursor, move.step)
        cover = rot.propose(two, 57, im)
        self.assertEqual(cover.reason, "defer_q")
        rot.sent(cover, 2, 58)
        im[927:947, 1778:1803] = 255
        late = rot.propose(two, 59, im)
        self.assertEqual(late.reason, "late_q")
        rot.sent(late, 2, 60)
        self.assertEqual(rot.propose(two, 61, im).operation, "field_burst")

    def test_stale_frames_stop_holds_and_cooldowns_do_not_stack(self):
        self.assertTrue(may_hold((1, ("FIGHT", 3)), 100, 3))
        self.assertFalse(may_hold((1, ("FIGHT", 3)), 500_000_000, 3))
        self.assertFalse(may_hold((1, ("FIGHT", 1)), 100, 3))
        self.assertFalse(may_hold((1, ("CLEAR", None)), 100, 3))
        move = Rotation(self.combo).propose(("FIGHT", 1), 1)
        self.assertEqual(next_gate(move, 1, 550_000_000), 550_000_000)

    def test_off_camera_direction_cannot_consume_the_pending_skill(self):
        rot = Rotation(cadence(self.raw, adaptive=True), adaptive=True)
        rot.sent(rot.propose(("FIGHT", 1), 1), 1, 2)
        next_move = rot.propose(("FIGHT", 1), 3)
        rot.sent(Move(next_move.step, "wu_strafe_right", 0.16, "pursue"), 1, 4)
        self.assertEqual(next_move, rot.propose(("FIGHT", 1), 5))
        self.assertEqual(approach((390, 495, 100)), "wu_strafe_left")
        self.assertEqual(approach((960, 810, 100)), "wu_return")
        self.assertEqual(approach((960, 180, 100)), "wu_advance")
        self.assertTrue(same_target((390, 495, 90), (392, 476, 155)))
        self.assertFalse(same_target((390, 495, 90), (1529, 495, 190)))

    def test_arrow_shape_location_and_visible_target_priority(self):
        import cv2

        im = np.zeros((1080, 1920, 3), np.uint8)
        cv2.circle(im, (960, 180), 11, (80, 240, 255), -1)
        self.assertFalse(pointers(im))
        for x in (1210, 1530):
            cv2.fillPoly(
                im,
                [
                    np.array(
                        [
                            (x - 11, 481),
                            (x + 13, 495),
                            (x - 11, 509),
                            (x - 11, 501),
                            (x - 1, 495),
                            (x - 11, 489),
                        ]
                    )
                ],
                (40, 65, 239),
            )
        self.assertEqual(approach(pursuit(im)), "wu_strafe_right")
        self.assertEqual(len(pointers(im)), 1)
        previous = im.copy()
        self.assertEqual(approach(confirmed_pointer(previous, im)), "wu_strafe_right")
        self.assertIsNone(confirmed_pointer(np.zeros_like(im), im))
        locked = im.copy()
        cv2.circle(locked, (751, 432), 17, (45, 190, 240), 2)
        cv2.circle(locked, (751, 432), 5, (250, 250, 250), -1)
        self.assertIsNone(confirmed_pointer(previous, locked))
        self.assertIsNone(confirmed_pointer(locked, previous))
        im[315:321, 800:1000] = (70, 90, 224)
        self.assertIsNone(pursuit(im))
        self.assertIsNone(confirmed_pointer(previous, im))
        self.assertIsNone(confirmed_pointer(im, previous))

    def test_lock_recovery_preserves_existing_target_and_budget(self):
        import cv2

        im = np.zeros((1080, 1920, 3), np.uint8)
        cv2.circle(im, (751, 432), 17, (45, 190, 240), 2)
        self.assertIsNone(lock_marker(im))
        cv2.circle(im, (751, 432), 5, (250, 250, 250), -1)
        self.assertIsNotNone(lock_marker(im))
        self.assertFalse(absent(im))
        cue = dict(marker=None, bar=None, arrow=(390, 495, 158), count=1, opening=False, ready=True)
        self.assertEqual(reacquire(**cue), "reacquire")
        for blocker in (
            dict(marker=(751, 432)),
            dict(bar=(300, 350, 200)),
            dict(count=2),
            dict(ready=False),
            dict(arrow=None),
        ):
            self.assertIsNone(reacquire(**(cue | blocker)))
        self.assertEqual(reacquire(**(cue | dict(opening=True, count=0, arrow=None))), "acquire")
        rot = Rotation(self.combo, adaptive=True)
        move = rot.propose(("FIGHT", 1), 4)
        rot.sent(Move(0, "wu_lock", 0.23, "reacquire"), 1, 5)
        self.assertEqual(rot.propose(("FIGHT", 1), 6), move)

    def test_obscured_slot_needs_banner_and_bound_roster_for_clear(self):
        from unittest.mock import Mock, patch

        model = Mock()
        visible = {"START_PARTY", "HUD"}
        model.match.side_effect = lambda image, key, score: key in visible
        model.party.return_value = HUMAN["tacet"].slots
        unknown = (None, None)
        with patch("visual_processing.games.human_cues.matches", return_value=True) as banner:
            self.assertEqual(obscured_fight(model, None, unknown), ("CLEAR", None))
            banner.return_value = False
            self.assertEqual(obscured_fight(model, None, unknown), unknown)
            banner.return_value = True
            for extra in ("CLOCK", "WORLD", "START"):
                visible.add(extra)
                self.assertEqual(obscured_fight(model, None, unknown), unknown)
                visible.remove(extra)
            model.party.return_value = ()
            self.assertEqual(obscured_fight(model, None, unknown), unknown)

    def test_three_free_rounds_do_not_look_like_an_unrequested_loop(self):
        from apps.domain_practice import GOAL, practice_goal

        report = dict(rounds=3, round=3, clears=[{}, {}])
        goal = practice_goal("wuthering", report)
        self.assertIn("已过 2 场", goal)
        self.assertIn("当前第 3 场", goal)
        self.assertNotIn("只做一次", goal)
        self.assertIn("体力预算为零", goal)
        self.assertIn("禁止领奖", goal)
        self.assertEqual(practice_goal("wuthering", {}), GOAL)
        self.assertEqual(practice_goal("nte", report), GOAL)
