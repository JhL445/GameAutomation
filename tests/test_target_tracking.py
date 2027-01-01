"""No desktop, channel, input or recording dependencies."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.combo_library import Combo, HUMAN
from apps.genshin.domain import Rotation
from apps.human_rotation import Feedback
from apps.target_tracking import TargetTrackingController as Controller

from visual_processing.games.combat_targets import Sight, observe
from visual_processing.games.genshin_targets import Gauge

EMPTY = Sight()
LEFT = Sight(pointer=(498, 645))
RIGHT = Sight(pointer=(1410, 648))
NEAR = Sight(bar=(943, 336, 99))
FAR = Sight(bar=(960, 273, 87))


def pair(t=1, session="arena", delta=1, gap=50_000_000):
    return [
        NS(
            session_id=session,
            frame_id=t + i * delta,
            captured_ns=t * 100_000_000 + i * gap,
            pixels=None,
        )
        for i in (0, 1)
    ]


class TargetTracking(TestCase):
    def test_only_post_receipt_frames_same_session_and_fight(self):
        tracker = Controller("genshin")
        with patch("apps.target_tracking.observe", return_value=NEAR) as see:
            for scene in ("CLEAR", "START", "ECHO", "DOWN", "UNKNOWN", "LOOT"):
                self.assertEqual(tracker.paired(pair(), scene=scene).phase, "STOP")
            self.assertEqual(tracker.paired(pair(), scene="FIGHT", ready=False).phase, "DEFER")
            see.assert_not_called()
            decision = tracker.paired(pair(), scene="FIGHT")
            self.assertEqual(decision.phase, "COMBO")
            tracker.sent(decision, 170_000_000)
            for frames in (pair(), pair(2, "new"), pair(2, delta=2), pair(2, gap=451_000_000)):
                self.assertEqual(tracker.paired(frames, scene="FIGHT").phase, "STOP")
            self.assertEqual(see.call_count, 2)
            self.assertEqual(tracker.sights, ())
            with self.assertRaises(ValueError):
                tracker.sent(decision, 170_000_000)

    def test_latest_stream_can_skip_numbers_not_time(self):
        t = Controller("wuthering")
        with patch("apps.target_tracking.observe", return_value=NEAR):
            self.assertEqual(t.paired(pair(delta=3), scene="FIGHT").phase, "COMBO")
            for p in (pair(delta=0), pair(delta=-1), pair(delta=2, gap=221_000_000)):
                self.assertEqual(t.paired(p, scene="FIGHT").phase, "STOP")

    def test_lock_receipt_does_not_prove_lock(self):
        t = Controller("wuthering", middle_bound=True)
        op = t.plan(EMPTY, EMPTY, 1)
        self.assertEqual((op.operation, t.locks), ("wu_lock", 0))
        t.sent(op, 10)
        self.assertNotEqual(t.plan(LEFT, LEFT, 30).operation, "wu_lock")
        self.assertEqual(t.plan(LEFT, LEFT, 900_000_000).operation, "wu_strafe_left")
        locked = Sight(marker=(960, 480))
        self.assertEqual(t.plan(locked, locked, 9_000_000_000).reason, "locked")
        self.assertIsNone(t.plan(locked, NEAR, 9_000_000_000).operation)
        again = t.plan(LEFT, LEFT, 9_000_000_000)
        self.assertEqual(again.reason, "reacquire")
        t.sent(again, 9_000_000_100)
        self.assertNotEqual(t.plan(LEFT, LEFT, 20_000_000_000).operation, "wu_lock")

    def test_wu_group_bearing_and_swap(self):
        t = Controller("wuthering")
        for other, expected in [
            (Sight(bar=(798, 296, 91)), "wu_advance"),
            (Sight(bar=(415, 296, 93)), None),
        ]:
            self.assertEqual(t.plan(FAR, other, 100, planned="wu_pair").operation, expected)
        self.assertEqual(t.plan(LEFT, LEFT, 100, ready=False).phase, "DEFER")
        self.assertEqual(t.plan(LEFT, LEFT, 100).operation, "wu_strafe_left")

    def test_gallery_steps_only_after_success_or_skip_on_close(self):
        t = Controller("nte", entry_lane=True)
        walk = t.plan(FAR, FAR, 1)
        self.assertEqual((walk.operation, t.steps), ("field_walk", 0))
        self.assertEqual(t.plan(NEAR, NEAR, 2).phase, "COMBO")
        for n in range(3):
            step = t.plan(EMPTY, FAR, 100 + n * 10)
            self.assertEqual(step.operation, "field_walk")
            t.sent(step, 105 + n * 10)
        self.assertEqual(t.plan(EMPTY, EMPTY, 200).phase, "PROBE")
        self.assertEqual(t.plan(FAR, FAR, 200).phase, "COMBO")
        self.assertNotEqual(Controller("nte").plan(FAR, FAR, 1).operation, "field_walk")
        resumed = Controller("nte", entry_lane=True, mid_fight=True)
        self.assertEqual(resumed.plan(EMPTY, EMPTY, 300).phase, "FOLLOW")

    def test_gallery_prepared_opener_disarms_after_target_disappears(self):
        import time
        from apps.nte.canhong import run

        t = Controller("nte", entry_lane=True)
        t.steps = 3
        opener = t.plan(NEAR, NEAR, 10)
        s = NS(pair=pair(), state={}, submit=Mock(), vision=Mock(), controller=Mock())

        def change(_):
            s.pair = pair(3)
            return "FIGHT"

        s.observe = change
        with (
            patch("apps.nte.canhong.cue", return_value="blade"),
            patch("apps.nte.canhong.PreparedGesture", return_value=Mock(ready=True)),
            patch("apps.target_tracking.observe", return_value=EMPTY),
        ):
            self.assertEqual(
                run(s, lambda v, p: 2, time.monotonic() + 10, targets=t, opening=opener), "FIGHT"
            )
        s.submit.assert_not_called()
        self.assertFalse(t.started)
        self.assertEqual(t.last, 0)

    def test_loss_probe_and_recontact_at_next_segment(self):
        t = Controller("nte", mid_fight=True)
        for i, kind in enumerate(("FOLLOW", "FOLLOW", "PROBE")):
            d = t.plan(EMPTY, EMPTY, 10 * i + 1)
            self.assertEqual(d.phase, kind)
            t.sent(d, 10 * i + 3)
        self.assertEqual(d.operation, "field_attack")
        d = t.plan(NEAR, NEAR, 40)
        self.assertEqual(d.phase, "COMBO")
        t.sent(d, 42)
        self.assertEqual(t.obscured, 0)

    def test_genshin_prefers_near_group_over_small_distant_center(self):
        t = Controller("genshin")
        far = Gauge(930, 305, 70, 70, 6)
        near = Gauge(1240, 161, 145, 262, 12)
        group = Sight(bar=far.bar, enemies=(far, near))
        plan = t.plan(group, group, 1, planned="field_skill")
        self.assertEqual((plan.focus.enemy, plan.focus.band, plan.phase), (near, "near", "COMBO"))
        self.assertEqual(plan.log()["focus"]["matched"], 2)

    def test_hysteresis_releases_on_camera_change_and_does_not_pair_unrelated_targets(self):
        t = Controller("genshin")
        a, b = (Gauge(x, 170, 120, 156, 9) for x in (770, 1110))
        one = Sight(bar=a.bar, enemies=(a,))
        other = Sight(bar=b.bar, enemies=(b,))
        both = Sight(bar=b.bar, enemies=(b, a))
        self.assertEqual(t.plan(one, other, 50).phase, "PROBE")
        t.sent(t.plan(one, one, 51), 100)
        self.assertEqual(t.plan(both, both, 150).focus.enemy, a)
        self.assertEqual(t.plan(both, both, 2_000_000_100).focus.enemy, b)
        t.sent(t.plan(LEFT, LEFT, 160), 170)
        self.assertIsNone(t.focus)

    def test_far_requires_second_observation_after_receipt_and_stops_after_one_walk(self):
        far = Gauge(960, 285, 74, 84, 6)
        v = Sight(bar=far.bar, enemies=(far,))
        t = Controller("genshin", mid_fight=True)

        def action(ns, op="gi_pair"):
            return t.plan(v, v, ns, planned=op)

        self.assertIsNone(action(1).operation)
        t.sent(action(1), 10)
        self.assertIsNone(action(20, "field_burst").operation)
        self.assertEqual(action(20).operation, "field_walk")
        t.sent(action(20), 30)
        t.sent(action(200_000_000), 250_000_000)
        self.assertIsNone(action(500_000_000).operation)
        edge = Gauge(190, 250, 46, 165, 9)
        e = Sight(bar=edge.bar, enemies=(edge,))
        self.assertEqual(
            t.plan(e, e, 600_000_000, planned="field_attack").operation, "field_fine_left"
        )
        self.assertIsNone(t.plan(e, e, 600_000_000, planned="gi_charge").operation)

    def test_occluded_elite_does_not_transfer_history_or_trigger_early_approach(self):
        t = Controller("genshin", mid_fight=True)

        def action(g, ns):
            v = Sight(bar=g.bar, enemies=(g,))
            return t.plan(v, v, ns, planned="gi_pair")

        near = Gauge(987, 194, 276, 296, 12)
        far = Gauge(1007, 305, 71, 83, 7)
        t.sent(action(near, 1), 10)
        one = action(far, 200_000_000)
        self.assertFalse(one.focus.retained)
        t.sent(one, 300_000_000)
        two = action(far, 1_000_000_000)
        self.assertTrue(two.focus.retained)
        self.assertIsNone(two.operation)
        t.sent(two, 1_100_000_000)
        self.assertEqual(action(far, 2_600_000_000).operation, "field_walk")

    def test_point_blank_elite_crosses_center_in_front_of_smaller_enemy(self):
        def scene(x, y, width):
            im = np.zeros((1080, 1920, 3), np.uint8)
            im[y : y + 20, x : x + width] = (90, 88, 253)
            im[290:298, 392:465] = (90, 88, 253)
            return observe("genshin", im)

        plan = Controller("genshin").plan(scene(912, 96, 431), scene(590, 18, 457), 1)
        self.assertEqual(plan.focus.band, "near")
        self.assertGreater(plan.focus.enemy.span, 410)
        self.assertEqual(plan.focus.matched, 2)

    def test_empty_track_recovers_center_even_at_low_health(self):
        im = np.zeros((1080, 1920, 3), np.uint8)
        im[136:147, 720:757] = (84, 85, 249)
        im[136:147, 757:928] = (49, 41, 85)
        bar = observe("genshin", im).enemies[0]
        self.assertTrue(818 <= bar.x <= 829)
        self.assertLess(bar.filled, 45)
        self.assertGreater(bar.span, 195)

    def test_genshin_no_toggle_no_turn_on_uncertain_cues(self):
        t = Controller("genshin", middle_bound=True)
        for a, b in [
            (NEAR, LEFT),
            (LEFT, RIGHT),
            (LEFT, EMPTY),
            (LEFT, Sight(split=True)),
            (LEFT, Sight(pointer=(520, 830))),
            (EMPTY, EMPTY),
        ]:
            self.assertEqual(t.plan(a, b, 5).operation, "field_attack")
        for i in range(3):
            seek = t.plan(RIGHT, RIGHT, (i + 1) * 1_000_000_000)
            self.assertEqual(seek.operation, "field_right")
            t.sent(seek, (i + 1) * 1_000_000_000 + 10)
        self.assertNotEqual(t.plan(RIGHT, RIGHT, 5_000_000_000).operation, "field_right")
        t.sent(t.plan(NEAR, NEAR, 6_000_000_000), 6_000_000_100)
        self.assertEqual(t.plan(LEFT, LEFT, 7_000_000_000).operation, "field_left")

    def test_genshin_reacquire_preserves_skill_then_swap(self):
        r = Rotation("test")
        combo = Combo(
            "fixture",
            HUMAN["steel"],
            (("FIGHT", 1, "field_skill", 0.18), ("FIGHT", 1, "field_2", 0.16)),
            "fixture",
            approved=False,
        )
        r.policy = Feedback(combo)
        model, trace = NS(slot=lambda im: 1), Mock()
        with patch("apps.target_tracking.observe", side_effect=[LEFT, LEFT, NEAR, NEAR]) as sense:
            self.assertEqual(r.tracked(model, pair(), trace)[0], "field_left")
            self.assertEqual(
                [s["pointer"] for s in trace.append.call_args.kwargs["sights"]],
                [LEFT.pointer, LEFT.pointer],
            )
            r.sent(170_000_000)
            self.assertEqual(r.policy.cursor, 0)
            self.assertEqual(r.tracked(model, pair(4), trace)[0], "field_skill")
            r.sent(490_000_000)
            self.assertEqual(r.policy.cursor, 1)
            self.assertEqual(r.tracked(model, pair(7), trace)[0], "field_2")
            self.assertEqual(sense.call_count, 4)

    def test_low_hp_track_rejects_red_flecks_and_player_health(self):
        im = np.zeros((1080, 1920, 4), np.uint8)
        im[928:937, 740:952, :3] = (66, 64, 245)
        im[67:79, 765:797, :3] = (72, 70, 251)
        self.assertIsNone(observe("genshin", im).bar)
        im[67:79, 797:935, :3] = (60, 51, 92)
        self.assertIsNotNone(observe("genshin", im).bar)
        self.assertEqual(observe("genshin", im), observe("genshin", im[:, :, :3].copy()))
        with self.assertRaises(ValueError):
            observe("genshin", im[:600])

    def test_genshin_after_turn_clipping_and_partial_flash(self):
        im = np.zeros((1080, 1920, 3), np.uint8)
        im[105:118, :17] = (90, 90, 253)
        self.assertIsNone(observe("genshin", im).bar)
        im[105:118, 61:171] = (68, 53, 92)
        self.assertLess(observe("genshin", im).bar[0], 20)
        im[:] = 0
        im[245:259, 868:906] = (86, 88, 245)
        im[245:250, 906:1022] = (48, 42, 86)
        im[250:259, 906:1022] = (241, 245, 250)
        self.assertIsNotNone(observe("genshin", im).bar)
        im[248:250, 906:1022] = 255
        self.assertIsNone(observe("genshin", im).bar)

    def test_steel_postpones_jpeg_but_keeps_both_pairs_even_on_stale_press(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import time
        from ext_intf import LaunchError
        from ext_intf.control import Command, Receipt
        from tests.test_observation import sample
        from visual_processing.demonstration import Trace, events

        pixels = np.zeros((1080, 1920, 4), np.uint8)
        with TemporaryDirectory() as directory:
            for denied in (True, False):
                trace = Trace(Path(directory) / str(denied), "genshin", source="local")
                for i in (1, 2):
                    trace.record(sample(i, pixels=pixels, game="genshin"))
                first, last = (sample(i, pixels=pixels, game="genshin") for i in (3, 4))

                def send(frame, command):
                    self.assertEqual(trace.count, 2)
                    self.assertIs(frame, last)
                    if denied:
                        raise LaunchError("STALE_FRAME", "expired")
                    return Receipt(
                        frame.session_id,
                        frame.frame_id,
                        command.operation,
                        time.perf_counter_ns(),
                        False,
                    )

                sender = Mock(perform=Mock(side_effect=send))

                def submit(op, a=first):
                    return trace.send_burst(
                        sender, Command.for_frame(last, op), "practice.combat", a, last, None
                    )

                with self.assertRaises(LaunchError):
                    submit("field_attack")
                with self.assertRaises(LaunchError):
                    submit("gi_triple", trace.previous)
                sender.perform.assert_not_called()
                if denied:
                    with self.assertRaises(LaunchError):
                        submit("gi_triple")
                else:
                    self.assertEqual(submit("gi_triple").frame_id, 4)
                with self.assertRaises(LaunchError):
                    submit("gi_triple")
                sender.perform.assert_called_once()
                rows = events(trace.directory)
                self.assertEqual(
                    [e["frame"]["frame_id"] for e in rows if e["event"] == "frame"], [1, 2, 3, 4]
                )
                self.assertEqual(rows[-1]["event"], "error" if denied else "receipt")
                self.assertLess(rows[-2]["dispatch_ns"], rows[-3]["at_ns"])
