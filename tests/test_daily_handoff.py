"""No controller, game instance or channel in the handoff tests."""

from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import numpy as np

from apps.genshin.domain import SeekGuide, entry_handoff, entry_pair, near_tree_receipt
from apps.growth import read
from apps.learning_queue import execution_summary, recent_executions
from apps.learning_rechecks import seal
from apps.recovery import previous_control
from visual_processing.games.genshin_rewards import Cue


class Handoffs(TestCase):
    def test_stopped_and_unstarted_are_never_rechecks(self):
        primary = dict(
            games=dict(starrail="done", nte="skipped", genshin="blocked", wuthering="cancelled")
        )
        data = execution_summary(primary, dict(state="stopped"))
        self.assertEqual(data["interrupted"], ["genshin"])
        self.assertEqual(data["not_started"], ["wuthering"])
        self.assertFalse(data["input_enabled"])
        self.assertEqual(data["tickets"], 0)
        primary["not_started"] = []
        self.assertFalse(execution_summary(primary, {})["not_started"])

    def test_first_window_block_creates_report_without_worker(self):
        with (
            TemporaryDirectory() as tmp,
            patch("apps.learning_queue.LIVE", Path(tmp)),
            patch("apps.learning_queue.design_inbox", return_value={}),
        ):
            run = uuid4().hex
            seal(
                run,
                {
                    "genshin": {"status": "blocked"},
                    "nte": {"status": "cancelled", "message": "未启动"},
                },
            )
            folder = Path(tmp) / run
            self.assertEqual(
                read(folder / "design.json")["execution"], recent_executions(Path(tmp))[0]
            )
            self.assertEqual(read(folder / "design.json")["rechecks"]["state"], "stopped")
            self.assertFalse(list(folder.glob("queue-*")))

    def test_receipt_does_not_cross_phase_capture_or_rewind(self):
        receipt = dict(
            phase="seek",
            trigger_frame=dict(session_id="a", frame_id=1),
            delivery="not_sent",
            decision=dict(choice="control", command=dict(op="field_right")),
        )
        row = dict(phase="seek", status="open", delegation=receipt)
        f = NS(session_id="a", frame_id=2)
        self.assertEqual(previous_control([row], "seek", f)["delivery"], "not_sent")
        self.assertIsNone(previous_control([row], "pay", f))
        for bad in (NS(session_id="a", frame_id=1), NS(session_id="b", frame_id=9)):
            self.assertIsNone(previous_control([row], "seek", bad))
        for state in ("uncertain", "sent_unverified"):
            receipt["delivery"] = state
            self.assertEqual(
                previous_control([row], "seek", f)["next"], "check_result_before_any_new_input"
            )
        row["status"] = "recovered"
        self.assertIsNone(previous_control([row], "seek", f))

    def test_handoff_only_with_delivered_click(self):
        req = dict(choice="control", scene="TEAM", command=dict(op="click_element"))
        sent = dict(
            completed_ns=1, operation="click_element", pending=False, delivery="sent_unverified"
        )

        def next_step(ev, verified=True):
            return entry_handoff({"SOLO"}, req, ev, repeat=False, verified=verified)

        self.assertEqual(next_step(sent), "TEAM")
        for bad in (
            dict(sent, pending=True),
            dict(sent, completed_ns=0),
            dict(sent, operation="scene_changed"),
            dict(sent, delivery="not_sent"),
            dict(sent, delivery="uncertain"),
        ):
            self.assertIsNone(next_step(bad))
        self.assertIsNone(next_step(sent, False))

    def test_last_camera_window_needs_an_actual_safe_receipt(self):
        move = "field_fine_left"
        reply = dict(scene="STAIRS", choice="control", command={"op": move})
        proof = dict(operation=move, completed_ns=1, pending=False, delivery="sent_unverified")
        self.assertTrue(near_tree_receipt(reply, proof))
        for change in (
            dict(pending=True),
            dict(delivery="uncertain"),
            dict(completed_ns=None),
            dict(operation="field_interact"),
            dict(delivery="not_sent"),
        ):
            self.assertFalse(near_tree_receipt(reply, dict(proof, **change)))
        self.assertFalse(near_tree_receipt(dict(reply, scene="ARENA_CLEAR"), proof))

    def test_button_overlap_not_applied_to_payment(self):
        pair = (NS(pixels=None), NS(pixels=None))

        def decide(kind, box):
            with patch(
                "visual_processing.games.genshin_domain.entry_screen",
                side_effect=[Cue(kind, (1648, 1006, 1760, 1032)), Cue(kind, box)],
            ):
                return entry_pair(pair, "artifact")

        box = (1648, 986, 1833, 1032)
        self.assertEqual(decide("TEAM", box).box, (1648, 1006, 1760, 1032))
        self.assertIsNone(decide("TEAM", (1760, 990, 1880, 1032)))
        self.assertIsNone(decide("DOUBLE", box))

    def test_turn_continuation_requires_fresh_visual_change_and_stops(self):
        guide = SeekGuide()
        action = {"op": "field_left"}
        seed = dict(scene="ARENA_CLEAR", choice="control", command=action)
        proof = dict(
            operation="field_left", completed_ns=5, pending=False, delivery="sent_unverified"
        )

        def frame(hue):
            return NS(pixels=np.full((1080, 1920, 3), hue, dtype=np.uint8))

        cue = Cue("SCAN", value="field_right")
        guide.seed(seed, proof, frame(0).pixels)
        for value in (40, 80):
            self.assertEqual(guide.next(cue, (frame(value), frame(value))).value, "field_left")
        self.assertIsNone(guide.next(cue, (frame(120), frame(120))))
        for pair in ((frame(0), frame(0)), (frame(40), frame(90)), (frame((40, 180, 250)),) * 2):
            guide.seed(seed, proof, frame(0).pixels)
            self.assertIsNone(guide.next(cue, pair))
        guide.seed(seed, proof, frame(0).pixels)
        self.assertIsNone(guide.next(Cue("IN_RANGE"), (frame(80),) * 2))
        for invalid in (
            dict(proof, pending=True),
            dict(proof, delivery="not_sent"),
            dict(proof, delivery="uncertain"),
        ):
            guide.seed(seed, invalid, frame(0).pixels)
            self.assertIsNone(guide.next(cue, (frame(80),) * 2))
