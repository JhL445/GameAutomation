"""Offline five-host routing. No CLI process, network traffic or live inputs."""

import json
import os
import tempfile
import time
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps import claude_sessions as slots
from apps.claude_channel import PROTOCOL, deliver, hook
from apps.claude_context import context_snapshot
from apps.claude_control import Binding, ClaudeControl
from apps.claude_guide import Guide, load_guide
from apps.claude_transport import exchange, resident
from apps.growth import atomic, read
from scripts import claude_channel_host as host
from tests.test_claude_transport import ControlledPeer


class Sessions(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.base / "claude.exe").touch()
        self.enterContext(patch.object(slots, "BASE", self.base))
        self.enterContext(patch.object(host, "BASE", self.base))
        self.enterContext(patch("apps.claude_control.PROJECT", self.base))
        self.enterContext(
            patch.object(slots, "transcript", side_effect=lambda sid: self.base / (sid + ".jsonl"))
        )
        self.enterContext(patch.object(host, "cli_owner", return_value=None))
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("Unexpected process"))
        )
        self.sid = str(uuid4())
        self.settings = {
            "scope": "game-control/v1",
            "session_id": self.sid,
            "effort": "medium",
            "live": True,
            "games": list(slots.TITLES),
            "cli": str(self.base / "claude.exe"),
        }
        atomic(self.base / ".local/claude-control.json", self.settings)
        self.shared = Binding.load("starrail", "live")
        self.games = tuple(slots.TITLES)

    def start(self, g):
        cfg = Binding.load(g, "live")
        root = self.base / uuid4().hex
        atomic(host.pointer(g), {"key": root.name})
        atomic(
            root / "host.json",
            {
                "game": g,
                "session": cfg.resume,
                "protocol": PROTOCOL,
                "effort": "medium",
                "pid": os.getpid(),
            },
        )
        hook(root, cfg.resume, {"hook_event_name": "SessionStart", "session_id": cfg.resume})
        peer = ControlledPeer(root, cfg.resume)
        peer.start()
        self.addCleanup(peer.close)
        until = time.monotonic() + 2
        while not (root / "mcp.json").exists() and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(resident(cfg), root)
        return peer

    def test_first_run_and_resume(self):
        self.assertFalse((self.base / "routes.json").exists())
        slots.prepare(self.sid, self.games)
        ids = set()
        for g in self.games:
            cfg = Binding.load(g, "live")
            ids.add(cfg.resume)
            self.assertNotEqual(cfg.resume, self.sid)
            self.assertEqual(cfg, Binding.load(g, "replay"))
            self.assertEqual(cfg.scope_game, g)
            cmd = host.configuration(cfg, self.base / g)
            self.assertEqual(cmd[cmd.index("--session-id") + 1], cfg.resume)
            self.assertNotIn("--model", cmd)
            self.assertNotIn("--fork-session", cmd)
            self.assertIn("--remote-control", cmd)
            self.assertNotIn("--resume", cmd)
            self.assertIn("server:ga_control", cmd)
            slots.transcript(cfg.resume).write_text("{}", encoding="utf8")
            reboot = host.configuration(cfg, self.base / g)
            self.assertIn("--resume", reboot)
            self.assertNotIn("--session-id", reboot)
        self.assertEqual(len(ids), 5)
        host.select_mode(self.shared, ())
        self.assertEqual(Binding.load("zzz", "live"), self.shared)
        slots.prepare(self.sid, self.games)
        self.assertEqual(ids, {Binding.load(g, "live").resume for g in self.games})

    def test_reject_unregistered_removed_or_wrong_profile(self):
        slots.prepare(self.sid, ("nte",))
        with self.assertRaises(BlockingIOError):
            Binding.load("zzz", "live")
        cfg = Binding.load("nte", "live")
        with self.assertRaises(ValueError):
            ClaudeControl(cfg, "live", "genshin")
        with self.assertRaises(ValueError):
            exchange(cfg, {"game": "zzz"}, b"", None)
        slots.transcript(cfg.resume).write_text("{}", encoding="utf8")
        slots.remember(cfg)
        slots.transcript(cfg.resume).unlink()
        with self.assertRaises(FileNotFoundError):
            slots.session_flags(cfg)
        doc = slots.routes(self.sid)
        doc["sessions"]["zzz"] = cfg.resume
        atomic(self.base / "routes.json", doc)
        with self.assertRaises(ValueError):
            Binding.load("nte", "replay")

    def test_one_command_reopens_only_missing_games(self):
        slots.prepare(self.sid, self.games)
        peers = {g: self.start(g) for g in self.games}
        with (
            patch.object(host.shutil, "which", return_value="wt.exe"),
            patch("subprocess.Popen") as open_tabs,
        ):
            self.assertEqual(host.pool(self.shared, wait=0), 0)
            open_tabs.assert_not_called()
            atomic(peers["genshin"].root / "ended.json", {"code": 0})
            with self.assertRaises(ConnectionError):
                resident(Binding.load("genshin", "live"))
            self.assertEqual(host.pool(self.shared, wait=0), 1)
            cmd = open_tabs.call_args.args[0]
            self.assertEqual(cmd.count("new-tab"), 1)
            self.assertEqual(cmd[-2:], ["host", "genshin"])
            self.assertNotIn("zzz", cmd)
        command = host.tab_command("wt.exe", self.games)
        self.assertEqual(command.count("new-tab"), 5)
        self.assertEqual(command.count(";"), 4)
        self.assertEqual(command.count("host"), 5)

    def test_wrong_game_rejected_even_at_mcp_boundary(self):
        slots.prepare(self.sid, self.games)
        p = self.start("nte")
        wrong = {"ref": "GA-CH-010203040506", "game": "zzz", "expires": time.time() + 25}
        atomic(p.root / "pending.json", wrong)
        with patch("apps.claude_channel.validate_event") as check:
            deliver(p.root, p.sid, lambda msg: self.fail("crossed game boundary"))
            check.assert_not_called()
        with self.assertRaises(BlockingIOError):
            host.select_mode(self.shared, ())
        self.assertEqual(slots.routes(self.sid)["mode"], "games")

    def test_boot_uses_one_terminal_and_does_not_reuse_a_recycled_pid(self):
        with (
            patch.object(host.shutil, "which", return_value="wt.exe"),
            patch("subprocess.Popen") as tabs,
        ):
            host.pool(self.shared, wait=0)
            tabs.assert_called_once()
            self.assertEqual(tabs.call_args.args[0], host.tab_command("wt.exe", self.games))
        peer = self.start("zzz")
        cfg = Binding.load("zzz", "replay")
        meta = read(peer.root / "host.json")
        atomic(peer.root / "host.json", dict(meta, started=0))
        self.assertEqual(host.terminal_state(cfg), "stopped")

    def test_no_delivery_from_stale_dedicated_controller(self):
        from apps.claude_transport import send_event

        slots.prepare(self.sid, self.games)
        peer = self.start("zzz")
        cfg = Binding.load("zzz", "replay")
        host.select_mode(self.shared, ())
        with self.assertRaises(BlockingIOError):
            send_event(peer.root, cfg, {"game": "zzz"}, None, None)
        self.assertFalse(peer.events)

    def test_guide_update_requires_a_valid_receipt_and_does_not_change_actions(self):
        slots.prepare(self.sid, ["zzz"])
        peer = self.start("zzz")
        agent = ClaudeControl(
            Binding.load("zzz", "replay"), "replay", "zzz", root=self.base / "mail", timeout=4
        )
        payload = {"candidate": {"disc": {"cost": 60}}, "budget": 120}
        original = load_guide("zzz")
        changed = Guide("zzz", original.text + "\n更新后的常驻规则")
        with patch("apps.claude_guide.load_guide", return_value=changed):
            peer.choices = ["outside_allowed", "disc", "disc"]
            with self.assertRaisesRegex(ValueError, "rejected"):
                agent._ask("zzz", "plan", payload)
            self.assertFalse((peer.root / "guide.json").exists())
            for _ in range(2):
                agent._ask("zzz", "plan", payload)
        self.assertEqual(["game_guide" in e["data"] for e in peer.events], [True, True, False])
        self.assertEqual(len({tuple(e["options"]) for e in peer.events}), 1)
        self.assertIn("更新后的常驻规则", peer.events[1]["data"]["game_guide"])
        self.assertEqual(agent.records[-1]["guide_revision"], changed.revision)
        self.assertFalse(agent.records[-1]["guide_refreshed"])
        # A reverted file takes precedence over a previous inline update.
        agent._ask("zzz", "plan", payload)
        self.assertTrue(agent.records[-1]["guide_refreshed"])
        self.assertIn(original.text, peer.events[-1]["data"]["game_guide"])

    def test_manual_compaction_is_separate_from_subsequent_inputs(self):
        file = self.base / "ctx"
        rows = [
            {
                "sessionId": self.sid,
                "subtype": "compact_boundary",
                "compactMetadata": {
                    "trigger": "manual",
                    "preTokens": 80234,
                    "postTokens": 9543,
                    "durationMs": 20127,
                },
            }
        ]

        def store():
            file.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")

        with patch("apps.claude_context.transcript", return_value=file):
            store()
            self.assertIsNone(context_snapshot(self.sid)["last_input"])
            for amount in (43210, 45000):
                rows.append(
                    {
                        "sessionId": self.sid,
                        "type": "assistant",
                        "message": {
                            "usage": {
                                "input_tokens": amount,
                                "cache_creation_input_tokens": 1,
                                "cache_read_input_tokens": 2,
                            }
                        },
                    }
                )
            store()
            state = context_snapshot(self.sid)
            self.assertEqual(state["last_input"], 45003)
            self.assertEqual(state["boundaries"][0]["next_input"], 43213)
