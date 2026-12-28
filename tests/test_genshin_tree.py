"""Offline steering tests. No game, downloaded models, or archived data required."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.tracking import TrackingController

from visual_processing.games.genshin_domain import fast_tree
from visual_processing.games.genshin_tree import BetterGITree, column_features


class TreeBenchmark(TestCase):
    def test_rgb_padding_top_detection_and_coordinate(self):
        detector = BetterGITree.__new__(BetterGITree)
        detector.name = "images"
        detector.model = Mock()
        output = np.zeros((1, 5, 8400), np.float32)
        output[0, :, 1] = (160, 220, 64, 80, 0.7)
        output[0, :, 2] = (480, 325, 90, 250, 0.9)
        detector.model.run.return_value = [output]
        im = np.full((1080, 1920, 4), [0, 0, 255, 255], np.uint8)
        self.assertEqual(detector(im), 720)
        a = detector.model.run.call_args.args[1]["images"]
        np.testing.assert_array_equal(a[0, :, 140, 0], [1.0, 0.0, 0.0])
        self.assertFalse(a[:, :, :140].any())
        self.assertFalse(a[:, :, 500:].any())
        output[0, 4, :] = 0.2
        self.assertIsNone(detector(im))

    def test_features_ignore_alpha_and_reject_unscaled_input(self):
        im = np.zeros((1080, 1920, 4), np.uint8)
        im[0:252, 380:490, :3] = 198
        np.testing.assert_allclose(column_features(im), column_features(im[:, :, :3]), atol=1e-5)
        with self.assertRaises(ValueError):
            column_features(im[:360])

    def test_new_locator_cannot_override_not_clear_modal_or_prompt(self):
        model = Mock()
        locate = Mock(return_value=480)
        im = np.zeros((1080, 1920, 3), np.uint8)
        for key in ("EXIT", "ABORT", "TREE", None):
            model.after_clear.return_value = bool(key)
            model.match.side_effect = lambda im, k, v: k == key
            self.assertIsNone(fast_tree(model, im, 2, locator=locate))
        locate.assert_not_called()

    def test_direction_disagreement_brakes_before_detail(self):
        pair = [SimpleNamespace(pixels=None) for _ in range(2)]
        tracker = TrackingController("genshin")
        model = Mock()
        model.after_clear.return_value = True
        model.match.return_value = False
        with (
            patch("visual_processing.games.genshin_domain.matches", return_value=False),
            patch("visual_processing.games.genshin_domain.tree_panel", return_value=None),
            patch("apps.genshin.domain.approach", return_value=None) as detail,
        ):
            self.assertEqual(
                tracker.genshin(model, pair, 1, locator=Mock(side_effect=[300, 630])), (None, None)
            )
            detail.assert_called_once()
        self.assertEqual(tracker.level, "L3")
