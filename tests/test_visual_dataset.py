"""Exercise recording, annotation, holdout guards and replay without any live input."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipIf

from ext_intf import LaunchError, observe
from ext_intf.control import Receipt
from ext_intf.games import starrail
from ext_intf.trace import load_sample, record_frame, replay, save_trace
from scripts.visual_dataset import annotate, compare, evaluate, fit, record_transition, samples
from tests.test_observation import FakeOCR, sample, np


class CompareTest(TestCase):
    def test_only_selected_fields_and_explicit_nulls_but_all_list_items(self):
        delta = list(
            compare(
                {"cards": [{"p": 0, "value": None}]},
                {"cards": [{"p": False, "ignored": 1}, {}], "extra": True},
            )
        )
        self.assertEqual(
            [item["field"] for item in delta], ["cards.length", "cards.0.p", "cards.0.value"]
        )
        self.assertTrue(delta[-1]["missing"])


@skipIf(np is None, "Optional visual dependencies")
class DatasetTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "starrail"
        self.ocr = FakeOCR({starrail.HUD: ["状态效果"], starrail.AREA: ["朝露公馆"]})

    def frame(self, session, left=25, *, started=1.2, number=1):
        pixels = np.zeros((1080, 1920, 4), dtype=np.uint8)
        pixels[350:780, left : left + 450] = 233
        return replace(sample(number, pixels, process_started=started), session_id=session)

    def record(self, frame, scene="WORLD", split="train"):
        path = record_frame(frame, self.root)
        annotate(path, {"scene": scene}, author="codex", split=split, intent="OBSERVE")
        return path

    def test_raw_sample_is_not_a_prediction_and_old_prediction_is_dev_only(self):
        frame = self.frame("demo")
        path = record_frame(frame, self.root)
        item, replayed = load_sample(path)
        self.assertFalse({"scene", "facts", "evidence"} & set(item))
        self.assertEqual(list(samples(self.game, "train")), [])
        with self.assertRaises(LaunchError):
            record_frame(replayed, self.root)
        with self.assertRaises(LaunchError):
            asyncio.run(replay(path, self.ocr))
        self.assertFalse(self.ocr.calls)
        labelled = annotate(path, {"scene": "WORLD"}, author="human", split="train")
        with self.assertRaises(FileExistsError):
            annotate(path, {"scene": "ENTRY"}, author="codex", split="train")
        label = json.loads(labelled.read_text(encoding="utf8"))
        label["sha256"] = "0" * 64
        labelled.write_text(json.dumps(label), encoding="utf8")
        with self.assertRaises(ValueError):
            list(samples(self.game, "train"))
        old = save_trace(asyncio.run(observe(self.frame("old"), self.ocr)), self.root)
        for split in ("train", "test"):
            with self.assertRaises(ValueError):
                annotate(old, {"scene": "WORLD"}, author="human", split=split)
        annotate(old, {"scene": "WORLD"}, author="human", split="dev")
        self.assertEqual(len(list(samples(self.game, "dev"))), 1)

    def test_fit_on_train_only_then_score_held_out_scene(self):
        self.record(self.frame("world"))
        self.record(self.frame("entry", 1300), "ENTRY")
        self.record(self.frame("test", 50, started=1234), split="test")
        self.record(self.frame("dev", 80), "PHONE", split="dev")
        model = self.root / "model.npz"
        self.assertEqual(fit(self.game, model)["training_counts"], {"ENTRY": 1, "WORLD": 1})
        with self.assertRaises(FileExistsError):
            fit(self.game, model)
        result = asyncio.run(evaluate(self.game, "test", model, ocr=self.ocr))
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["prototype_matches"], 1)
        self.assertEqual(result["all_fields_match"], 1)
        self.assertEqual(result["rows"][0]["observation"]["source"]["source"], "REPLAY")

    def test_correction_requires_matching_hash_and_original(self):
        ref = self.record(self.frame("audited"))
        manifest = ref.with_name("annotation.json")
        original = json.loads(manifest.read_text(encoding="utf8"))
        correction = dict(
            sha256=original["sha256"],
            original=original["expected"],
            expected={"scene": "LOADING"},
            author="human",
            reason="复核图像",
        )
        path = ref.with_name("correction.json")
        path.write_text(json.dumps(correction), encoding="utf8")
        label, _, _ = next(samples(self.game, "train"))
        self.assertEqual(label["expected"], correction["expected"])
        self.assertEqual(json.loads(manifest.read_text(encoding="utf8")), original)
        for change in (dict(sha256="wrong"), dict(original={"scene": "ENTRY"})):
            path.write_text(json.dumps(dict(correction, **change)), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "更正"):
                next(samples(self.game, "train"))

    def test_detect_same_process_session_or_frame_leakage(self):
        self.record(self.frame("train"))
        for frame in (
            self.frame("different", 60),
            self.frame("train", 70, started=3, number=2),
            self.frame("new", started=4),
        ):
            with self.subTest(session=frame.session_id):
                manifest = self.record(frame, split="test")
                with self.assertRaisesRegex(ValueError, "训练集"):
                    asyncio.run(evaluate(self.game, "test", ocr=self.ocr))
                manifest.with_name("annotation.json").unlink()
        self.assertFalse(self.ocr.calls)

    def test_record_and_check_transition_without_submitting_input(self):
        ref = self.record(self.frame("checked"))
        before = self.frame("live", 31)
        receipt = Receipt("live", 1, "f4", time.perf_counter_ns(), False)
        after = self.frame("live", 1100, number=2)
        with self.assertRaises(LaunchError):
            record_transition(ref, before, receipt, replace(after, origin="REPLAY"), root=self.root)
        action, post = record_transition(ref, before, receipt, after, root=self.root)
        annotate(post, {"scene": "LOADING"}, split="train", author="codex")
        report = asyncio.run(evaluate(self.game, "train", ocr=self.ocr))
        (event,) = report["transitions"]
        self.assertEqual((event["from_scene"], event["to_scene"]), ("WORLD", "LOADING"))
        self.assertEqual(event["receipt"]["action"], "f4")
        event["result_sha256"] = "f" * 64
        action.write_text(json.dumps(event))
        with self.assertRaisesRegex(ValueError, "前后帧"):
            asyncio.run(evaluate(self.game, "train", ocr=self.ocr))
