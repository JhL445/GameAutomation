"""Offline tree steering: prompt priority, temporal consistency and controller hysteresis."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.genshin.tree_tracking import (
    StepClock,
    TreeApproach,
    TreeRunner,
    installed_axis,
    steer_axis,
)
from scripts.train_genshin_tree import augmented_strips
from visual_processing.games.genshin_rewards import Cue
from visual_processing.games.genshin_tree import AxisEvidence, FusedTree, prompt_onset


def view(i):
    return NS(
        session_id="same",
        frame_id=i,
        captured_ns=i * 250_000_000,
        pixels=np.zeros((1080, 1920, 4), np.uint8),
    )


class TreePilotTests(TestCase):
    def setUp(self):
        self.model = Mock()
        self.model.after_clear.return_value = True
        self.model.match.return_value = False
        self.tracker = Mock()
        self.tracker.genshin.return_value = None, Cue("TRUNK", value="field_walk")
        self.tracker.settle.return_value = 0.18
        self.locator = Mock()
        self.approach = TreeApproach(self.locator, self.tracker)
        self.pair = view(2), view(3)

    def step(self, x, y, *, near=False):
        self.locator.detect.side_effect = [AxisEvidence(z, "test", 0.9, near) for z in (x, y)]
        with (
            patch("apps.genshin.tree_tracking.prompt_onset", return_value=False),
            patch("apps.genshin.tree_tracking.matches", return_value=False),
        ):
            return self.approach.propose(self.model, self.pair, 0, ("断钢", "IV"))[1]

    def test_only_verified_login_can_wait_through_wgc_stall(self):
        from apps.sweep_routes import _waiting_for_login

        for game in ("genshin", "wuthering"):
            entry = NS(sent={game})
            self.assertTrue(_waiting_for_login(game, entry, NS(state="SENT")))
            self.assertFalse(_waiting_for_login(game, entry, NS(state="UNKNOWN")))
            self.assertFalse(_waiting_for_login(game, entry, None))
            entry.sent.add("blessing")
            self.assertFalse(_waiting_for_login(game, entry, NS(state="SENT")))

    def test_mixed_or_old_frames_rejected(self):
        self.pair[0].session_id = "other"
        self.assertIsNone(self.step(450, 456))
        self.pair[0].session_id = "same"
        self.approach.completed("field_walk", 400_000_000)
        self.assertIsNone(self.step(450, 456))
        self.locator.detect.assert_not_called()

    def test_agreement_before_motion(self):
        self.assertIsNone(self.step(None, 480))
        self.assertIsNone(self.step(320, 640))
        self.assertIsNone(self.step(361, 435))
        self.assertEqual(self.step(438, 514).value, "field_walk")
        self.assertEqual(self.step(298, 280).value, "field_fine_left")
        self.assertEqual(self.step(775, 802).value, "field_right")
        self.assertIsNone(self.step(None, None))

    def test_ramp_requires_recent_tree_and_two_matching_light_pairs(self):
        with patch(
            "visual_processing.games.genshin_domain.distant_stairs", return_value=300
        ) as lamps:
            self.assertIsNone(self.step(None, None))
            self.approach.last_tree_ns = 1
            cue = self.step(None, 510)
            self.assertEqual((cue.kind, cue.value), ("STAIRS", "field_fine_left"))
            lamps.side_effect = [300, None]
            self.assertIsNone(self.step(None, None))
            lamps.side_effect = [300, 412]
            self.assertIsNone(self.step(None, None))
            self.pair = view(21), view(22)
            self.assertIsNone(self.step(None, None))

    def test_railing_requires_two_actual_stalled_walks_and_one_correction(self):
        for i, result in enumerate(
            (
                "field_walk",
                "field_walk",
                "field_fine_right",
                "field_walk",
                "field_walk",
                "field_walk",
            )
        ):
            self.pair = view(4 * i + 2), view(4 * i + 3)
            for f in self.pair:
                f.pixels[:, 960:] = 200
            # Unsent proposals cannot count as another stationary step.
            for _ in range(2):
                cue = self.step(523, 525, near=True)
                self.assertEqual(cue.value, result)
            self.approach.completed(result, self.pair[1].captured_ns + 1)
        self.assertTrue(self.approach.nudged)

    def test_modal_never_becomes_walk(self):
        self.model.match.side_effect = lambda im, k, t: k == "RESIN"
        self.assertIsNone(self.step(480, 480))
        self.locator.detect.assert_not_called()
        self.model.match.return_value = False
        self.model.match.side_effect = None
        self.model.after_clear.return_value = False
        self.assertIsNone(self.step(480, 480))
        self.locator.detect.assert_not_called()

    def test_fading_prompt_vetoes_both_legacy_and_new_walk(self):
        with (
            patch("apps.genshin.tree_tracking.prompt_onset", side_effect=[False, True]),
            patch("apps.genshin.tree_tracking.matches", return_value=False),
        ):
            self.assertEqual(self.approach.propose(self.model, self.pair, 0, None), (None, None))
        self.locator.detect.assert_not_called()
        self.assertTrue(self.tracker.genshin.call_args.kwargs["force"])
        self.tracker.genshin.return_value = None, Cue("IN_RANGE")
        with patch("apps.genshin.tree_tracking.prompt_onset", return_value=True):
            self.assertEqual(
                self.approach.propose(self.model, self.pair, 1, None)[1].kind, "IN_RANGE"
            )

    def test_yellow_strip_is_only_a_brake(self):
        im = self.pair[0].pixels
        with patch("visual_processing.games.genshin_tree.interaction_visible", return_value=False):
            self.assertFalse(prompt_onset(self.model, im))
            im[514:561, 1184:1348, :3] = [120, 231, 245]
            self.assertTrue(prompt_onset(self.model, im))

    def test_brake_runs_between_full_decisions(self):
        clock = StepClock()
        self.assertEqual(clock.tick(0, False), "decide")
        self.assertEqual(clock.tick(200_000_000, False), "observe")
        self.assertEqual(clock.tick(250_000_000, True), "brake")
        self.assertEqual(clock.tick(550_000_000, False), "brake")
        clock.verified_absent(600_000_000)
        self.assertEqual(clock.tick(800_000_000, False), "observe")
        self.assertEqual(clock.tick(1_100_000_000, False), "decide")

    def test_runner_gates_motion_until_prompt_verified(self):
        report, trace, session = {}, Mock(), Mock()
        with patch("apps.genshin.tree_tracking.installed_axis", return_value=(Mock(), "axis_v2")):
            runner = TreeRunner(self.model, self.tracker, report)
        runner.pilot.locator = self.locator
        session.pair.side_effect = [self.pair, (view(3), view(4)), (view(4), view(5))]
        with patch("apps.genshin.tree_tracking.prompt_onset", return_value=False) as prompt:
            runner.observe(session, None)
            arrived = runner.observe(session, None)
            self.assertEqual(report["tree_tracking"]["observations"], 1)
            runner.completed("field_walk", arrived[0].captured_ns)
            self.assertEqual(runner.decide(arrived, 1, None, trace), (None, None))
            self.assertEqual(runner.pilot.reason, "fresh_pair")
            session.pair.side_effect = [(view(5), view(6))]
            prompt.return_value = True
            pair = runner.observe(session, None)
            self.assertEqual(runner.decide(pair, 1, None, trace), (None, None))
            self.assertEqual(report["tree_tracking"]["brakes"], 1)
            self.tracker.genshin.return_value = None, Cue("IN_RANGE")
            self.assertEqual(runner.decide(pair, 1, None, trace)[1].kind, "IN_RANGE")
        self.locator.detect.assert_not_called()

    def test_runner_post_interaction_requires_panel(self):
        with (
            patch("apps.genshin.tree_tracking.installed_axis", return_value=(Mock(), "axis_v2")),
            patch("apps.genshin.tree_tracking.prompt_onset", return_value=False),
        ):
            runner = TreeRunner(self.model, self.tracker, {})
            runner.pilot.locator = self.locator
            self.assertEqual(runner.decide(self.pair, 2, None, Mock(), verify=True), (None, None))
            self.tracker.genshin.return_value = Cue("DOUBLE", value=80), None
            self.assertEqual(runner.decide(self.pair, 2, None, Mock(), verify=True)[0].value, 80)
            self.locator.detect.assert_not_called()

    def test_steel_navigation_hint_does_not_leak_to_winter(self):
        from apps.domain_practice import practice_goal

        self.assertIn(
            "妄念的创痕", practice_goal("genshin", {"practice_domain": ["weapon", "断钢", "IV"]})
        )
        self.assertNotIn(
            "妄念的创痕", practice_goal("genshin", {"practice_domain": ["artifact", "冬隙", "IV"]})
        )

    def test_setup_requires_facing_away_on_two_frames(self):
        from scripts.genshin_practice import offscreen_setup
        from apps.field_routine import Review

        with (
            patch("scripts.genshin_practice.tree_panel", return_value=None),
            patch("visual_processing.games.genshin_tree.prompt_onset", return_value=False) as onset,
            patch("visual_processing.games.genshin_domain.view_heading") as heading,
        ):
            state = {}
            heading.side_effect = [21, 22, 342, 345, None, 180, 130, 132]
            self.assertEqual(offscreen_setup(self.model, self.pair, state), "field_right")
            self.assertEqual(offscreen_setup(self.model, self.pair, state), "field_left")
            self.assertEqual(offscreen_setup(self.model, self.pair, state), "wait")
            self.assertNotIn("start_frame", state)
            self.assertEqual(offscreen_setup(self.model, self.pair, state), "ready")
            self.assertEqual(state["start_frame"], 3)
            heading.side_effect = [20, 20]
            with self.assertRaisesRegex(Review, "setup_limit"):
                offscreen_setup(self.model, self.pair, {"turns": 9})
            onset.return_value = True
            self.assertEqual(offscreen_setup(self.model, self.pair, {}), "wait")

    def test_unknown_weights_do_not_load(self):
        path = Mock()
        path.read_bytes.return_value = b"not a model"
        self.assertEqual(installed_axis(path), (None, "unapproved"))
        path.read_bytes.side_effect = FileNotFoundError()
        self.assertEqual(installed_axis(path), (None, "missing"))

    def test_minor_overshoot_does_not_reverse(self):
        self.assertEqual(steer_axis(584), "field_fine_right")
        self.assertEqual(steer_axis(584, "field_fine_left"), "field_walk")
        self.assertEqual(steer_axis(605, "field_fine_left"), "field_fine_right")

    def test_synthetic_strips_are_reproducible(self):
        frame = self.pair[0].pixels
        a, b = [list(augmented_strips(frame, np.random.default_rng(5), 3)) for _ in range(2)]
        self.assertEqual(len(a), 4)
        np.testing.assert_array_equal(a, b)
        self.assertFalse(a[0].any())
        self.assertTrue(a[1].any())

    def test_consensus_can_rescue_a_weak_wrong_peak(self):
        net = Mock(threshold=0.55)
        net.peak.return_value = 800, 0.59
        with (
            patch("visual_processing.games.genshin_domain.near_trunk", return_value=None),
            patch("visual_processing.games.genshin_domain.pale_trunk", return_value=240),
            patch("visual_processing.games.genshin_domain.gateway", return_value=230),
        ):
            self.assertEqual(FusedTree(net, self.model)(self.pair[0].pixels), 235)
