"""Synthetic frames only. No window, CLI or network access."""

import time
from dataclasses import replace
from hashlib import sha256
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.claude_recapture import fresh_event, offer
from ext_intf.frame_capture import Frame
from ext_intf.window_manager import WindowInfo


class RefreshTests(TestCase):
    def setUp(self):
        window = WindowInfo(
            pid=7,
            hwnd=8,
            thread_id=2,
            process_started=1,
            window_class="Test",
            title="",
            window_rect=(0, 0, 40, 20),
            client_rect=(0, 0, 40, 20),
            dpi=96,
            is_foreground=True,
            is_minimized=False,
            is_maximized=False,
            has_frame=False,
            game="zzz",
            monitor="test",
            client_size=(40, 20),
            dpi_scale=1,
            window_mode="windowed",
            mode_reason="fake",
        )
        self.first = Frame("capture", 1, window, 1, 1, 1, None, origin="REPLAY", input_ready=False)
        self.second = replace(self.first, frame_id=2, captured_ns=2)
        self.event = {
            "game": "zzz",
            "mode": "replay",
            "kind": "plan",
            "expires": time.time() + 30,
            "ref": "GA-CH-000000000012",
            "options": ["disc", "defer"],
            "data": {
                "evidence": "optional",
                "rules": "test",
                "allowed": ["disc", "defer"],
            },
            "preview": sha256(b"first").hexdigest(),
        }
        self.encode = self.enterContext(patch("apps.terra.preview", return_value=b"second"))

    def test_new_ref_same_deadline_and_original_options(self):
        offered = offer(self.event)
        self.assertNotIn("recapture", self.event["options"])
        self.assertIn("recapture", offered["options"])
        with self.assertRaises(ValueError):
            offer(offered)
        reader = Mock(return_value=self.second)
        audit = {}
        event, image = fresh_event(self.event, (self.first, reader), audit, None)
        reader.assert_called_once_with(timeout=4.0)
        self.assertEqual(image, b"second")
        self.assertEqual(event["expires"], self.event["expires"])
        self.assertEqual(event["options"], self.event["options"])
        self.assertNotEqual(event["ref"], self.event["ref"])
        self.assertEqual(event["data"]["follow_up_of"], self.event["ref"])
        self.assertEqual((audit["from_frame"], audit["to_frame"]), (1, 2))
        with self.assertRaises(ValueError):
            offer(event)

    def test_stale_foreign_and_changed_windows_are_rejected(self):
        w = self.second.window
        for changes in (
            {"captured_ns": 1},
            {"frame_id": 1},
            {"session_id": "other"},
            {"origin": "WGC"},
            {"input_ready": True},
            {"window": replace(w, hwnd=10)},
            {"window": replace(w, game="nte")},
            {"window": replace(w, display_epoch=4)},
            {"window": replace(w, monitor="other")},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                fresh_event(
                    self.event,
                    (self.first, Mock(return_value=replace(self.second, **changes))),
                    {},
                    None,
                )
        self.encode.assert_not_called()
        self.encode.return_value = b"first"
        with self.assertRaises(ValueError):
            fresh_event(self.event, (self.first, Mock(return_value=self.second)), {}, None)

    def test_expired_or_cancelled_does_not_capture(self):
        stop = Event()
        stop.set()
        reader = Mock()
        with self.assertRaises(InterruptedError):
            fresh_event(self.event, (self.first, reader), {}, stop)
        with self.assertRaises(TimeoutError):
            fresh_event(
                {**self.event, "expires": time.time() - 1},
                (self.first, reader),
                {},
                None,
            )
        reader.assert_not_called()

    def test_live_adapter_requires_new_exposure_after_request(self):
        old = replace(self.first, origin="WGC", input_ready=True)
        new = replace(self.second, origin="WGC", input_ready=True)
        event = {**self.event, "mode": "live"}
        with self.assertRaises(ValueError):
            fresh_event(event, (old, Mock(return_value=new)), {}, None)

        def read(*, timeout):
            return replace(new, captured_ns=time.perf_counter_ns())

        _, image = fresh_event(event, (old, read), {}, None)
        self.assertEqual(image, b"second")
