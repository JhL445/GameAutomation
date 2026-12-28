"""No client or provider. Exercise verified segments, interruption and trial isolation."""

from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.combo_library import CATALOG, HUMAN, demonstrated, party_rotation
from apps.human_rotation import Feedback
from apps.domain_practice import Practice, practice_goal
from apps.field_routine import Review
from apps.genshin.domain import Rotation
from apps.genshin.steel import SteelBurst, cadence
from ext_intf import LaunchError
from ext_intf.control import PULSED
from ext_intf.wuthering_launch import advance


class PartyTests(TestCase):
    def setUp(self):
        from tests.combo_fixtures import synthetic_rotations

        synthetic_rotations(self)

    def test_preserve_actual_encounter_rotate_only_at_switch(self):
        field = party_rotation(HUMAN["tacet"])
        boss = party_rotation(HUMAN["keto"])
        material = next(c for c in CATALOG if c.id == "wuthering.ash.vi.main.400")
        self.assertEqual(party_rotation(material.battle).steps, field.steps)
        self.assertEqual(boss.battle, HUMAN["keto"])
        self.assertFalse(boss.approved)
        self.assertEqual(boss.steps[0][1], 3)
        i = next(n for n, row in enumerate(field.steps) if row[1] == 3)
        self.assertEqual(boss.steps, field.steps[i:] + field.steps[:i])
        for src, actual in ((3, 1), (1, 2)):
            feedback = Feedback(boss)
            feedback.cursor = next(
                n for n, row in enumerate(boss.steps) if row[1] == src and row[2][-1].isdigit()
            )
            planned = feedback.propose(src, 1)
            feedback.sent(planned, 2)
            move = feedback.propose(actual, 3)
            self.assertEqual(move.reason, "rejoin")
            self.assertEqual(boss.steps[move.index][1], actual)
            self.assertNotIn(move.operation, ("wu_sustain", "wu_charge", "field_burst"))

    def test_new_domain_and_changed_team_are_different(self):
        b = HUMAN["steel"]
        another = replace(b, stage="another", difficulty="I")
        self.assertEqual(party_rotation(another).steps, party_rotation(b).steps)
        self.assertEqual(party_rotation(another).battle, another)
        self.assertIsNone(party_rotation(replace(b, slots=b.slots[::-1])))
        self.assertIsNone(party_rotation(replace(b, opener=0)))
        self.assertIsNone(party_rotation(replace(b, stage="")))
        self.assertIsNone(party_rotation(replace(b, version="unknown")))
        self.assertIsNone(party_rotation(HUMAN["gallery"]))


