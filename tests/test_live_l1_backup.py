"""A timeout closes its own ticket before the optional L1 writer sees a new id."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from threading import Event


from apps.claude_control import Binding, ClaudeControl
from apps.terra import Terra
from apps.growth import read


class BatchBackup(TestCase):
    def setUp(self):
        project = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("apps.claude_control.PROJECT", project))
        self.enterContext(patch.dict("os.environ", {"GA_BATCH_L1_THREAD": str(uuid4())}))
        self.root = project / ".local" / "terra"
        self.cancel = Event()
        self.cfg = Binding("fake", str(uuid4()), "medium", False)
        self.a = ClaudeControl(self.cfg, "live", "starrail", root=self.root, cancel=self.cancel)
        self.mock = self.enterContext(
            patch.object(ClaudeControl, "_dispatch", side_effect=TimeoutError)
        )
        self.enterContext(patch("apps.terra.preview", return_value=b"test"))
        self.enterContext(patch("apps.terra.queue", side_effect=AssertionError("No real sends")))

    def test_only_one_open_ticket(self):
        dispatched = []

        def answer(other, req, image, record):
            prev = self.a.records[0]["id"]
            self.assertNotEqual(req["id"], prev)
            self.assertEqual(read(self.root / prev / "closed.json")["status"], "timeout")
            self.assertFalse((self.root / prev / "evidence.png").exists())
            self.assertEqual(req["game"], "starrail")
            self.assertTrue(req["pending"])
            self.assertEqual(image, b"test")
            dispatched.append(req["id"])
            raise TimeoutError

        with patch.object(Terra, "_dispatch", new=answer):
            for phase in ("guide", "guide", "equip"):
                self.a.review("starrail", phase, "exhausted", 3, 3, object(), pending=True)
        self.assertEqual(len(dispatched), 2)
        self.assertEqual(self.mock.call_count, 1)
        self.assertEqual(self.a.records[-1]["provider"], "Codex L1")

    def test_cancel_never_switches(self):
        def stop(*args, **kwargs):
            self.cancel.set()
            raise TimeoutError

        self.mock.side_effect = stop
        self.a.review("starrail", "guide", "exhausted", 3, 3, object())
        self.assertFalse(hasattr(self.a, "_l1"))

    def test_replay_never_switches(self):
        self.a.mode = "replay"
        self.a.review("starrail", "guide", "exhausted", 3, 3, object())
        self.assertFalse(hasattr(self.a, "_l1"))
