"""Synthetic UI geometry and optional whole-frame replay. Never dispatch input."""

import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from tests.test_visual_control import cv2, np
from visual_processing.l3_ocr import LocalLines, bounds
from visual_processing.observation import Reader
from visual_processing.ocr_line import LineReading


@skipIf(cv2 is None, "needs capture dependencies")
class LocatedLines(TestCase):
    def setUp(self):
        self.im = np.zeros((1080, 1920, 4), np.uint8)
        self.obs = Obj(frame=Obj(pixels=self.im), evidence={})
        self.reader = Reader(self.obs, None, line_ocr=True)

    def test_low_score_preserved_as_evidence_only(self):
        with patch("visual_processing.l3_ocr.recognizer") as model:
            model.return_value.recognize.return_value = LineReading("123", 0.54)
            self.assertFalse(LocalLines(self.reader).read("balance", (1, 2, 43, 20)))
            data = self.obs.evidence["l3_ocr"]["lines"]["balance"]
            self.assertEqual(data["text"], "123")
            self.assertEqual(data["crop"], [0, 0, 49, 26])
            self.assertFalse(data["accepted"])

    def test_no_recognizer_on_lower_level_or_missing_model(self):
        with patch("visual_processing.l3_ocr.recognizer") as model:
            self.assertIsNone(LocalLines(Reader(self.obs, None)).model)
            model.assert_not_called()
            model.return_value = None
            self.assertFalse(LocalLines(self.reader).read("label", (3, 2, 50, 20)))
            self.assertEqual(self.obs.evidence["l3_ocr"]["method"], "unavailable")

    def test_bounds_follow_pixels_and_reject_noise(self):
        mask = self.im[:38, :220, 0]
        self.assertIsNone(bounds(mask, (13, 45)))
        mask[6:29, 25:94] = 1
        mask[10:28, 112:192] = 1
        self.assertEqual(bounds(mask, (13, 45), gap=10), (38, 51, 107, 74))

    def test_crystal_follows_add_control_rejects_green_or_ambiguous(self):
        from visual_processing.games.waveplate_ocr import crystal_anchor

        def plus(x, y):
            self.im[y - 11 : y + 12, x - 1 : x + 2, :3] = 255
            self.im[y - 1 : y + 2, x - 11 : x + 12, :3] = 255

        plus(1472, 55)
        self.im[47:64, 1214:1233, :3] = (60, 220, 60)
        self.assertIsNone(crystal_anchor(self.im))
        self.im[47:64, 1214:1233, :3] = (176, 220, 70)
        self.assertEqual(crystal_anchor(self.im), (1472, 55))
        plus(1770, 66)
        self.im[55:76, 1512:1530, :3] = (176, 220, 70)
        self.assertIsNone(crystal_anchor(self.im))

    def test_plain_value_or_current_capacity_only(self):
        from visual_processing.games.waveplate_ocr import parse_balance

        for number in (0, 9, 223, 240):
            for suffix in ("", "/240"):
                self.assertEqual(parse_balance(str(number) + suffix), number)
        for bad in ("", "245", "01", "0/180", "/240", "80.0", "12/24", "12/2400"):
            self.assertIsNone(parse_balance(bad))

    def test_relic_does_not_override_a_conflicting_stat(self):
        from visual_processing.games.relic_ocr import reconcile

        facts = {
            "slot": "手部",
            "level": 0,
            "main": "攻击力56",
            "substats": ["生命值42"] * 4,
        }
        text = {
            "slot_level": "脚部+0",
            "stats": ["攻击力50", None, None, None, None],
            "scores": {},
        }
        self.assertEqual(reconcile(facts, text, Mock(), self.im, 0), ["slot_level", "stat0"])
        self.assertEqual(facts["main"], "攻击力56")

    def test_install_rejects_unknown_weights(self):
        from scripts.setup_l3_ocr import install

        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "unknown.onnx"
            src.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                install(src)

    def test_qt_and_inference_import_orders_in_clean_processes(self):
        from visual_processing.l3_ocr import DEFAULT

        if not (DEFAULT.is_file() and find_spec("PyQt5") and find_spec("onnxruntime")):
            self.skipTest("optional local runtime and GUI required")
        qt = "from PyQt5 import QtCore, QtWidgets, QtSvg"
        vp = "from visual_processing.l3_ocr import recognizer; model = recognizer(); assert model"
        infer = "import numpy as np; model.recognize(np.zeros((30,60,3), np.uint8), compact=True)"
        for steps in ((qt, vp), (vp, qt)):
            with self.subTest(first=steps[0]):
                subprocess.run(
                    [sys.executable, "-B", "-c", "\n".join([*steps, infer])],
                    cwd=Path(__file__).resolve().parents[1],
                    check=True,
                    timeout=30,
                )

    def test_low_score_slot_or_other_glyph_is_not_rescued(self):
        from visual_processing.games.relic_model import Classifier
        from visual_processing.games.relic_ocr import reconcile

        model = Mock(spec=Classifier)
        facts = {
            "slot": None,
            "level": None,
            "main": "攻击力56",
            "substats": ["生命值42"] * 4,
        }
        words = {
            "slot_level": "手部+0",
            "stats": [None] * 5,
            "scores": {"slot_level": 0.81},
        }
        reconcile(facts, words, model, self.im, 0)
        model.predict.assert_not_called()
        words["scores"]["slot_level"] = 0.99
        model.predict.return_value = ({**facts, "slot": "脚部", "level": 0}, {})
        reconcile(facts, words, model, self.im, 0)
        self.assertIsNone(facts["level"])
        self.assertIsNone(facts["slot"])

    def test_a_different_reward_prompt_does_not_prove_monthly(self):
        from visual_processing.games.waveplate_ocr import prompt

        with (
            patch(
                "visual_processing.games.waveplate_ocr.prompt_box",
                return_value=(10, 10, 100, 35),
            ),
            patch("visual_processing.l3_ocr.recognizer") as model,
        ):
            model.return_value.recognize.return_value = LineReading("点击空白处继续", 1.0)
            self.assertFalse(prompt(self.reader, "monthly_card"))
            self.assertEqual(prompt(self.reader, "monthly_received"), "点击空白处继续")
