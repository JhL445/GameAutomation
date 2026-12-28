"""Offline E-glyph regression and guarded cadence. Never opens a game."""

from dataclasses import replace
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.combo_library import HUMAN
from apps.nte.canhong import Burst, Opener, run
from apps.nte.session import transition_rejection
from ext_intf import LaunchError, load_profile
from ext_intf.control import Command, InputController
from tests.test_observation import sample


class GalleryOpener(TestCase):
    def test_effect_capture_never_replaces_control_evidence(self):
        from pathlib import Path
        import numpy as np
        from apps.nte.canhong import sample_effect
        from visual_processing.demonstration import events, Trace

        before = sample(1, game="nte")
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        after = sample(2, game="nte", pixels=image)
        s = NS(pair=[before], state={}, camera=Mock())
        with TemporaryDirectory() as directory:
            trace = Trace(Path(directory) / "action", "nte", source="local")
            for f in (
                before,
                replace(after, session_id="other"),
                replace(after, window=replace(after.window, is_foreground=False)),
            ):
                s.camera.read.return_value = f
                sample_effect(s, trace, after.captured_ns - 770_000_000)
                self.assertFalse((trace.directory / "effect").exists())
            s.camera.read.return_value = after
            sample_effect(s, trace, after.captured_ns - 770_000_000)
            self.assertEqual(events(trace.directory / "effect")[-1]["status"], "unverified")
            self.assertEqual(len(events(trace.directory)), 1)
            self.assertIs(s.pair[-1], before)

    def test_burst_encodes_after_dispatch_and_preserves_rejection(self):
        from pathlib import Path
        import numpy as np
        from visual_processing.demonstration import Trace, events
        from ext_intf.control import Receipt

        pixels = np.zeros((1080, 1920, 3), dtype=np.uint8)
        with TemporaryDirectory() as directory:
            for denied in (True, False):
                trace = Trace(Path(directory) / str(denied), "nte", source="local")
                first, last = (sample(i, pixels=pixels, game="nte") for i in (1, 2))
                cmd = Command.for_frame(last, "nte_chain")

                def send(frame, command):
                    self.assertEqual(trace.count, 0)
                    if denied:
                        raise LaunchError("STALE_FRAME", "expired")
                    return Receipt(
                        frame.session_id,
                        frame.frame_id,
                        command.operation,
                        time.perf_counter_ns(),
                        False,
                    )

                sender = Mock(perform=send)
                args = (sender, cmd, "nte_chain", first, last, {"slot": 2})
                if denied:
                    with self.assertRaises(LaunchError):
                        trace.send_burst(*args)
                else:
                    self.assertEqual(trace.send_burst(*args).state, "SENT")
                rows = events(trace.directory)
                self.assertEqual(
                    [r["event"] for r in rows],
                    [
                        "begin",
                        "frame",
                        "frame",
                        "rotation",
                        "decision",
                        "error" if denied else "receipt",
                    ],
                )
                self.assertLessEqual(rows[-2]["dispatch_ns"], rows[1]["at_ns"])
                self.assertEqual(rows[-1].get("code"), "STALE_FRAME" if denied else None)
                with self.assertRaises(LaunchError):
                    trace.send_burst(*args)

    def test_single_flash_recovers_without_renewing_on_the_unknown_frame(self):
        for first, second, keep in (
            ("UNKNOWN", "FIGHT", True),
            ("FIGHT", "FIGHT", True),
            ("UNKNOWN", "VICTORY", False),
            ("UNKNOWN", "UNKNOWN", False),
        ):
            s = Mock(last=sample(1, game="nte"))
            s.camera.read.side_effect = [
                sample(2, game="nte", pixels="hidden"),
                sample(3, game="nte", pixels="visible"),
            ]
            s.vision.read.side_effect = (first, second)
            s.vision.active_slot.side_effect = lambda im, n: im == "visible" and n == 2
            burst = Burst(s, Mock())
            with patch("apps.nte.canhong.cue", return_value="blade"):
                self.assertTrue(burst.sustain())
                self.assertEqual(burst.sustain(), keep)
            self.assertEqual(burst.rechecks, 1)
            self.assertEqual(burst.samples, 2)

    def test_three_short_bursts_still_need_attacks_on_an_ordinary_icon(self):
        p = Opener()
        for taps in (3, 2, 2):
            p.sent("nte_chain", "blade", NS(state="SENT", action="nte_chain"), taps)
        self.assertEqual(p.propose("blade", 1), "nte_chain")
        self.assertEqual(p.propose("chaos", 2), "field_skill")

    def test_expired_undispatched_e_rechecks_icon_without_blind_retry(self):
        s = NS(
            pair=[sample(1, pixels="chaos")],
            vision=Mock(),
            state={},
            controller=Mock(),
            trace=None,
            receipt=None,
        )
        steps = iter(
            [("FIGHT", "chaos"), ("FIGHT", "blade"), ("FIGHT", "blade"), ("VICTORY", None)]
        )
        actions = []

        def observe(seconds):
            scene, icon = next(steps)
            s.pair = [sample(s.pair[-1].frame_id + 1, pixels=icon)]
            return scene

        def send(intent, op, *, chain):
            actions.append(op)
            if len(actions) == 1:
                raise LaunchError("STALE_FRAME", "expired")
            s.receipt = NS(state="SENT", action=op, completed_ns=time.perf_counter_ns())

        s.observe, s.submit = observe, send
        with (
            patch("apps.nte.canhong.cue", side_effect=lambda im: im),
            patch(
                "apps.nte.canhong.PreparedGesture",
                side_effect=lambda *a: Mock(ready=True, sent_ns=None),
            ),
        ):
            self.assertEqual(run(s, lambda v, p: 2, time.monotonic() + 10), "VICTORY")
        self.assertEqual(actions, ["field_skill", "nte_chain"])

    def test_production_gallery_only_and_normal_souvenir_handoff(self):
        from apps.combo_library import Combo, select
        from apps.nte.battle import fight
        from apps.nte.canhong import enabled_segment
        from tests.test_nte_party import frames, hud

        b = HUMAN["gallery"]
        daily = dict(mode="production", gallery_step="arena", package=b.version, pending=None)
        combo = Combo(
            "nte.gallery.l1",
            b,
            (("FIGHT", 2, "field_attack", 0.16), ("FIGHT", 2, "field_3", 0.21)),
            "test",
        )
        self.assertEqual(enabled_segment(combo, daily), 1)
        for change in (
            dict(mode="experiment"),
            dict(gallery_step="pay"),
            dict(pending="claim_40"),
            dict(package="unseen"),
        ):
            self.assertIsNone(enabled_segment(combo, {**daily, **change}))
        self.assertIsNone(enabled_segment(replace(combo, battle=HUMAN["judge"]), daily))
        # Daily starts from the registered party, then fits the verified slot-2 opening.
        v = NS(
            coin_combo=select(replace(b, opener=1)),
            fresh=lambda im: True,
            team=lambda im: True,
            read=lambda im: "FIGHT",
            active_slot=lambda im, n: n == 2,
        )

        def dispatch(*args):
            s.receipt = NS(state="SENT", completed_ns=s.pair[-1].captured_ns + 1)

        def advance(*args, **kwargs):
            start = s.pair[-1].frame_id + 1
            im = hud()
            if start >= 16:
                im[341:346, 865:981] = (40, 38, 239)
            s.pair = frames(im, start)
            return "PAY" if start >= 18 else "FIGHT"

        s = NS(
            state=daily,
            pair=frames(hud()),
            guard=Mock(),
            vision=v,
            use_demonstrations=True,
            submit=Mock(side_effect=dispatch),
            observe=Mock(side_effect=advance),
        )
        with (
            patch("apps.nte.battle.demonstrated", return_value=combo),
            patch("apps.nte.canhong.cue", return_value="blade"),
            patch("apps.nte.canhong.run", return_value="LOOT") as opener,
        ):
            self.assertEqual(fight(s, "FIGHT", b.stage, b.difficulty), "PAY")
        opener.assert_called_once()
        self.assertEqual(
            [c.args[0] for c in s.submit.call_args_list], ["approach"] * 3 + ["souvenir"]
        )
        s.observe.assert_called_with(expected=("PAY",))
        self.assertIsNone(s.state["pending"])

    def test_macro_breaks_on_victory_and_changes_operation_before_press(self):
        def play(steps):
            s = NS(
                pair=[sample(1, pixels="blade")],
                vision=Mock(),
                state={},
                controller=Mock(),
                trace=None,
            )
            observed, actions = iter(steps), []

            def observe(seconds):
                scene, icon = next(observed)
                s.pair = [sample(s.pair[-1].frame_id + 1, pixels=icon)]
                return scene

            def send(intent, op, *, chain):
                actions.append(op)
                s.receipt = NS(state="SENT", action=op, completed_ns=time.perf_counter_ns())

            s.observe, s.submit = observe, send
            with (
                patch("apps.nte.canhong.cue", side_effect=lambda im: im),
                patch("apps.nte.canhong.PreparedGesture", side_effect=lambda *a: Mock(ready=True)),
            ):
                result = run(s, lambda v, p: 2, time.monotonic() + 10)
            return result, actions

        self.assertEqual(play([("VICTORY", None)]), ("VICTORY", []))
        self.assertEqual(play([("FIGHT", "blade"), ("LOOT", None)]), ("LOOT", ["nte_chain"]))
        self.assertEqual(
            play(
                [
                    ("FIGHT", x)
                    for x in ("blade", "blade", "blade", "chaos", None, None, "extinction", None)
                ]
            ),
            ("FIGHT", ["nte_chain", "nte_extend", "field_skill", "nte_chain", "field_skill"]),
        )
        self.assertEqual(
            play([("FIGHT", "chaos"), ("VICTORY", None)]), ("VICTORY", ["field_skill"])
        )
        self.assertEqual(
            play(
                [("FIGHT", x) for x in ("blade", "blade", "blade", "blade", "chaos")]
                + [("VICTORY", None)]
            ),
            ("VICTORY", ["nte_chain", "nte_extend", "field_skill"]),
        )

    def test_truncated_opening_cannot_consume_the_whole_attack_budget(self):
        p = Opener()
        receipt = NS(state="SENT", action="nte_chain")
        p.sent("nte_chain", "blade", receipt, taps=3)
        self.assertEqual(p.propose("blade", 1), "nte_chain")
        p.sent("nte_chain", "blade", receipt, taps=4)
        self.assertEqual(p.propose("chaos", 2), "field_skill")
        p.sent("nte_chain", "blade", receipt, taps=6)
        self.assertIsNone(p.propose("blade", 3))

    def test_no_blind_cast_and_no_duplicate_second_skill(self):
        p = Opener()
        self.assertIsNone(p.propose(None, 1))
        self.assertEqual(p.propose("blade", 1), "nte_chain")
        for op in ("nte_chain", "nte_extend"):
            p.sent(op, "blade", NS(state="SENT", action=op))
        self.assertIsNone(p.propose("blade", 2))
        self.assertEqual(p.propose("chaos", 2), "field_skill")
        receipt = NS(state="SENT", action="field_skill", completed_ns=4)
        p.sent("field_skill", "chaos", receipt)
        self.assertNotEqual(p.propose("chaos", 5), "field_skill")
        self.assertIsNone(p.propose(None, 6_000_000_004))
        p.sent("field_skill", "extinction", receipt)
        self.assertIsNone(p.propose("extinction", 6))
        with self.assertRaises(LaunchError):
            p.sent("nte_chain", "blade", receipt)

    def test_burst_checks_foreground_scene_and_slot_before_renewing(self):
        for game, fg, scene, slot, icon, keep in [
            ("nte", True, "FIGHT", True, "blade", True),
            ("nte", True, "FIGHT", True, "chaos", False),
            ("nte", True, "FIGHT", False, "blade", False),
            ("nte", True, "VICTORY", True, None, False),
            ("nte", False, "FIGHT", True, None, False),
            ("wuthering", True, "FIGHT", True, None, False),
        ]:
            s = Mock(last=sample(10, game="nte"))
            s.camera.read.return_value = sample(11, game=game, is_foreground=fg)
            s.vision.read.return_value = scene
            s.vision.active_slot.return_value = slot
            burst = Burst(s, Mock())
            with patch("apps.nte.canhong.cue", return_value=icon):
                self.assertTrue(burst.sustain())
                self.assertEqual(burst.sustain(), keep)

    def test_restrict_operations_and_settling_exception(self):
        for op in ("nte_chain", "nte_extend"):
            f = sample(1, game="nte")
            c = Command.for_frame(f, op)
            self.assertIsNone(c.point(f))
            with self.assertRaises(LaunchError):
                InputController(load_profile("nte")).perform(f, c)
            with self.assertRaises(LaunchError):
                c.point(replace(f, window=replace(f.window, game="wuthering")))
            receipt = NS(action=op, completed_ns=1)
            self.assertIsNone(transition_rejection("FIGHT", 10, receipt, None))
            for scene in ("VICTORY", "LOOT", "PAY", "WORLD"):
                self.assertEqual(transition_rejection(scene, 10, receipt, None), "settling")
