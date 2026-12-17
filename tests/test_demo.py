"""Offline display events, true action receipts, replay anchors and dated proposals."""

import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from apps.demo import Demo, box
from apps.demo_plans import proposal
from ext_intf.control import Command, Receipt
from ext_intf.frame_capture import Frame
from visual_processing import inspection
from visual_processing.demonstration import Trace


def fixture(game="zzz"):
    import numpy as np

    ns = time.perf_counter_ns()
    w = SimpleNamespace(
        game=game,
        pid=10,
        hwnd=12,
        is_foreground=True,
        client_size=(1920, 1080),
        monitor="DISPLAY2",
        client_rect=(-1920, 600, 0, 1680),
        dpi=96,
        display_epoch=1,
    )
    return Frame("a" * 32, 1, w, ns, ns, ns, np.zeros((1080, 1920, 4), dtype=np.uint8))


class DemoTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.views = []
        self.session = Demo("abc", self.views.append, self.root)

    def test_trace_declares_lineup_and_rejects_unselected_games(self):
        with Demo("solo", self.views.append, self.root, games=("genshin",)) as demo:
            demo.select("genshin")
            with self.assertRaises(ValueError):
                demo.select("zzz")
        lines = (demo.folder / "events.jsonl").read_text(encoding="utf8").splitlines()
        self.assertEqual(json.loads(lines[0])["order"], ["genshin"])

    def test_local_trace_and_one_confirmed_click(self):
        f = fixture()
        cmd = Command.for_frame(f, "click_element", (100, 80, 140, 110))
        ctrl = Mock()
        ctrl.perform.return_value = Receipt(
            f.session_id, 1, "reviewed_click", time.perf_counter_ns(), False
        )
        self.assertFalse(inspection.enabled())
        with self.session as run, inspection.observe_with(run):
            run.select("zzz")
            trace = Trace(self.root / "part", "zzz", source="local", version="3.4.0")
            trace.record(f)
            trace.append(
                "prediction",
                scene="DAILY_300",
                score=0.9,
                facts={"engagement": 300, "uid": "private"},
            )
            trace.send(ctrl, cmd, "daily")
            self.assertEqual(len(self.views), 2)
            self.assertEqual(self.views[0]["boxes"][0], ["ROI", 896, 146, 1068, 210])
            self.assertEqual(self.views[1]["metric"], "活跃 300")
            self.assertNotIn("private", json.dumps(self.views))
            self.assertNotIn("sent", self.views[0])
            self.assertEqual(self.views[1]["target"], ["ACT", 100, 80, 140, 110])
            ctrl.perform.assert_called_once_with(f, cmd)
            run.result("zzz", {"status": "review", "message": "unknown"})
        self.assertFalse(inspection.enabled())
        self.assertFalse(run.error)
        self.assertTrue((run.folder / "review-zzz.json").exists())
        rows = [
            json.loads(x)
            for x in (run.folder / "events.jsonl").read_text(encoding="utf8").splitlines()
        ]
        self.assertEqual(
            [x["kind"] for x in rows],
            ["begin", "segment", "observation", "decision", "receipt", "result", "end"],
        )
        self.assertEqual(rows[1]["path"], "part")
        self.assertTrue((self.root / "part" / "0001.jpg").exists())

    def test_ocr_boxes_and_no_stale_click(self):
        f = fixture("starrail")
        obs = SimpleNamespace(
            scene="WORLD",
            facts={"text": "private"},
            issues=[],
            elapsed_ms=61,
            elements=[{"box_client": (200, 300, 400, 500)}],
            evidence={
                "item": {
                    "method": "Windows.Media.Ocr",
                    "lines": [{"text": "private", "box_client": (101, 202, 303, 404)}],
                }
            },
        )
        with self.session as run, inspection.observe_with(run):
            run.select("starrail")
            inspection.emit("starrail", f, observation=obs)
            inspection.emit(
                "step",
                f,
                info={"intent": "inspect"},
                command=Command.for_frame(f, "escape"),
            )
            inspection.emit(
                "receipt",
                data={"state": "SENT", "frame_id": 2, "session_id": f.session_id},
            )
            self.assertEqual(len(self.views), 1)
            self.assertEqual(self.views[0]["boxes"][1], ["OCR", 101, 202, 303, 404])
            self.assertNotIn("private", json.dumps(self.views))
            run.select("zzz")
            inspection.emit("starrail", f, observation=obs)
            self.assertEqual(len(self.views), 1)
            self.assertIsNone(run.pending)
            self.assertFalse(run.error)

    def test_new_bridge_evidence_and_bad_bounds(self):
        with self.session as run, inspection.observe_with(run):
            run.select("genshin")
            inspection.emit("bridge", fixture("genshin"), scene="genshin")
        self.assertFalse(run.error)
        self.assertEqual(len(list(run.folder.glob("*.png"))), 1)
        self.assertIsNone(box("OCR", (10, 20, 11, 1200)))
        self.assertEqual(self.views[0]["boxes"][0], ["ROI", 898, 1000, 1024, 1040])

    def test_external_proposal_rejects_other_day_or_cost(self):
        from apps.field_policy import GAMES, RULES, select

        path = self.root / "proposal.json"
        day = "2026-12-16"
        for game, policy in GAMES.items():
            entry = {
                "account": "local",
                "version": policy.VERSION,
                "target": policy.TARGET,
                "cost": 40,
                "stage": policy.DEFAULT,
                "snapshot": {
                    "source": policy.SOURCE,
                    "name": policy.TARGET,
                    "count": 1,
                },
                "rules": RULES,
            }
            proposal_file = {
                "schema": "demo-plans/v1",
                "day": day,
                "author": "Codex",
                "games": {game: entry},
            }
            path.write_text(json.dumps(proposal_file))
            response = proposal(game, day, path)
            ctx = {
                "game": game,
                "day": day,
                "version": policy.VERSION,
                "account": "local",
                "available": {policy.DEFAULT: 40},
                "target": response["snapshot"],
            }
            self.assertEqual(select(ctx, external=response["plan"]).source, "external")
            self.assertIsNone(proposal(game, "2026-12-17", path))
            entry["cost"] = 80
            path.write_text(json.dumps(proposal_file))
            self.assertIsNone(proposal(game, day, path))

    def test_external_stop_is_local_and_scoped(self):
        with self.session as run:
            for document, expected in (
                ("bad json", False),
                ('{"action":"send","run_id":"abc"}', False),
                ('{"action":"stop","run_id":"other"}', False),
                ('{"action":"stop","run_id":"abc"}', True),
            ):
                (run.folder / "stop.json").write_text(document)
                self.assertEqual(run.stop_requested(), expected)

    def test_timeout_can_only_reobserve_or_keep(self):
        with self.session as run:
            run.select("starrail")
            run.cancel = Mock()
            run.cancel.is_set.return_value = False
            run.update = Mock()

            def respond(_):
                packet = json.loads((run.folder / "hold.json").read_text(encoding="utf8"))
                self.assertEqual(packet["options"], ["observe", "keep"])
                packet["action"] = "observe"
                (run.folder / (packet["ticket"] + ".json")).write_text(json.dumps(packet))
                return False

            run.cancel.wait.side_effect = respond
            self.assertEqual(run.review("loading", observe=True), "observe")
            self.assertFalse(run.keep)
            run.cancel.wait.side_effect = None
            run.cancel.wait.return_value = True
            self.assertEqual(run.review("no settlement"), "keep")
            self.assertTrue(run.keep)

    def test_review_no_close_without_positive_confirmation(self):
        from threading import Event
        from unittest.mock import patch

        from scripts.daily_sweep import Live

        with self.session as run:
            run.select("zzz")
            run.update = Mock()
            run.cancel = Event()
            run.cancel.set()
            live = Live(Event(), run)
            live.manager = Mock()
            live.manager.launch.return_value = {
                "state": "ON_TARGET",
                "action": "launched",
                "pid": 10,
                "hwnd": 12,
            }
            live.manager.status.return_value = {"pid": 10, "state": "ON_TARGET"}
            with (
                patch("psutil.Process") as proc,
                patch("scripts.daily_sweep.WindowManager") as wm,
            ):
                proc.return_value.exe.return_value = "test.exe"
                proc.return_value.create_time.return_value = 1
                wm.return_value.get_info.return_value = SimpleNamespace(
                    pid=10, process_started=1, hwnd=12
                )
                with (
                    self.assertRaises(ValueError),
                    live.owned(SimpleNamespace(executable=Path("test.exe")), Mock()),
                ):
                    raise ValueError("uncertain")
                live.manager.close.assert_not_called()
                self.assertFalse(live.released("zzz"))
