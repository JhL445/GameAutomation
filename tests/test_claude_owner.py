"""No terminal, Claude call or game. Model the Windows venv shim and inherited hooks."""

import io
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps import claude_channel as channel
from apps import claude_owner
from apps.claude_transport import resident
from apps.growth import atomic, read
from apps.terra_context import GAMES
from scripts import claude_channel_host as host


def proc(pid, name, parent, args=(), started=100):
    return SimpleNamespace(
        pid=pid,
        name=lambda: name,
        parent=lambda: parent,
        cmdline=lambda: list(args),
        create_time=lambda: started,
    )


class ChannelOwnerTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(channel, "BASE", base))
        self.root = base / uuid4().hex
        self.sid = str(uuid4())
        self.host = dict(
            session=self.sid,
            pid=1001,
            started=90,
            protocol=channel.PROTOCOL,
            effort="medium",
            game="nte",
        )
        self.wrapper = proc(1001, "python.exe", None, started=90)
        self.args = [
            "claude",
            "--resume",
            self.sid,
            "--settings",
            str(self.root / "settings.json"),
            "--mcp-config",
            str(self.root / "servers.json"),
            "--dangerously-load-development-channels",
            "server:ga_control",
        ]
        self.cli = proc(1002, "claude.exe", self.wrapper, self.args)
        shim = proc(1003, "python.exe", self.cli)
        self.worker = proc(
            1004,
            "python.exe",
            shim,
            ["python", "-B", "-m", "apps.claude_channel", "serve", self.root.name],
        )
        self.peer = proc(2001, "claude.exe", self.cli, self.args + ["--fork-session"])
        self.reader = dict(pid=1004, started=100, ready=101)
        self.identity = dict(session=self.sid, started=101, conversation=str(uuid4()))
        for name, row in (("host", self.host), ("identity", self.identity), ("mcp", self.reader)):
            atomic(self.root / (name + ".json"), row)

    def invoke(self, child, command, event=None):
        stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(event).encode()))
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with (
            stdout,
            patch("sys.argv", ["channel", command, self.root.name]),
            patch("sys.stdin", stdin),
            patch("sys.stdout", stdout),
            patch.object(claude_owner.psutil, "Process", return_value=child),
        ):
            channel.main()

    def test_fork_cannot_clear_claim_or_respond_for_any_game(self):
        pending = dict(ref="GA-CH-112233445566")
        atomic(self.root / "pending.json", pending)
        child = proc(2002, "python.exe", proc(2003, "bash.exe", self.peer))
        with (
            patch.object(channel, "serve") as serve,
            patch.object(channel, "hook", wraps=channel.hook) as hook,
        ):
            for game in GAMES:
                with self.subTest(game=game):
                    atomic(self.root / "host.json", dict(self.host, game=game))
                    self.invoke(
                        child, "hook", dict(hook_event_name="SessionStart", session_id=str(uuid4()))
                    )
                    self.invoke(
                        child,
                        "hook",
                        dict(hook_event_name="Stop", session_id=self.identity["conversation"]),
                    )
                    self.invoke(child, "serve")
                    self.assertEqual(self.identity, read(self.root / "identity.json"))
                    self.assertEqual(self.reader, read(self.root / "mcp.json"))
                    self.assertEqual(pending, read(self.root / "pending.json"))
            hook.assert_not_called()
            serve.assert_not_called()

    def test_original_cli_preserves_conversation_after_clear(self):
        self.invoke(
            self.worker,
            "hook",
            dict(
                hook_event_name="SessionStart",
                session_id=self.identity["conversation"],
                source="compact",
            ),
        )
        current = read(self.root / "identity.json")
        self.assertEqual(current["conversation"], self.identity["conversation"])
        self.assertEqual(current["source"], "compact")
        self.assertEqual(current["session"], self.sid)
        with patch.object(channel, "serve") as serve:
            self.invoke(self.worker, "serve")
            serve.assert_not_called()  # verified v2 reader already registered
            (self.root / "mcp.json").unlink()
            self.invoke(self.worker, "serve")
            serve.assert_called_once()

    def test_reused_pid_wrong_settings_and_disguised_fork_fail_closed(self):
        with patch.object(claude_owner.psutil, "Process", return_value=self.worker):

            def accepted(**changes):
                return claude_owner.verified_owner(
                    self.root, self.host, dict(self.reader, **changes)
                )

            self.assertIs(accepted(), self.cli)
            self.assertIsNone(accepted(started=99))
            self.assertIsNone(accepted(ready=99))
            self.host["started"] = 1
            self.assertIsNone(accepted())
            self.host["started"] = 90
            self.args.append("--fork-session")
            self.assertIsNone(accepted())
            self.args.pop()
            self.args[4] = "unrelated/settings.json"
            self.assertIsNone(accepted())

    def test_parked_or_conflicting_reader_never_dispatches_or_falls_back(self):
        cfg = SimpleNamespace(
            resume=self.identity["conversation"],
            scope_game="nte",
            effort="medium",
            claude=None,
            transport="auto",
        )
        meta = dict(
            parkedJobId="job",
            kind="interactive",
            pid=1002,
            procStart=(11644473600 + 100) * 10000000,
        )
        with (
            patch.object(host, "active_root", return_value=self.root),
            patch.object(host, "alive", return_value=True),
            patch.object(claude_owner.psutil, "pid_exists", return_value=True),
            patch.object(claude_owner.psutil, "Process", return_value=self.worker),
            patch.object(claude_owner, "read", return_value=meta),
        ):
            self.assertEqual(host.status(self.root, cfg), "parked")
            with self.assertRaises(BlockingIOError):
                resident(cfg)
            meta["procStart"] = 1  # old PID metadata is ignored
            self.assertEqual(resident(cfg), self.root)
            meta.pop("parkedJobId")
            self.worker.parent = lambda: self.peer
            self.assertEqual(host.status(self.root, cfg), "registration_conflict")
            with self.assertRaises(BlockingIOError):
                resident(cfg)
