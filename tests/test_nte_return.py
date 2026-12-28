import asyncio
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from apps.nte.live import observe_return
from visual_processing.games import nte_return as vision


class ReturnReader(TestCase):
    def setUp(self):
        self.keys = ("Enter", "ESC", "F5", "F1", "F2")
        self.images = tuple(np.empty((2, 2), np.uint8) for _ in range(3))
        self.session = NS(
            last=NS(window=NS(game="nte"), session_id="s", frame_id=4, ready_ns=10),
            intent="leave",
            guard=lambda: None,
            state={},
            pair=None,
            receipt=NS(session_id="s", frame_id=4, completed_ns=11, state="SENT"),
        )
        self.expected = ("WORLD", "DOOR")

    def test_recorded_combat_without_live_receipt_keeps_its_own_observer(self):
        replay = NS(state={}, observe=lambda t, *, expected: expected[0])
        with patch.object(vision, "return_cues") as reader:
            self.assertEqual(observe_return(replay, 120, self.expected), "WORLD")
            reader.assert_not_called()

    def test_wrong_boundary_never_reads(self):
        s = self.session
        for changes in (
            dict(intent="repeat"),
            dict(pending=True),
            dict(expected=("WORLD",)),
            dict(receipt=None),
            dict(before=None),
            *[
                dict(receipt=NS(**{**vars(s.receipt), **v}))
                for v in (
                    dict(session_id="other"),
                    dict(frame_id=3),
                    dict(completed_ns=9),
                    dict(state="REJECTED"),
                )
            ],
        ):
            args = dict(
                intent=s.intent,
                expected=self.expected,
                pending=False,
                receipt=s.receipt,
                before=s.last,
            )
            with self.subTest(changes=changes), patch.object(vision, "return_cues") as read:
                with vision.exit_scope(**{**args, **changes}):
                    self.assertFalse(vision.return_world(self.images[0]))
                read.assert_not_called()

    def test_paired_worker_scope_does_not_leak(self):
        s = self.session

        def observe(timeout, *, expected):
            self.assertEqual(expected, self.expected)
            for im in self.images[:2]:
                self.assertTrue(asyncio.run(asyncio.to_thread(vision.return_world, im)))
            s.pair = tuple(
                NS(pixels=im, session_id="s", frame_id=n) for n, im in enumerate(self.images[:2], 7)
            )
            return "WORLD"

        s.observe = observe
        with patch.object(vision, "return_cues", return_value=self.keys):
            for s.intent in ("leave", "confirm_practice_exit"):
                self.assertEqual(observe_return(s, 18, self.expected), "WORLD")
                self.assertEqual(s.state["world_return"]["confirmed_pair"], [7, 8])
                self.assertFalse(vision.return_world(self.images[0]))
            s.observe = lambda *a, **k: "DOOR"
            self.assertEqual(observe_return(s, 18, self.expected), "DOOR")
            self.assertNotIn("world_return", s.state)

    def test_superseded_receipt_and_partial_evidence(self):
        s = self.session

        def observe(timeout, *, expected):
            self.assertTrue(vision.return_world(self.images[0]))
            s.receipt = None
            self.assertFalse(vision.return_world(self.images[1]))
            s.pair = tuple(NS(pixels=im) for im in self.images[:2])
            return "WORLD"

        s.observe = observe
        with patch.object(vision, "return_cues", return_value=self.keys):
            observe_return(s, 120, self.expected)
            self.assertNotIn("world_return", s.state)

    def test_city_requires_menu_even_with_party_and_handles_fading_portraits(self):
        from visual_processing.games.nte_hud import toolbar

        fields = {box: k for k, box in vision.KEYS if k in {"Enter", "ESC", "F5", "F4"}}

        def read(_, box):
            return fields.get(box)

        self.assertTrue(toolbar(None, read, party=True))
        self.assertFalse(toolbar(None, read, party=False))
        fields[(825, 33, 858, 55)] = "B"
        self.assertTrue(toolbar(None, read, party=False))
        fields.clear()
        fields[(8, 494, 70, 522)] = "Enter"
        self.assertFalse(toolbar(None, read, party=True))

    def test_old_layout_and_chat_icon(self):
        from visual_processing.games.nte_hud import toolbar

        fields = {box: k for k, box in vision.KEYS if k in {"ESC", "F2", "F3", "F4"}}
        fields[(8, 494, 70, 522)] = "目Enter"
        fields[(30, 494, 70, 522)] = "Enter"

        def read(_, box):
            return fields.get(box)

        self.assertTrue(toolbar(None, read, party=True))
        self.assertFalse(toolbar(None, read, party=False))
        self.assertFalse(toolbar(None, read, party=True, exit_only=True))

    def test_keys_require_chat_and_two_toolbar_icons(self):
        fields = {box: key for key, box in vision.KEYS if key in self.keys}
        fields[(8, 494, 70, 522)] = "...Enter"
        fields[(30, 494, 70, 522)] = "Enter"
        with patch.object(vision, "field", side_effect=lambda _, box: fields.get(box)):
            self.assertEqual(set(vision.read_keys(None)), set(self.keys))
            for key in ("Enter", "ESC", "F5", "F1", "F2"):
                box = next(b for b, v in fields.items() if v == key)
                fields[box] = "?"
                self.assertFalse(vision.read_keys(None))
                fields[box] = key
