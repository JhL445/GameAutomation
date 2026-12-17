"""No real game, OCR service, or input. Sample writes stay in a temporary directory."""

import asyncio
from contextlib import redirect_stdout
from dataclasses import replace
import gc
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import patch
import weakref

from ext_intf import LaunchError, VisualInterface, load_profile, observe
from ext_intf.__main__ import observe_frames
from ext_intf.control import InputController
from ext_intf.games import starrail
from ext_intf.trace import load_sample, replay, save_trace
from scripts.review_daily import review
from tests.test_observation import FakeOCR, sample, np

try:
    from jsonschema import Draft7Validator
except ImportError:
    Draft7Validator = None


def world_ocr(area="朝露公馆"):
    return FakeOCR({starrail.AREA: [area], starrail.HUD: ["状态效果 U"]})


class SessionTest(TestCase):
    def setUp(self):
        self.profile = load_profile("starrail")
        self.ocr = world_ocr()
        capture = patch("ext_intf.visual_interface.FrameCapture")
        engine = patch("ext_intf.visual_interface.WindowsOCR", return_value=self.ocr)
        self.cap = capture.start().return_value
        self.engine = engine.start()
        self.addCleanup(capture.stop)
        self.addCleanup(engine.stop)

    def test_non_verbose_does_not_hold_frames_or_touch_history(self):
        refs = []

        def new_frame(**kwargs):
            current = sample(len(refs) + 1)
            refs.append(weakref.ref(current))
            return current

        self.cap.read.side_effect = new_frame
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "existing.json"
            marker.write_text("keep")
            with VisualInterface(self.profile, verbose=False, trace_root=root) as vision:
                one = asyncio.run(vision.read(brief=True))
                two = asyncio.run(vision.read(brief=True, evidence=True))
                gc.collect()
                self.assertTrue(all(ref() is None for ref in refs))
                self.assertNotIn("evidence", one)
                self.assertIn("evidence", two)
                self.assertNotIn("trace_path", two)
                self.assertEqual([one["source"]["frame_id"], two["source"]["frame_id"]], [1, 2])
                self.engine.assert_called_once()
            self.cap.close.assert_called_once()
            self.assertEqual(list(root.iterdir()), [marker])
            self.assertEqual(marker.read_text(), "keep")
            with self.assertRaises(LaunchError):
                asyncio.run(vision.read())

    def test_stream_prints_before_next_read_without_batch_wrapper(self):
        output = StringIO()

        def read(**kwargs):
            sent = len(output.getvalue().splitlines())
            self.assertEqual(sent, self.cap.read.call_count - 1)
            return sample(sent + 1)

        self.cap.read.side_effect = read
        args = SimpleNamespace(
            stream=True, count=3, fps=2, brief=True, evidence=False, verbose=False
        )
        with redirect_stdout(output):
            self.assertIsNone(asyncio.run(observe_frames(self.profile, args)))
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r["source"]["frame_id"] for r in records], [1, 2, 3])
        self.assertEqual(records[0]["game_schema"], starrail.GAME_SCHEMA)

    def test_legacy_and_wrong_game_consumers(self):
        current = asyncio.run(observe(sample(), self.ocr, brief=True)).as_dict()
        current.pop("game_schema")
        self.assertEqual(review(current)["decision"], "NEED_DAILY_VIEW")
        for invalid in ("starrail.observation.v2", "other.observation.v1"):
            with self.assertRaises(ValueError):
                review(dict(current, game_schema=invalid))

    def test_replay_frames_never_reach_helper(self):
        ctl = InputController(self.profile)
        with patch.object(ctl, "_invoke") as invoke:
            with self.assertRaises(LaunchError) as err:
                ctl.f4(replace(sample(), origin="REPLAY"))
            self.assertEqual(err.exception.code, "REPLAY_FRAME")
            invoke.assert_not_called()

    @skipIf(np is None, "Optional visual dependencies")
    def test_record_reload_reanalyze_and_detect_corruption(self):
        pixels = np.zeros((1080, 1920, 4), dtype=np.uint8)
        pixels[21, 110] = [32, 64, 128, 255]
        self.cap.read.return_value = sample(pixels=pixels)
        with TemporaryDirectory() as tmp:
            with VisualInterface(self.profile, verbose=True, trace_root=Path(tmp)) as vision:
                data = asyncio.run(vision.read(brief=True))
            path = Path(data["trace_path"])
            self.assertNotIn("evidence", data)
            self.assertEqual(
                path.relative_to(tmp).as_posix(), "starrail/run/000001/observation.json"
            )
            recorded, frame = load_sample(path)
            self.assertEqual(recorded["evidence"]["area"]["lines"][0]["text"], "朝露公馆")
            self.assertEqual(frame.origin, "REPLAY")
            self.assertFalse(frame.window.is_foreground)
            self.assertEqual(frame.window.hwnd, 0)
            np.testing.assert_array_equal(frame.pixels, pixels)
            self.assertFalse(frame.pixels.flags.writeable)
            self.assertTrue(asyncio.run(replay(path, self.ocr))["matched"])
            changed = asyncio.run(replay(path, world_ocr("新地点")))
            self.assertEqual(changed["changed_fields"], ["facts"])
            self.assertEqual(json.loads(path.read_text(encoding="utf8")), recorded)
            with self.assertRaises(LaunchError) as err:
                obs = asyncio.run(observe(self.cap.read.return_value, self.ocr, brief=True))
                save_trace(obs, Path(tmp))
            self.assertEqual(err.exception.code, "TRACE_EXISTS")
            path.with_name("frame.png").write_bytes(b"bad image")
            with self.assertRaises(LaunchError) as err:
                asyncio.run(replay(path, self.ocr))
            self.assertEqual(err.exception.code, "TRACE_INVALID")


@skipIf(Draft7Validator is None, "Offline schema checks use the optional jsonschema package")
class SchemaTest(TestCase):
    def test_shared_and_game_contracts(self):
        docs = Path(__file__).resolve().parents[1] / "docs"

        def validator(filename):
            schema = json.loads((docs / filename).read_text(encoding="utf8"))
            Draft7Validator.check_schema(schema)
            return Draft7Validator(schema)

        common = validator("observation-v1.schema.json")
        rail = validator("starrail-observation-v1.schema.json")
        samples = json.loads(
            (docs / "examples/starrail-observations.json").read_text(encoding="utf8")
        )
        for item in samples:
            common.validate(item)
            rail.validate(item)
        future = dict(
            samples[-1],
            source=dict(samples[-1]["source"], game="other"),
            game_schema="other.observation.v1",
            facts={"different": True},
        )
        common.validate(future)
        self.assertFalse(rail.is_valid(future))
        self.assertFalse(rail.is_valid(dict(samples[-1], facts={})))
