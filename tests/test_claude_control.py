"""Exercise the real mailbox and IA against an offline stand-in for the CLI and input port."""

import asyncio
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from apps.claude_control import Binding, ClaudeControl, packet
from apps.growth import read
from apps.starrail.live import run_task
from apps.terra import SCHEMA, live_advisor
from apps.terra_context import GAMES, context
from ext_intf import LaunchError
from tests.test_daily_automation import route
from tests.test_daily_route import daily
from tests.test_local_agent import obs


class ControllerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Binding("mock-claude", str(uuid4()), "claude-opus-5-5", "medium")
        self.calls = []
        self.cancel = Event()
        self.agent = ClaudeControl(self.cfg, "live", "starrail", root=self.root, cancel=self.cancel)
        self.reply = dict(choice="observe", scene="DAILY_TRAINING", reason="任务菜单已出现")
        self.enterContext(patch("apps.terra.preview", return_value=b"sample"))
        self.enterContext(patch("apps.claude_cli.subprocess.run", side_effect=self.local_model))
        self.enterContext(patch("apps.terra.queue", side_effect=AssertionError("Second agent")))

    def local_model(self, cmd, **kwargs):
        self.assertIn("--restricted", cmd)
        self.assertEqual(cmd[cmd.index("--resume") + 1], self.cfg.resume)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertNotIn("--fork-session", cmd)
        data = json.loads(kwargs["input"])["message"]["content"]
        self.calls.append(data)
        prompt = data[0]["text"]
        state = json.loads(prompt[prompt.index('{"game"') :])
        self.assertNotIn("references", state)
        self.assertNotIn("Ext-Agent-Handbook.md", prompt)
        self.assertIn("limits", state)
        ref = state["ref"]
        out = dict(
            type="result",
            subtype="success",
            session_id=self.cfg.resume,
            result=json.dumps(dict({"ref": ref}, **self.reply)),
        )
        return SimpleNamespace(returncode=0, stdout=json.dumps(out).encode())

    def test_unblocked_pair_reaches_control_only_with_fresh_frames(self):
        job = route()
        job.phase = "daily"
        camera, vp, control = Mock(), Mock(), Mock()
        sequence = []

        def capture(**kwargs):
            n = len(sequence) + 1
            sequence.append(obs("DAILY_TRAINING", daily(99 if n < 7 else 500), n=n))
            return sequence[-1].frame

        camera.capture.side_effect = capture
        vp.process = AsyncMock(side_effect=lambda _: sequence[-1])
        asyncio.run(run_task(job, camera, vp, control, max_steps=1, advisor=self.agent))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.agent.records[-1]["status"], "received")
        self.assertTrue(self.agent.records[-1]["session_verified"])
        control.perform.assert_called_once()
        self.assertEqual(control.perform.call_args.args[0].frame_id, 8)

    def test_no_claim_when_pending_even_if_claude_says_to_advance(self):
        job = route()
        job.phase, job.pending = "daily", ("task", 100)
        camera, vp, control = Mock(), Mock(), Mock()
        frames = [obs("DAILY_TRAINING", daily(99), n=i) for i in range(1, 7)]
        camera.capture.side_effect = [x.frame for x in frames]
        vp.process = AsyncMock(side_effect=frames)
        self.reply.update(choice="advance", scene="WORLD")
        with self.assertRaises(LaunchError):
            asyncio.run(run_task(job, camera, vp, control, max_steps=1, advisor=self.agent))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.agent.records[-1]["status"], "invalid")
        control.perform.assert_not_called()
        self.assertFalse(list(self.root.glob("*/answer.json")))

    def test_game_scoped_options_and_decisions(self):
        for game in GAMES:
            with self.subTest(game=game):
                agent = ClaudeControl(self.cfg, "live", game, root=self.root)
                self.reply.update(choice="relocate", scene="WORLD")
                answer = agent.review(
                    game,
                    "world",
                    "timeout",
                    0,
                    3,
                    None,
                    control={
                        "targets": {"relocate": ["WORLD"]},
                        "allowed": ["relocate", "hold"],
                        "episode": "private-episode",
                        "account": "private-account",
                    },
                )
                self.assertEqual(answer["choice"], "relocate")
                self.assertIn("先核未决", self.calls[-1][0]["text"])
                self.assertNotIn("private-", str(self.calls[-1]))
                self.assertEqual(self.calls[-1][1]["type"], "image")
                self.assertEqual(
                    read(self.root / answer["id"] / "closed.json")["provider"], "Claude"
                )
        self.assertFalse(list(self.root.glob("*/evidence.png")))

    def test_plans_have_no_account_or_control_port(self):
        for game, choice in (
            ("starrail", "adopt"),
            ("zzz", "disc"),
            ("nte", "coin"),
            ("wuthering", "adopt"),
        ):
            agent = ClaudeControl(self.cfg, "live", game, root=self.root)
            self.reply.update(choice=choice, scene=None)
            result = agent._ask(
                game,
                "plan",
                dict(
                    candidate={choice: {}},
                    budget=40,
                    snapshot={
                        "account": "private",
                        "uid": "private",
                        "trace": "private",
                        "stats": [str(self.root / "private")],
                    },
                ),
            )
            self.assertEqual(result["choice"], choice)
            self.assertIn("本轮预算", self.calls[-1][0]["text"])
            self.assertEqual(len(self.calls[-1]), 1)
            self.assertNotIn("private", str(self.calls[-1]))

    def test_unowned_close_wrong_ref_unlisted_actions_and_cancel(self):
        for i, changes in enumerate(
            (
                dict(choice="abort"),
                dict(ref="old"),
                dict(choice="key"),
                dict(x=2),
                dict(scene="WORLD"),
            )
        ):
            self.reply = dict(choice="observe", reason="test", scene="DAILY")
            self.reply.update(changes)
            if i == 4:
                self.cancel.set()
            answer = self.agent.review(
                "starrail",
                f"test{i}",
                "timeout",
                0,
                3,
                None,
                control={"allowed": ["observe", "abort"], "owned": False},
            )
            self.assertEqual(answer["choice"], "hold")
        self.assertEqual(len(self.calls), 4)
        self.assertFalse(list(self.root.glob("*/answer.json")))
        with self.assertRaises(ValueError):
            live_advisor("zzz", claude=True, session="other")

    def test_mismatched_review_context_rejected(self):
        req = dict(
            schema=SCHEMA,
            game="starrail",
            kind="review",
            mode="live",
            context=context("nte", "review", {}),
            preview_sha256=sha256(b"x").hexdigest(),
        )
        with self.assertRaises(ValueError):
            packet(req, b"x")
