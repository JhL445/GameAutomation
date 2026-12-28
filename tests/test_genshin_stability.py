"""Bounded focus return, interrupted combo segments and steering-only snow cues."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import numpy as np

from apps.genshin.stability import StableForeground, interrupted_attack
from ext_intf import LaunchError
from visual_processing.games.genshin_domain import near_trunk, fast_tree


def sample(i, foreground=False):
    return NS(
        origin="WGC",
        frame_id=i,
        session_id="s",
        captured_ns=i * 100_000_000,
        input_ready=True,
        window=NS(game="genshin", is_foreground=foreground),
    )


class Stability(TestCase):
    def test_only_shell_can_be_asked_and_capture_must_settle(self):
        ctrl = Mock()
        gate = StableForeground(ctrl, {})
        with (
            patch("apps.genshin.stability.desktop_free", return_value=True),
            patch("time.monotonic", side_effect=[0, 0.1, 0.24, 0.4, 0.5, 0.6]),
        ):
            self.assertFalse(gate.admit(sample(1)))
            self.assertFalse(gate.admit(sample(2)))
            ctrl.request_foreground.assert_not_called()
            self.assertFalse(gate.admit(sample(3)))
            ctrl.request_foreground.assert_called_once()
            self.assertFalse(gate.admit(sample(4, True)))
            self.assertFalse(gate.admit(sample(5, True)))
            self.assertTrue(gate.admit(sample(6, True)))

    def test_other_app_or_pending_payment(self):
        for report in ({}, {"pending": "resin"}):
            gate = StableForeground(Mock(), report)
            with (
                patch("apps.genshin.stability.desktop_free", return_value=False),
                patch("time.monotonic", side_effect=[0, 0.2, 2.8]),
            ):
                self.assertFalse(gate.admit(sample(1)))
                self.assertFalse(gate.admit(sample(2)))
                if not report.get("pending"):
                    with self.assertRaises(LaunchError):
                        gate.admit(sample(3))
            gate.ctrl.request_foreground.assert_not_called()

    def test_started_attack_is_never_resent(self):
        for pressed in (True, False):
            rotation = NS(
                policy=NS(cursor=1), pending=NS(index=1, operation="gi_pair"), steps=[1, 2, 3]
            )
            for op in ("field_interact", "click_element", "gi_series"):
                self.assertFalse(
                    interrupted_attack(rotation, op, {"operation": op, "pressed": True})
                )
            self.assertTrue(
                interrupted_attack(
                    rotation, "gi_pair", {"operation": "gi_pair", "pressed": pressed}
                )
            )
            self.assertEqual(rotation.policy.cursor, 2 if pressed else 1)
            self.assertIsNone(rotation.pending)

    def test_no_motion_under_modal_or_without_clear(self):
        im = np.zeros((1080, 1920, 3), dtype=np.uint8)
        im[:360, 860:1060] = [208, 202, 196]
        self.assertEqual(near_trunk(im), 480)
        v = Mock()
        v.after_clear.return_value = False
        self.assertIsNone(fast_tree(v, im, 4))
        v.after_clear.return_value = True
        v.match.return_value = True
        self.assertIsNone(fast_tree(v, im, 4))
        im[:360, 1250:1450] = [208, 202, 196]
        self.assertIsNone(near_trunk(im))


class Search(TestCase):
    def test_cone_uses_the_camera_not_an_arrow_or_a_flat_background(self):
        from visual_processing.games.genshin_domain import view_heading

        im = np.zeros((1080, 1920, 3), np.uint8)
        self.assertIsNone(view_heading(im))
        y, x = np.ogrid[-125:90, -168:102]
        direction = np.degrees(np.arctan2(y, x))
        for expected in (0, 73, 211, 359):
            im.fill(0)
            im[:215, :270][abs((direction - expected + 180) % 360 - 180) < 45] = 145
            im[115:136, 158:179] = 255
            angle = view_heading(im)
            self.assertIsNotNone(angle)
            self.assertLessEqual(abs((angle - expected + 180) % 360 - 180), 2)

    def test_sweep_does_not_reverse_even_at_zero_or_on_a_missing_cone(self):
        from apps.tracking import TrackingController
        from visual_processing.games.genshin_rewards import Cue

        track = TrackingController("genshin")
        frames = (NS(pixels=None), NS(pixels=None))
        domain = ("冬隙", "IV")
        scan = Cue("SCAN", value="field_right")
        with (
            patch("visual_processing.games.genshin_domain.fast_tree", return_value=None),
            patch("visual_processing.games.genshin_domain.tree_panel", return_value=None) as panel,
            patch("apps.genshin.domain.approach", return_value=scan) as reader,
            patch("visual_processing.games.genshin_domain.centered_stairs", return_value=True),
            patch("visual_processing.games.genshin_domain.view_heading") as heading,
        ):
            self.assertEqual(track.genshin(None, frames, 0, domain=("其他", "IV"))[1], scan)
            heading.assert_not_called()
            heading.side_effect = [75, 211]
            self.assertEqual(track.genshin(None, frames, 0, domain=domain)[1], scan)
            reader.return_value = Cue("TRUNK", value="field_walk")
            heading.side_effect = [73, 74, 52, 54, None, None, 359, 0, 338, 339]
            for _ in range(5):
                move = track.genshin(None, frames, 0, domain=domain)[1]
                self.assertEqual((move.kind, move.value), ("SCAN", "field_left"))
                reader.return_value = scan
            reader.return_value = Cue("IN_RANGE")
            self.assertEqual(track.genshin(None, frames, 1, domain=domain)[1].kind, "IN_RANGE")
            self.assertIsNone(track.scan_direction)
            panel.side_effect = [Cue("TREE_MENU"), None]
            self.assertIsNone(track.genshin(None, frames, 2, domain=domain)[1])
