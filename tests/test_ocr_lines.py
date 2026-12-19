"""Offline tests of the line benchmark. No weights or external OCR services."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from tests.test_visual_control import np
from visual_processing.ocr_line import OnnxLine


class LineBenchmark(unittest.TestCase):
    def test_ctc_collapse_blanks_and_reference_width(self):
        model = OnnxLine.__new__(OnnxLine)
        model.symbols = ["", "+", "0", " "]
        model.input = "image"
        # Repeated tokens with an intervening blank are two different digits.
        scores = np.eye(4, dtype=np.float32)[[0, 1, 1, 2, 0, 2, 2]]
        model.model = SimpleNamespace(run=Mock(return_value=[scores[None]]))
        image = np.zeros((32, 44, 4), np.uint8)
        for compact, width in ((True, 96), (False, 320)):
            reading = model.recognize(image, compact=compact)
            self.assertEqual((reading.text, reading.score), ("+00", 1))
            self.assertEqual(model.model.run.call_args.args[1]["image"].shape, (1, 3, 48, width))
        model.model.run.return_value = [scores[None, :1]]
        self.assertIsNone(model.recognize(image).score)
        with self.assertRaises(ValueError):
            model.recognize(image[:0])
