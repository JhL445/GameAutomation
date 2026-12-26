"""Slot transitions never authorize a payment, a retry or a different roster."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.wuthering import reflex
from apps.combo_library import ASH_TEAM, Unavailable, select
from apps.field_match import choose, ready
from apps.wuthering.controller import ChestTracker, recovered_during_payment
from apps.wuthering.reflex import Rotation, activation, combat_view, rotation_step
from ext_intf import LaunchError
from ext_intf.control import Receipt
from visual_processing.games.wuthering import Wuthering


class AshReplay(TestCase):
    def test_extra_time_only_for_live_tacet_pair_with_exact_roster(self):
        battle = reflex.HUMAN["tacet"]
        v = Mock()
        v.arena.return_value = "tacet"
        v.read.return_value = "FIGHT", 3
        v.party.return_value = battle.slots
        first = SimpleNamespace(session_id="a", frame_id=10, captured_ns=123, pixels=None)
        second = SimpleNamespace(session_id="a", frame_id=11, captured_ns=100_000_123, pixels=None)

        def check(elapsed, limit):
            return reflex.tacet_extension(v, battle, first, second, elapsed, limit)

        self.assertEqual(check(97, 180), 160)
        self.assertEqual(check(91, 115), 115)
        self.assertIsNone(check(90, 100))
        self.assertIsNone(check(84, 160))
        self.assertIsNone(check(101, 160))
        v.party.return_value = battle.slots[::-1]
        self.assertIsNone(check(97, 160))
        v.party.return_value = battle.slots
        v.arena.return_value = "keto"
        self.assertIsNone(check(97, 160))
        v.arena.return_value = "tacet"
        v.read.return_value = ("CLEAR", None)
        self.assertIsNone(check(97, 160))
        v.read.return_value = ("FIGHT", 1)
        second.session_id = "b"
        self.assertIsNone(check(97, 160))
        second.session_id = "a"
        second.captured_ns += 300_000_000
        self.assertIsNone(check(97, 160))

    def setUp(self):
        from tests.combo_fixtures import synthetic_rotations

        synthetic_rotations(self)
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

    def test_opening_pair_and_receipt_are_independent(self):
        rotation = Rotation(self.combo)
        first = rotation.propose(("FIGHT", 2), 1)
        self.assertEqual((first.operation, first.reason), ("field_1", "restore_opener"))
        self.assertEqual(rotation.propose(("FIGHT", 2), 2), first)
        self.assertIsNone(rotation.swap)
        rotation.sent(first, 2, 30)
        self.assertIsNone(rotation.propose(("FIGHT", 1), 30))
        self.assertEqual(rotation.propose(("FIGHT", 1), 40).step, 0)

    def test_late_swap_covers_then_rejoins_target_without_losing_cursor(self):
        rotation = Rotation(self.combo)
        rotation.cursor = next(i for i, s in enumerate(self.combo.steps) if s[2] == "field_2")
        move = rotation.propose(("FIGHT", 1), 10)
        rotation.sent(move, 1, 100)
        for i, op in enumerate(("field_attack", "field_skill"), start=1):
            cover = rotation.propose(("FIGHT", 1), i * 300_000_000)
            self.assertEqual((cover.operation, cover.reason), (op, "cover_swap"))
            rotation.sent(cover, 1, i * 300_000_000 + 1)
        joined = rotation.propose(("FIGHT", 2), 800_000_000)
        self.assertEqual((joined.step, joined.operation), (move.step + 1, "field_burst"))

    def test_unavailable_slot_does_not_cause_a_swap_loop(self):
        rotation = Rotation(self.combo)
        for i, reason in enumerate(("restore_opener", "retry_swap", "rejoin")):
            t = i * 1_050_000_000
            move = rotation.propose(("FIGHT", 3), t)
            self.assertEqual(move.reason, reason)
            rotation.sent(move, 3, t + 1)
        self.assertIsNone(rotation.swap)
        self.assertEqual(move.operation, "field_skill")

    def test_every_natural_slot_transition_is_reachable(self):
        rotation = Rotation(self.combo)
        slot, slots, reasons = 1, set(), []
        for tick in range(len(self.combo.steps) + 1):
            slots.add(slot)
            move = rotation.propose(("FIGHT", slot), tick * 500_000_000)
            rotation.sent(move, slot, tick * 500_000_000 + 1)
            if move.operation in rotation.SWAPS:
                slot = int(move.operation[-1])
            reasons.append(move.reason)
        self.assertEqual(slots, {1, 2, 3})
        self.assertEqual(reasons.count("rotate_to_third"), 1)
        self.assertEqual(reasons.count("combo"), len(self.combo.steps))
        self.assertEqual((slot, rotation.cursor), (1, 0))

    def test_transform_end_is_scoped_to_slot_three_and_one_receipt(self):
        for slot in (1, 2, 3):
            rotation = Rotation(self.combo)
            rotation.cursor = next(
                i for i, s in enumerate(self.combo.steps) if s[:3] == ("FIGHT", slot, "field_echo")
            )
            state = "ECHO", None
            self.assertIsNone(rotation.propose(state, 0))
            rotation.sent(rotation.propose(("FIGHT", slot), 1), slot, 2)
            cursor = rotation.cursor
            self.assertIsNone(rotation.propose(state, 1_599_999_999))
            move = rotation.propose(state, 5_000_000_000)
            if slot != 3:
                self.assertIsNone(move)
                continue
            self.assertEqual(move.reason, "exit_echo")
            rotation.sent(move, None, 5_100_000_000)
            self.assertIsNone(rotation.propose(state, 7_000_000_000))
            self.assertEqual(rotation.cursor, cursor)
            self.assertEqual(rotation.propose(("FIGHT", 3), 7_000_000_000).operation, "field_burst")

    def test_hidden_slot_never_advances_combo_or_authorizes_interaction(self):
        rotation = Rotation(self.combo)
        for tick, op in enumerate(rotation.FILL * 2):
            move = rotation.propose(("COMBAT_HUD", None), tick * 500_000_000)
            self.assertEqual(move.operation, op)
            rotation.sent(move, None, tick * 500_000_000 + 1)
        self.assertEqual(rotation.cursor, 0)
        for scene in (None, "START", "DEFEAT", "CLEAR", "REWARD", "PAY", "SETTLED", "WORLD"):
            self.assertIsNone(rotation.propose((scene, None), 9_000_000_000))

    def test_dim_clear_needs_marker_hud_and_no_clock(self):
        m = Mock(spec=Wuthering)
        m.slot.return_value = 1
        m.score.return_value = 0.76
        for signals, marker, clear in [
            ({"HUD"}, (300, 240), True),
            ({"HUD"}, None, False),
            ({"HUD", "CLOCK"}, (300, 240), False),
            (set(), (300, 240), False),
            ({"HUD", "START"}, (300, 240), False),
        ]:
            m.match.side_effect = lambda im, key, threshold: key in signals
            m._chest_marker.return_value = marker
            self.assertEqual(Wuthering.read(m, None)[0] == "CLEAR", clear)

    def test_chest_centres_after_walking_past_it(self):
        tracker = ChestTracker()
        for i, (marker, action) in enumerate(
            [
                ((343, 276), "field_walk"),
                ((242, 348), "field_left"),
                ((217, 323), "field_left"),
                ((310, 289), "field_left"),
                ((465, 276), "field_walk"),
            ]
        ):
            for _ in range(3):
                self.assertEqual(tracker.move(marker, i), action)

    def test_marker_jitter_inside_front_arc_does_not_cancel_the_step(self):
        tracker = ChestTracker()
        self.assertEqual(tracker.move((411, 74), 4), "field_walk")
        for x in (364, 363, 364):
            self.assertEqual(tracker.move((x, 100), 5), "field_walk")

    def test_live_loop_rechecks_after_warmup_and_stops_on_clear(self):
        # The action basis can become stale or turn into CLEAR while waiting
        # for the input helper. Both cases must leave the cursor unchanged.
        stream = Mock()
        clock = [0]
        frames = iter(
            [
                (10, "FIGHT", 2),
                (50, "FIGHT", 2),  # missed opener, expired input
                (90, "FIGHT", 2),
                (130, "FIGHT", 2),  # now swap
                (400, "FIGHT", 2),
                (440, "FIGHT", 2),  # cover, still on slot 2
                (700, "FIGHT", 1),
                (740, "FIGHT", 1),  # landed, start combo
                (1010, "FIGHT", 1),
                (1050, "CLEAR", None),
                (1090, "CLEAR", None),
            ]
        )

        def take(gate):
            ms, scene, slot = next(frames)
            clock[0] = ns = ms * 1_000_000
            self.assertGreater(ns, gate)
            frame = SimpleNamespace(
                frame_id=ms, captured_ns=ns, received_ns=ns, session_id="offline", origin="REPLAY"
            )
            return frame, (scene, slot)

        def perform(frame, cmd):
            if frame.frame_id == 50:
                raise LaunchError("STALE_FRAME", "expired")
            return Receipt("offline", frame.frame_id, cmd.operation, frame.captured_ns + 1, False)

        stream.take.side_effect = take
        helper = Mock(ready=True)
        helper.perform.side_effect = perform
        with (
            patch.object(reflex, "LatestStream") as latest,
            patch.object(reflex, "InputController"),
            patch.object(reflex, "PreparedGesture", return_value=helper),
            patch.object(reflex, "validate_after"),
            patch.object(reflex, "Trace") as traces,
            patch.object(reflex.time, "perf_counter_ns", side_effect=lambda: clock[0]),
        ):
            latest.return_value.__enter__.return_value = stream
            self.assertTrue(
                reflex.rescue(
                    Mock(game="wuthering"), (), self.model, self.combo, Path("offline"), limit=3
                )
            )
        self.assertEqual(
            [c.args[1].operation for c in helper.perform.call_args_list],
            ["field_1", "field_1", "field_attack", "field_skill"],
        )
        rows = [
            c.kwargs for c in traces.return_value.append.call_args_list if c.args[0] == "decision"
        ]
        self.assertEqual(
            [r["reason"] for r in rows], ["restore_opener", "restore_opener", "cover_swap", "combo"]
        )
        self.assertEqual([r["cursor"] for r in rows], [0, 0, 0, 0])

    def test_tacet_cutoff_only_samples_for_clear(self):
        combo = reflex.demonstrated(reflex.HUMAN["tacet"])
        clock = [0.0]
        frames = iter([(1.2, "FIGHT", 1), (1.3, "CLEAR", None), (1.4, "CLEAR", None)])

        def take(gate, **kwargs):
            sec, scene, slot = next(frames)
            clock[0] = sec
            return SimpleNamespace(captured_ns=int(sec * 1e9)), (scene, slot)

        with (
            patch.object(reflex, "LatestStream") as latest,
            patch.object(reflex, "InputController"),
            patch.object(reflex, "PreparedGesture") as prepared,
            patch.object(reflex, "Trace") as traces,
            patch.object(reflex.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            latest.return_value.__enter__.return_value.take.side_effect = take
            self.model.version = combo.battle.version
            self.assertTrue(
                reflex.rescue(
                    Mock(game="wuthering"), (), self.model, combo, Path("offline"), limit=1
                )
            )
            prepared.assert_not_called()
            traces.return_value.append.assert_called_with("result", scene="CLEAR", after_limit=True)
