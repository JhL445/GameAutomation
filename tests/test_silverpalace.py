"""Synthetic evidence only. No game, real model request or persistent bindings."""

import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import numpy as np

from apps import claude_sessions as sessions
from apps.claude_channel import validate_event
from apps.claude_control import Binding, ClaudeControl
from apps.claude_guide import load_guide
from apps.claude_transport import make_event
from apps.growth import atomic
from apps.node_control import Workflow
from apps.silverpalace.agent import Observer
from apps.terra import submit
from apps.terra_context import GAMES, preflight
from scripts.silverpalace_replay import run
from tests.test_visual_control import frame
from visual_processing import VisualProcessor
from visual_processing.games.silverpalace import interpret
from visual_processing.trace import load_sample, record_frame
from visual_processing.visual import TextLine

GAME = "silverpalace"


def lines(*words):
    return [TextLine(s, (50, 100 + 30 * i, 300, 125 + 30 * i)) for i, s in enumerate(words)]


class Menus(TestCase):
    def test_counters_are_not_interchangeable(self):
        scene, facts, boxes, issues = interpret(
            lines(
                "城中漫游",
                "足迹 ８０ / １００",
                "累计消耗150点精力",
                "精力 42/240",
                "空闲行程 81/300",
                "领取",
            )
        )
        self.assertEqual(scene, "DAILY")
        self.assertFalse(issues)
        self.assertEqual(
            (
                facts["steps"]["value"],
                facts["vitality"]["value"],
                facts["free_time"]["value"],
            ),
            (80, 42, 81),
        )
        self.assertIn("claim_text", facts)
        self.assertNotIn("claimed", facts)
        self.assertTrue(boxes)

    def test_other_pages_and_languages(self):
        for page, terms in {
            "MAIL": ("信箱", "全部领取"),
            "DAILY": ("City Roaming", "Steps 40/100"),
            "SIGN_IN": ("累計登入", "簽到"),
            "TRIALS": ("历练", "难度"),
            "PROPERTY": ("城市事务", "房产证券"),
            "PASS": ("侦探行令", "当日纪事"),
            "SETTLEMENT": ("挑战成功", "再次挑战"),
        }.items():
            self.assertEqual(interpret(lines(*terms))[0], page)

    def test_reject_ambiguous_pages_and_conflicting_totals(self):
        self.assertEqual(interpret(lines("领取"))[0], "UNKNOWN")
        self.assertEqual(interpret(lines("城中漫游", "足迹", "信箱", "全部领取"))[0], "UNKNOWN")
        _, facts, _, issues = interpret(
            lines("城中漫游", "足迹40/100", "足迹60/100", "消耗精力100/150")
        )
        self.assertNotIn("vitality", facts)
        self.assertNotIn("steps", facts)
        self.assertIn("ambiguous_steps", issues)

    def test_workflow_never_turns_full_steps_into_a_receipt(self):
        sm = Workflow(GAME)
        for event in ("recorded", "hud", "open", "available"):
            sm.signal(event)
        self.assertEqual(sm.current, "rewards")
        with self.assertRaises(ValueError):
            sm.signal("verified")
        self.assertEqual(sm.signal("receipt"), "daily")