class SteelTests(TestCase):
    def setUp(self):
        from tests.combo_fixtures import synthetic_rotations

        synthetic_rotations(self)

    def test_bound_slots_and_missed_swap(self):
        raw = demonstrated(HUMAN["steel"])
        macro = cadence(raw)
        with self.assertRaises(ValueError):
            cadence(replace(raw, battle=HUMAN["tacet"]))
        with self.assertRaises(ValueError):
            cadence(replace(raw, steps=raw.steps[1:]))
        self.assertEqual(
            [op for _, _, op, _ in macro.steps if op in PULSED["genshin"]],
            ["gi_triple", "gi_series", "gi_pair", "gi_pair", "gi_charge"],
        )
        b = raw.battle
        with self.assertRaises(ValueError):
            Rotation(b.version, macro=True)
        rot = Rotation(b.version, (b.stage, b.difficulty), practice=True, macro=True)
        pair = [NS(pixels=None, captured_ns=1), NS(pixels=None, captured_ns=2)]
        with patch("apps.genshin.domain.current_party", return_value=b.slots):
            rot.observe(pair)
        model = Mock()
        model.slot.return_value = 1
        for i, op in enumerate(["field_skill", "gi_triple", "field_2", "field_attack"]):
            pair[-1].captured_ns = 1000 * (i + 1)
            self.assertEqual(rot.propose(model, pair)[0], op)
            rot.sent(pair[-1].captured_ns + 1)
        model.slot.return_value = 2
        pair[-1].captured_ns = 5000
        self.assertEqual(rot.propose(model, pair)[0], "field_skill")
        rot.sent(5001)
        model.slot.side_effect = [2, 4]
        pair[-1].captured_ns = 6000
        self.assertEqual(rot.propose(model, pair)[0], "field_attack")
        self.assertEqual(rot.index, 4)

    def test_interrupted_burst_loses_heartbeat(self):
        s, cam, warm = Mock(), Mock(), Mock()
        w = Mock(is_foreground=True)

        def frame(n):
            return NS(
                input_ready=True,
                window=w,
                origin="WGC",
                session_id="a",
                frame_id=n,
                captured_ns=n,
                pixels=None,
            )

        burst = SteelBurst(s, cam, warm, 2)
        burst.basis = frame(1)
        self.assertTrue(burst.sustain())
        cam.read.return_value = frame(2)
        with patch("apps.genshin.steel.valid_frame", return_value=False):
            self.assertFalse(burst.sustain())
            self.assertEqual(burst.stop, "scene_or_slot")
        self.assertFalse(burst.sustain())
        self.assertEqual(burst.stop, "target_changed")

    def test_steel_rounds_need_unclaimed_exit(self):
        p = object.__new__(Practice)
        p.p = p.owner = p.folder = p.guard = None
        p.game, p.save, p.sup = "genshin", Mock(), Mock(context={})
        p.r = dict(rounds=3, budget=0)
        p.run_steel_round = Mock(
            side_effect=lambda s: p.r.update(
                combat_s=25,
                segment="end",
                stop="returned_without_claim" if p.r["round"] < 2 else None,
            )
        )
        with patch("apps.genshin.live_daily.Session"):
            with self.assertRaisesRegex(Review, "unverified_steel_exit"):
                p.genshin()
        self.assertEqual(len(p.r["clears"]), 1)
        self.assertEqual(p.run_steel_round.call_count, 2)
        self.assertIn("体力预算为零", practice_goal(p.game, p.r))
        self.assertIn("第 2 场", p.sup.context["intent"])


class LauncherFocusTests(TestCase):
    def attempt(self, errors, *, expected=None, buttons=None):
        ctrl, cam = Mock(), Mock()
        w = NS(
            pid=1,
            process_started=5,
            hwnd=7,
            client_size=(2289, 1372),
            window_class="HwndWrapper[launcher_main;;a",
            is_foreground=False,
        )
        frames = [NS(input_ready=True, window=w, frame_id=i) for i in range(6)]
        frames += [
            NS(input_ready=True, window=NS(**{**vars(w), "is_foreground": True}), frame_id=i)
            for i in (6, 7)
        ]
        cam.read.side_effect = frames
        ctrl.request_foreground.side_effect = errors
        with (
            patch("ext_intf.wuthering_launch.launcher_profile"),
            patch("ext_intf.wuthering_launch.start_button", return_value=True, side_effect=buttons),
            patch("visual_processing.l3_ocr.recognizer"),
            patch("ext_intf.windows.find_pid", return_value=None),
            patch("ext_intf.frame_capture.FrameCapture") as camera,
            patch("ext_intf.control.InputController") as controller,
        ):
            camera.return_value.__enter__.return_value = cam
            controller.return_value.__enter__.return_value = ctrl
            if expected:
                with self.assertRaises(LaunchError) as err:
                    advance(Mock())
                self.assertEqual(err.exception.code, expected)
                ctrl.click.assert_not_called()
            else:
                advance(Mock())
                ctrl.click.assert_called_once_with(frames[-1], 1970, 1217)
        return ctrl.request_foreground.call_count

    def test_launcher_repaint_needs_another_fresh_button(self):
        denied = LaunchError("NOT_FOREGROUND", "denied")
        self.assertEqual(self.attempt([denied, None], buttons=[True] + [False] * 4 + [True] * 3), 2)
        self.assertEqual(
            self.attempt([denied], buttons=[True] + [False] * 5, expected="LAUNCHER_PENDING"), 1
        )

    def test_recheck_focus_before_any_start_click(self):
        denied = LaunchError("NOT_FOREGROUND", "13")
        self.assertEqual(self.attempt([denied] * 5 + [None]), 6)
        self.assertEqual(self.attempt([denied] * 6, expected="NOT_FOREGROUND"), 6)
        self.assertEqual(
            self.attempt(
                [denied, LaunchError("INPUT_UNCERTAIN", "19")], expected="INPUT_UNCERTAIN"
            ),
            2,
        )
