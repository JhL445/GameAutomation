"""Drive the real runner with memory-only frames. Never create an input helper."""

import asyncio
import json
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, patch

from apps.starrail import daily, monitor
from apps.starrail.evidence import RouteEvidence
from ext_intf import LaunchError
from ext_intf.control import Receipt
from tests.test_daily_automation import route
from tests.test_rail_supervision import scene


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


class RailTrace(TestCase):
    def drive(self, *, recording=True, read_error=False):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        task = route()
        capture, controller = MagicMock(), MagicMock()
        obs = [
            scene(s)
            for s in (
                "ENTRY",
                "ENTRY",
                "ENTRY",
                "LOADING",
                "TRAIN_SUPPLY",
                "TRAIN_SUPPLY",
            )
        ]
        now = time.perf_counter_ns()
        for i, o in enumerate(obs, 1):
            t = now + i * 500_000_000
            o.frame = replace(o.frame, frame_id=i, captured_ns=t, received_ns=t, ready_ns=t)
        capture.capture.side_effect = [o.frame for o in obs]
        controller.perform.side_effect = [
            Receipt("run", 3, "reviewed_click", obs[2].frame.ready_ns + 1, False),
            LaunchError("INPUT_UNCERTAIN", "synthetic"),
        ]
        processor = MagicMock()
        processor.process = AsyncMock(
            side_effect=(
                [obs[1], obs[2], LaunchError("OCR_FAILED", "synthetic")] if read_error else obs[1:]
            )
        )
        args = SimpleNamespace(record=recording, allow_elevation=False, resume_battle="mock")
        profile = SimpleNamespace(monitor="DISPLAY2", executable=Path("unused"))
        v, c = MagicMock(), MagicMock()
        v.__enter__.return_value, c.__enter__.return_value = capture, controller
        saved = []

        def save(f):
            saved.append(f.frame_id)
            return root / "visual" / f.session_id / str(f.frame_id) / "sample.json"

        with (
            patch.object(daily, "TRACE_ROOT", root / "visual"),
            patch.object(daily, "VisualInterface", return_value=v),
            patch.object(daily, "InputController", return_value=c),
            patch.object(daily, "identity", return_value={"pid": 23}),
            patch.object(daily, "record_frame", side_effect=save),
            patch.object(daily, "output"),
            patch.object(daily, "publish"),
            self.assertRaises(LaunchError) as err,
        ):
            asyncio.run(daily.execute(profile, task, processor, {"pid": 23}, args, lambda: None))
        self.assertEqual(err.exception.code, "OCR_FAILED" if read_error else "INPUT_UNCERTAIN")
        self.assertEqual(controller.perform.call_count, 1 if read_error else 2)
        return root, task, saved

    def test_decision_dispatch_and_actual_scene_are_distinct(self):
        root, task, saved = self.drive()
        self.assertEqual(sorted(saved), [2, 3, 4, 5, 6])
        (log,) = root.glob("route-*.jsonl")
        _header, first, receipt, second = rows(log)
        self.assertEqual(first["intent"], "ENTER")
        self.assertNotEqual(first["source_phase"], first["requested_phase"])
        self.assertEqual(first["action_id"], second["follows"])
        self.assertEqual(receipt["receipt"]["frame_id"], 3)
        self.assertEqual(second["pair_start"]["frame_id"], 5)
        side = rows(root / "supervision" / log.name)
        self.assertEqual([x["frame_id"] for x in side if x["event"] == "BOUNDARY"], [4])
        (pair,) = [x for x in side if x["event"] == "OBSERVED_PAIR"]
        self.assertEqual((pair["observed"], pair["frame"]["frame_id"]), ("TRAIN_SUPPLY", 6))
        stop = side[-1]
        self.assertEqual(stop["reason"], "INPUT_UNCERTAIN")
        self.assertEqual(stop["action_id"], second["action_id"])
        self.assertEqual(stop["pending"], "CLAIM_SUPPLY")
        self.assertNotIn("dispatch", stop)
        self.assertIn("sample", stop["pair_start"])
        self.assertEqual(task.snapshot["trace_point"]["frame"]["frame_id"], 6)
        lines = monitor.daily_lines({"status": "STOPPED", "trace_point": stop})
        self.assertIn("run / 6", " ".join(lines))

    def test_bad_reader_does_not_reuse_last_scene_or_fake_a_new_command(self):
        _root, task, saved = self.drive(read_error=True)
        self.assertEqual(sorted(saved), [2, 3, 4])
        stop = task.snapshot["trace_point"]
        self.assertEqual(stop["frame"]["frame_id"], 4)
        self.assertNotIn("observed", stop)
        self.assertEqual(stop["dispatch"], "SENT")
        self.assertEqual(stop["pending"], "ENTER")
        self.assertIn("WORLD", stop["expected"])

    def test_no_recording_keeps_only_the_monitor_pointer(self):
        root, task, saved = self.drive(recording=False)
        self.assertFalse(saved or list(root.iterdir()))
        self.assertNotIn("journal", task.snapshot["trace_point"])

    def test_repeated_misses_are_bounded_and_last_frame_is_kept(self):
        with TemporaryDirectory() as t:
            task = route()
            path = Path(t) / "route-test.jsonl"
            tracker = RouteEvidence(
                task, path, lambda f: path.parent / str(f.frame_id) / "sample.json"
            )
            tracker.wait({"WORLD"})
            for i in range(1, 31):
                o = scene("UNKNOWN")
                o.frame = replace(o.frame, frame_id=i)
                tracker.observe(o)
                tracker.suspect("unknown", attempts=i)
            tracker.failure(LaunchError("UNVERIFIED", "test"))
            events = rows(path.parent / "supervision" / path.name)
            self.assertEqual([r["frame"]["frame_id"] for r in events], [1, 30])