class Replay(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.native = replace(frame(game=GAME), pixels=np.zeros((1080, 1920, 4), np.uint8))
        self.ocr = AsyncMock()
        self.ocr.read.return_value = lines("城中漫游", "足迹100/100", "领取")
        self.processor = VisualProcessor(ocr=self.ocr)

    def sample(self, i):
        t = self.native.captured_ns + i * 500_000_000
        return record_frame(
            replace(self.native, frame_id=i, captured_ns=t, received_ns=t, ready_ns=t),
            self.root,
        )

    def test_raw_frames_round_trip_and_missing_evidence(self):
        paths = [self.sample(i) for i in (1, 2, 7)]

        async def collect():
            return [x async for x in run(paths, self.processor)]

        with patch.object(
            ClaudeControl, "configured", side_effect=AssertionError("unexpected agent")
        ):
            rows = asyncio.run(collect())
        self.assertEqual(
            [r["intent"] for r in rows],
            ["await_second_frame", "inspect_tier_receipts", "await_second_frame"],
        )
        self.assertEqual(rows[1]["node"], "daily.DAILY")
        self.assertEqual(rows[1]["evidence"], (1, 2))
        self.assertFalse(any(r["input_allowed"] for r in rows))

    def test_unknown_hud_and_untrusted_sequence(self):
        observer = Observer()
        f = load_sample(self.sample(1))[1]
        obs = asyncio.run(self.processor.process(f, level="L1"))
        self.assertEqual(obs.scene, "UNKNOWN")
        self.ocr.read.assert_not_awaited()
        self.assertEqual(observer.observe(obs).intent, "retain_for_review")
        for other in (
            f,
            self.native,
            replace(f, session_id="other"),
            replace(f, input_ready=True),
        ):
            with self.assertRaises(ValueError):
                observer.observe(replace(obs, frame=other))

    def test_bound_practice_plan_and_patch_with_local_peer(self):
        from unittest.mock import Mock

        from apps.silverpalace.delegation import PATCH, consult, plan
        from apps.silverpalace.practice import Practice

        cfg = Binding("unused", str(uuid4()), "medium", False, "channels", "restricted", GAME)
        advisor = ClaudeControl(cfg, "replay", GAME, root=self.root, timeout=5)
        images = [load_sample(self.sample(i))[1] for i in (1, 2, 3, 4)]
        responses = iter(
            [("need_team", "TRIALS"), ("inspector", "TRIALS"), ("learn_branch", "SEEK")]
        )

        def peer(req, image, record, recapture):
            ev = make_event(req, image)
            self.assertEqual(ev["data"]["control"]["scope"], "sp_practice_v1")
            validate_event(ev)
            with self.assertRaises(ValueError):
                validate_event(dict(ev, mode="live"))
            choice, scene = next(responses)
            self.assertIn(choice, ev["options"])
            self.assertFalse(recapture[1].trigger.input_ready)
            record.update(frame_read=True, transport="channels")
            submit(req["id"], choice, "依据已核对的画面", scene, root=self.root)

        facts = {"target_label": "目标", "alternatives": {"inspector": "督察的管制"}}
        with patch.object(advisor, "_dispatch", side_effect=peer) as mock:
            self.assertEqual(
                plan(advisor, Mock(), images[2], facts, images[0], images[1]),
                "inspector",
            )
            self.assertEqual(consult(advisor, Mock(), images[3], "seek", PATCH, {}), "learn_branch")
        self.assertEqual(mock.call_count, 3)
        la = Practice({}, stage="agent")
        la.change(1, "list")
        self.assertFalse(la.handoff(2, "riot", facts))
        self.assertTrue(la.handoff(2, "inspector", facts))
        self.assertEqual(la.phase, "list")
        self.assertEqual(la.counts, {})
        self.assertFalse(la.handoff(3, "learn_branch", facts))
        la.change(5, "seek")
        la.last_scene = "SEEK"
        la.entered = True
        self.assertTrue(la.handoff(12, "learn_branch", {"marker_x": 818}))
        self.assertEqual(la.coarse_at, 90)
        self.assertFalse(la.handoff(13, "learn_branch", {"marker_x": 815}))
        self.assertFalse(la.handoff(14, "claim", {"marker_x": 815}))

    def test_channel_handoff_with_a_fake_peer_only(self):
        cfg = Binding("unused", str(uuid4()), "medium", False, "channels", "restricted", GAME)
        advisor = ClaudeControl(cfg, "replay", GAME, root=self.root, timeout=5)
        observer = Observer()
        f = load_sample(self.sample(1))[1]
        self.ocr.read.return_value = []
        obs = asyncio.run(self.processor.process(f))
        self.assertEqual(observer.observe(obs).intent, "retain_for_review")

        def peer(req, image, record, **kwargs):
            event = make_event(req, image)
            self.assertEqual(event["options"], ["observe", "hold"])
            self.assertIn("示范标注", event["data"]["rules"])
            with self.assertRaises(ValueError):
                validate_event(dict(event, mode="live"))
            with self.assertRaises(ValueError):
                validate_event(dict(event, options=["control"]))
            submit(req["id"], "observe", "标题与足迹可见", "DAILY", root=self.root)

        with patch.object(advisor, "_dispatch", side_effect=peer) as mock:
            reply = observer.request_label(advisor, f)
        mock.assert_called_once()
        self.assertEqual(reply["scene"], "DAILY")
        self.assertIsNone(observer.node)


class Channel(TestCase):
    def test_dedicated_route_no_live_fallback(self):
        self.assertNotIn(GAME, GAMES)
        self.assertEqual(preflight(GAME)["entry"], "login")
        self.assertIn("侦探行令", load_guide(GAME).text)
        self.assertEqual(sessions.ALIASES["sp"], GAME)
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sessions, "BASE", root))
        self.enterContext(patch("apps.claude_control.PROJECT", root))
        cli = root / "claude.exe"
        cli.touch()
        sid = str(uuid4())
        atomic(
            root / ".local" / "claude-control.json",
            {
                "scope": "game-control/v1",
                "cli": str(cli),
                "session_id": sid,
                "effort": "medium",
                "games": list(GAMES),
                "replay_games": [GAME],
                "live": True,
                "tool_access": "full",
            },
        )
        with self.assertRaises(BlockingIOError):
            Binding.load(GAME, "replay")
        old = sessions.prepare(sid, GAMES)["sessions"].copy()
        sessions.prepare(sid, (GAME,))
        cfg = Binding.load(GAME, "replay")
        self.assertEqual(cfg.scope_game, GAME)
        self.assertEqual(cfg.tool_access, "restricted")
        self.assertEqual(cfg.transport, "channels")
        self.assertNotIn(cfg.resume, old.values())
        self.assertEqual({g: Binding.load(g, "live").resume for g in GAMES}, old)
        self.assertEqual(sessions.prepare(sid, (GAME,))["sessions"][GAME], cfg.resume)
        with patch.object(sessions, "transcript", return_value=root / "chat.jsonl"):
            flags = sessions.session_flags(cfg)
            self.assertIn("GameAutomation · 白银之城", flags)
            self.assertNotIn("--model", flags)
        with self.assertRaises(ValueError):
            Binding.load(GAME, "live")
        with self.assertRaises(ValueError):
            ClaudeControl(cfg, "live", GAME)
        # A demo-only session must not silently acquire tools. After explicit
        # live enrollment it uses the same policy and session id as the pool.
        import json

        path = root / ".local" / "claude-control.json"
        policy = json.loads(path.read_text(encoding="utf8"))
        policy["games"].append(GAME)
        atomic(path, policy)
        enabled = Binding.load(GAME, "live", practice=True)
        self.assertEqual(enabled.tool_access, "full")
        self.assertEqual(enabled.resume, cfg.resume)
        self.assertTrue(ClaudeControl(enabled, "live", GAME, practice=True).practice)
        policy["tool_access"] = "restricted"
        atomic(path, policy)
        self.assertEqual(Binding.load(GAME, "replay").tool_access, "restricted")
