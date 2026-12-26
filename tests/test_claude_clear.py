"""Offline /clear protocol checks. No real console writes or external model calls."""

import json
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from apps import claude_sessions as slots
from apps.claude_channel import conversation, event_hash, hook, running
from apps.claude_clear import clear_game
from apps.claude_console import prompt_state, target
from apps.claude_control import Binding
from apps.claude_guide import load_guide
from apps.growth import atomic, read
from scripts import claude_channel_host as launch


class ConsoleTests(TestCase):
    def test_no_draft_dialog_or_completion(self):
        for text, x, wanted in (
            ("❯ ", 2, "empty"),
            ("❯\u00a0/clear", 8, "clear"),
            ("❯ /clear", 8, "clear"),
            ("❯ /clear now", 8, None),
            ("❯ /cl", 5, None),
            ("❯ hello", 2, None),
            ("❯", 3, None),
        ):
            self.assertEqual(prompt_state(["────", text, "────"], x, 1), wanted)
        self.assertIsNone(prompt_state(["────", "❯", "────", "esc to interrupt"], 2, 1))
        self.assertIsNone(prompt_state(["text", "❯", "────"], 2, 1))

    def test_worker_emits_only_verified_command(self):
        from apps.claude_console import worker

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cli = Mock(pid=55)
        cli.create_time.return_value = 81
        cli.is_running.return_value = True
        nonce = str(uuid4())
        atomic(
            root / "clear-request.json",
            dict(id=nonce, old="old", game="zzz", pid=55, created=81, until=time.time() + 10),
        )
        driver = SimpleNamespace(resume="old")
        sink = Mock()
        sink.WriteConsoleInput.side_effect = len
        with (
            patch("apps.claude_console.target", return_value=(driver, root, cli)),
            patch("win32console.AttachConsole") as attach,
            patch("win32console.FreeConsole"),
            patch("apps.claude_console.inspect_console") as inspect,
        ):
            inspect.return_value = (sink, None)
            with self.assertRaises(BlockingIOError):
                worker("zzz", nonce)
            sink.WriteConsoleInput.assert_not_called()
            inspect.side_effect = [(sink, s) for s in ("empty", "empty", "clear")]
            worker("zzz", nonce)
            attach.assert_called_with(55)
            self.assertEqual(
                [
                    "".join(k.Char for k in call.args[0] if k.KeyDown)
                    for call in sink.WriteConsoleInput.call_args_list
                ],
                ["/clear", "\r"],
            )


class ClearTests(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(slots, "BASE", self.base))
        self.enterContext(patch.object(launch, "BASE", self.base))
        self.enterContext(patch("apps.claude_control.PROJECT", self.base))
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("unexpected process"))
        )
        self.shared = str(uuid4())
        exe = self.base / "claude.exe"
        exe.touch()
        atomic(
            self.base / ".local/claude-control.json",
            {
                "scope": "game-control/v1",
                "session_id": self.shared,
                "effort": "medium",
                "games": list(slots.TITLES),
                "cli": str(exe),
                "live": True,
            },
        )
        self.original = slots.prepare(self.shared, list(slots.TITLES))["sessions"]
        self.launch_id = self.original["zzz"]
        self.root = self.base / uuid4().hex
        atomic(launch.pointer("zzz"), {"key": self.root.name})
        self.pid = os.getpid()
        atomic(
            self.root / "host.json",
            dict(pid=self.pid, game="zzz", session=self.launch_id, effort="medium"),
        )
        atomic(self.root / "mcp.json", {"pid": self.pid})
        self.start("startup", self.launch_id)
        self.cli = Mock(pid=70)
        self.cli.create_time.return_value = 123
        self.cli.ppid.return_value = self.pid
        self.cli.is_running.return_value = True

    def start(self, source, sid):
        return hook(
            self.root,
            self.launch_id,
            dict(hook_event_name="SessionStart", source=source, session_id=sid),
        )

    def simulate(self, game, nonce):
        self.assertEqual(game, "zzz")
        (self.root / (nonce + ".clear-attempt")).touch()
        with patch("apps.claude_clear.psutil.Process") as process:
            process.return_value.parents.return_value = [self.cli]
            output = self.start("clear", self.next_id)
        self.assertEqual(output["hookSpecificOutput"]["additionalContext"], load_guide(game).text)

    def scope(self, game):
        return Binding.load(game, "replay"), self.root, self.cli

    def test_consecutive_clears_keep_mcp_reject_old_reply_and_preserve_others(self):
        for _ in range(2):
            old = Binding.load("zzz", "replay")
            self.next_id = str(uuid4())
            with (
                patch("apps.claude_console.target", side_effect=self.scope),
                patch("apps.claude_console.submit_clear", side_effect=self.simulate),
            ):
                self.assertEqual(clear_game("zzz"), 0)
            self.assertTrue(running(self.root, self.launch_id))
            self.assertEqual(launch.status(self.root, old), "other_session")
            new = Binding.load("zzz", "live")
            self.assertEqual(new.resume, self.next_id)
            self.assertEqual(launch.status(self.root, new), "ready")
            self.assertEqual(
                slots.routes(self.shared)["sessions"], dict(self.original, zzz=self.next_id)
            )
            self.assertEqual(read(self.base / "retired" / (old.resume + ".json"))["game"], "zzz")
            self.start("compact", self.next_id)
            self.assertEqual(conversation(read(self.root / "identity.json")), self.next_id)
            ref = "GA-CH-" + uuid4().hex[:12].upper()
            event = dict(
                ref=ref,
                kind="plan",
                game="zzz",
                mode="replay",
                preview=None,
                expires=time.time() + 10,
                options=["disc"],
                data=dict(kind="plan", game_id="zzz", mode="replay", allowed=["disc"]),
            )
            atomic(self.root / "pending.json", event)
            atomic(self.root / "sent.json", {"ref": ref, "binding": event_hash(event)})
            for sid in (old.resume, self.next_id):
                hook(
                    self.root,
                    self.launch_id,
                    dict(
                        hook_event_name="Stop",
                        session_id=sid,
                        last_assistant_message=json.dumps(
                            dict(ref=ref, choice="disc", scene=None, reason="ok")
                        ),
                    ),
                )
                self.assertEqual((self.root / (ref + ".json")).exists(), sid == self.next_id)
            (self.root / "pending.json").unlink()

    def test_wrong_or_unrequested_clear_cannot_claim_route(self):
        self.assertIsNone(self.start("clear", self.original["nte"]))
        self.assertEqual(slots.routes(self.shared)["sessions"], self.original)
        self.assertFalse(running(self.root, self.launch_id))

    def test_reject_busy_or_disabled(self):
        atomic(self.root / "pending.json", {"expires": time.time() + 30})
        with self.assertRaises(BlockingIOError):
            target("zzz")
        slots.prepare(self.shared, ())
        with self.assertRaises(ValueError):
            target("zzz")

    def test_timeout_never_retries(self):
        with (
            patch("apps.claude_console.target", side_effect=self.scope),
            patch("apps.claude_console.submit_clear") as submit,
        ):
            with self.assertRaises(TimeoutError):
                clear_game("zzz", timeout=0)
            submit.assert_called_once()
            self.assertEqual(slots.routes(self.shared)["sessions"], self.original)
            self.assertFalse((self.root / "clear-request.json").exists())
