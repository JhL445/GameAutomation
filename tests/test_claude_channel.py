"""In-process channel harness. No live CLI, external services, or game inputs."""

import io
import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps.claude_channel import PROTOCOL, SCENE, deliver, hook, serve
from apps.genshin.growth import candidates
from apps.growth import atomic, read
from scripts.claude_channel_host import (
    configuration,
    current_terminal,
    host_environment,
    open_or_reuse,
    status,
)
from tests.channel_training import event_for, replay
from tests.test_genshin_training import sample, weapon


class ChannelTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sid = str(uuid4())
        self.cfg = SimpleNamespace(
            resume=self.sid,
            effort="medium",
            claude="mock",
            transport="auto",
        )
        atomic(
            self.root / "host.json",
            {
                "pid": os.getpid(),
                "session": self.sid,
                "model": "legacy-host-metadata",
                "effort": self.cfg.effort,
                "protocol": PROTOCOL,
            },
        )
        self.facts = dict(sample(), weapon=weapon(), uid="private")
        self.event = event_for(self.facts, candidates(self.facts), "GA-CH-012345ABCDEF")

    def start(self):
        hook(
            self.root,
            self.sid,
            {"hook_event_name": "SessionStart", "session_id": self.sid},
        )
        atomic(self.root / "mcp.json", {"pid": os.getpid()})

    def stop(self, ref, choice="乙本", **extras):
        answer = {"ref": ref, "choice": choice, "scene": SCENE, "reason": "回放"}
        hook(
            self.root,
            self.sid,
            dict(
                {
                    "session_id": self.sid,
                    "hook_event_name": "Stop",
                    "last_assistant_message": json.dumps(answer),
                },
                **extras,
            ),
        )

    def test_inline_command_uses_current_terminal_and_never_steals_a_session(self):
        with (
            patch("scripts.claude_channel_host.terminal_state", return_value="stopped") as state,
            patch("scripts.claude_channel_host.cli_owner", return_value=None) as owner,
            patch("scripts.claude_channel_host.host", return_value=0) as inline,
            patch("subprocess.Popen", side_effect=AssertionError("unexpected window")),
        ):
            self.assertEqual(current_terminal(self.cfg, status_only=True), 0)
            inline.assert_not_called()
            self.assertEqual(current_terminal(self.cfg), 0)
            inline.assert_called_once_with(self.cfg)
            inline.reset_mock()
            owner.return_value = 7
            self.assertEqual(current_terminal(self.cfg), 1)
            state.return_value = "ready"
            self.assertEqual(current_terminal(self.cfg), 0)
            state.return_value = "waiting_session"
            self.assertEqual(current_terminal(self.cfg), 1)
            inline.assert_not_called()

    def test_reuse_active_or_pending_terminal_without_new_windows(self):
        with (
            patch("scripts.claude_channel_host.active_root", return_value=self.root),
            patch("subprocess.Popen", side_effect=AssertionError("unexpected window")),
        ):
            self.assertEqual(open_or_reuse(self.cfg, wait=0), "waiting_session")
            self.start()
            self.assertEqual(open_or_reuse(self.cfg), "ready")
            self.cfg.resume = str(uuid4())
            with self.assertRaises(BlockingIOError):
                open_or_reuse(self.cfg)

    def test_mobile_cold_start_only_opens_the_host_without_terminal_input(self):
        with (
            patch(
                "scripts.claude_channel_host.terminal_state",
                side_effect=[
                    "stopped",
                    "stopped",
                    "waiting_session",
                    "waiting_channel",
                    "ready",
                ],
            ),
            patch("scripts.claude_channel_host.cli_owner", return_value=None),
            patch("subprocess.Popen") as launch,
            patch("scripts.claude_channel_host.time.sleep"),
        ):
            launch.return_value.poll.return_value = None
            self.assertEqual(open_or_reuse(self.cfg), "ready")
            launch.assert_called_once()
            self.assertEqual(
                launch.call_args.args[0][1:],
                ["-B", "-m", "scripts.claude_channel_host", "host"],
            )
            self.assertNotIn("stdin", launch.call_args.kwargs)
            launch.return_value.terminate.assert_not_called()

    def test_mobile_start_respects_other_owner_and_cli_only_mode(self):
        with (
            patch("scripts.claude_channel_host.terminal_state", return_value="stopped"),
            patch("scripts.claude_channel_host.cli_owner", return_value=7),
            patch("subprocess.Popen", side_effect=AssertionError("unexpected window")),
        ):
            with self.assertRaises(BlockingIOError):
                open_or_reuse(self.cfg)
            self.cfg.transport = "cli"
            with self.assertRaises(ValueError):
                open_or_reuse(self.cfg)

    def test_model_native_compact_window_unless_user_overrides_it(self):
        key = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
        with patch.dict(os.environ, {}, clear=True):
            self.assertNotIn(key, host_environment())
            self.assertNotIn(key, os.environ)
            os.environ[key] = "200000"
            self.assertEqual(host_environment()[key], "200000")

    def test_interactive_flags_bind_no_prompt_or_builtin_tools(self):
        cmd = configuration(self.cfg, self.root)
        self.assertEqual(cmd[cmd.index("--resume") + 1], self.sid)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--remote-control", cmd)
        self.assertNotIn("--model", cmd)
        self.assertEqual(cmd[-1], "server:ga_control")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__ga_control__current_frame")
        for key in ("-p", "--fork-session", "--dangerously-skip-permissions"):
            self.assertNotIn(key, cmd)
        self.assertEqual(
            read(self.root / "servers.json")["mcpServers"]["ga_control"]["command"],
            sys.executable,
        )

    def test_mcp_protocol_and_no_unscoped_tools(self):
        stream = io.BytesIO()
        requests = [
            {
                "id": 0,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            },
            {"method": "notifications/initialized"},
            {"id": 1, "method": "ping"},
            {"id": 2, "method": "tools/call"},
        ]
        serve(self.root, self.sid, [json.dumps(msg) for msg in requests], stream)
        hello, ping, err = map(json.loads, stream.getvalue().splitlines())
        self.assertEqual(
            hello["result"]["capabilities"],
            {"experimental": {"claude/channel": {}}, "tools": {}},
        )
        self.assertEqual(ping["result"], {})
        self.assertEqual(err["error"]["code"], -32602)

    def test_no_stale_event_no_duplicates_no_wrong_session(self):
        emit = []
        atomic(self.root / "pending.json", self.event)
        deliver(self.root, self.sid, emit.append)
        self.assertFalse(emit)
        self.start()
        for changed in (
            {"expires": 0},
            {"mode": "live"},
            {"game": "other"},
            {"ref": "../x"},
        ):
            atomic(self.root / "pending.json", {**self.event, **changed})
            deliver(self.root, self.sid, emit.append)
        self.assertFalse(emit)
        atomic(self.root / "pending.json", self.event)
        for _ in range(2):
            deliver(self.root, self.sid, emit.append)
        self.assertEqual(len(emit), 1)
        self.assertNotIn("private", str(emit))
        ref = self.event["ref"]
        receipt = self.root / (ref + ".json")
        self.stop(ref, session_id="different")
        self.stop(ref, agent_id="other")
        self.stop("stale")
        self.stop(ref, "alien")
        self.assertFalse(receipt.exists())
        self.stop(ref)
        self.stop(ref, "丙本")
        self.assertEqual(read(receipt)["response"]["choice"], "乙本")

    def test_rebinding_and_unexpected_trace_fields_block_delivery(self):
        self.start()
        hidden = dict(self.event["target"], account="hidden")
        atomic(self.root / "pending.json", dict(self.event, target=hidden))
        deliver(self.root, self.sid, lambda _: self.fail("Unexpected account field"))
        self.cfg.effort = "other"
        self.assertEqual(status(self.root, self.cfg), "binding_changed")
        hook(
            self.root,
            self.sid,
            {"hook_event_name": "SessionStart", "session_id": "other"},
        )
        atomic(self.root / "pending.json", self.event)
        deliver(self.root, self.sid, lambda _: self.fail("Session switched"))

    def test_ia_receives_answer_once_and_reuses_cache(self):
        self.start()
        self.assertEqual(status(self.root, self.cfg), "ready")
        calls = []

        def notify(msg):
            calls.append(msg)
            self.stop(msg["params"]["meta"]["ref"])

        with patch(
            "tests.channel_training.time.sleep",
            side_effect=lambda _: deliver(self.root, self.sid, notify),
        ):
            result = replay(self.root, self.cfg, self.facts)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["origin"], "Claude")
        self.assertTrue(result["matched"])
        self.assertEqual(result["cache_origin"], "history")
        self.assertFalse((self.root / "pending.json").exists())

    def test_rejected_answer_cannot_be_counted_as_correct(self):
        self.start()

        def reject(msg):
            self.stop(msg["params"]["meta"]["ref"], "丁本")

        with patch(
            "tests.channel_training.time.sleep",
            side_effect=lambda _: deliver(self.root, self.sid, reject),
        ):
            result = replay(self.root, self.cfg, self.facts)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(result["matched"])
        self.assertEqual(result["origin"], "local")

    def test_no_failure_or_expiry_can_trigger_fallback_to_a_model(self):
        self.start()
        ref = self.event["ref"]
        atomic(self.root / "pending.json", self.event)
        deliver(self.root, self.sid, lambda _: None)
        atomic(self.root / "pending.json", dict(self.event, expires=time.time() - 2))
        self.stop(ref)
        self.assertFalse((self.root / (ref + ".json")).exists())
        atomic(self.root / "ended.json", {})
        self.assertEqual(status(self.root, self.cfg), "stopped")
        rec = replay(self.root, self.cfg, self.facts)
        self.assertEqual(rec["status"], "unverified")
        self.assertFalse(rec["matched"])
