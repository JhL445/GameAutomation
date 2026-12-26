"""Offline tests for the last read before escalation. No external reviewer."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from apps.local_recovery import PairTail
from apps.nte.city import CITY_AFTER
from apps.nte.session import (
    adjacent,
    can_exit_guide,
    gallery_transition,
    transition_rejection,
)
from ext_intf.control import Receipt
from tests.test_visual_control import cv2, np


class LastRead(TestCase):
    def test_refuses_stale_wrong_session_unsent_or_unknown(self):
        r = Receipt("s", 1, "reviewed_click", 10, False)
        f = SimpleNamespace(frame_id=2, session_id="s", captured_ns=20)
        expected = ("CAFE", "UNKNOWN", "RECONNECT")
        tail = PairTail(100)
        for receipt, scene, now in (
            (r, "UNKNOWN", 30),
            (r, "RECONNECT", 30),
            (r, "BOND", 30),
            (r, "CAFE", 19),
            (r, "CAFE", 120),
            (None, "CAFE", 30),
            (replace(r, state="FAILED"), "CAFE", 30),
            (replace(r, session_id="other"), "CAFE", 30),
            (replace(r, frame_id=2), "CAFE", 30),
            (replace(r, completed_ns=20), "CAFE", 30),
        ):
            self.assertFalse(tail.allow(f, scene, expected, now_ns=now, receipt=receipt))
        self.assertTrue(tail.allow(f, "CAFE", expected, now_ns=30, receipt=r))
        self.assertFalse(tail.allow(f, "CAFE", expected, now_ns=31, receipt=r))

    def test_source_fade_is_not_a_failed_action(self):
        r = Receipt("s", 1, "reviewed_click", 10, False)
        self.assertEqual(transition_rejection("PAY", 15, r, ("GALLERY_REWARD",)), "settling")
        self.assertEqual(
            transition_rejection("UNKNOWN", 210_000_000, r, ("CAFE",)),
            "unrecognized_scene",
        )
        self.assertEqual(
            transition_rejection("TASKS_READY", 210_000_000, r, CITY_AFTER["pass_tasks"]),
            "unexpected_scene",
        )
        self.assertIsNone(
            transition_rejection("PASS_DONE", 210_000_000, r, CITY_AFTER["pass_tasks"])
        )

    def test_new_exposure_is_mandatory(self):
        a = SimpleNamespace(frame_id=2, session_id="s", captured_ns=10)
        for session, number, stamp in [
            ("t", 3, 11),
            ("s", 2, 11),
            ("s", 4, 11),
            ("s", 3, 10),
            ("s", 3, 1_500_000_010),
        ]:
            b = SimpleNamespace(frame_id=number, session_id=session, captured_ns=stamp)
            self.assertFalse(adjacent(("CAFE", a), "CAFE", b))

    def test_exit_retry_depends_on_ledger_and_visible_boxes(self):
        state = {"activity": 100, "boxes": 5}
        verified = SimpleNamespace(scene="DAILY_DONE", facts=state.copy())
        self.assertTrue(can_exit_guide(state, verified))
        self.assertFalse(can_exit_guide({**state, "pending": "all_boxes"}, verified))
        self.assertFalse(can_exit_guide({**state, "boxes": 4}, verified))
        verified.facts["boxes"] = 4
        self.assertFalse(can_exit_guide(state, verified))

    def test_black_frame_is_not_transfer_evidence(self):
        if cv2 is None:
            self.skipTest("requires vision runtime")
        im = np.zeros((1080, 1920, 4), dtype=np.uint8)
        im[855:933, 1650:1750, :] = 255
        self.assertFalse(gallery_transition("inspect_gallery", "UNKNOWN", im))
        self.assertFalse(gallery_transition("enter", "UNKNOWN", im))
        self.assertFalse(gallery_transition("inspect_gallery", "RECONNECT", im))
