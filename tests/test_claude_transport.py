"""No UI, subprocesses, model calls, real profiles or game input in this suite."""

import base64
import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import time
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from apps.claude_channel import (
    PROTOCOL,
    current_frame,
    event_hash,
    hook,
    serve,
    validate_event,
)
from apps.claude_control import Binding, ClaudeControl
from apps.claude_transport import exchange, make_event, resident
from apps.growth import atomic, read
from apps.terra import SCHEMA, planning_preview
from apps.terra_context import GAMES, context
from tests import channel_cases as cases


class ControlledPeer:
    """Exercise the real MCP stream with a deterministic consumer in place of Claude."""

    def __init__(self, root, sid):
        self.root, self.sid = root, sid
        self.messages = Queue()
        self.frames = []
        self.events = []
        self.current = None
        self.want_optional = False
        self.frame_views = []
        self.plan_choice = None
        self.choices = []
        self.skip_reads = set()
        self.worker = Thread(
            target=serve,
            args=(root, sid, iter(self.messages.get, None), self),
            daemon=True,
        )

    def call(self, method, params, token):
        self.messages.put(
            json.dumps({"jsonrpc": "2.0", "id": token, "method": method, "params": params})
        )

    def start(self):
        self.worker.start()
        self.call("initialize", {"protocolVersion": "2025-11-25"}, 1)
        self.messages.put(json.dumps({"method": "notifications/initialized"}))

    def close(self):
        self.messages.put(None)
        self.worker.join(timeout=3)

    def flush(self):
        pass

    def request_picture(self):
        args = {"ref": self.current["ref"]}
        if src := self.current["data"].get("frame_source"):
            default = "latest" if src.get("latest_id") == src["frame_id"] else "pair"
            view = self.frame_views.pop(0) if self.frame_views else default
            args.update(view=view)
            if view != "latest":
                args["frame_id"] = src["frame_id"]
        self.call("tools/call", {"name": "current_frame", "arguments": args}, 2)

    def write(self, line):
        msg = json.loads(line)
        if msg.get("id") == 1:
            return
        if msg.get("method") == "notifications/claude/channel":
            self.current = json.loads(msg["params"]["content"])
            self.events.append(self.current)
            if self.current["kind"] == "review" or (
                self.want_optional
                and self.current["data"].get("evidence") == "optional"
                and len(self.events) not in self.skip_reads
            ):
                self.request_picture()
                return
        elif msg.get("id") == 2:
            self.frames.extend(
                base64.b64decode(x["data"])
                for x in msg["result"]["content"]
                if x["type"] == "image"
            )
            if self.frame_views:
                self.request_picture()
                return
        else:
            raise ValueError("Unexpected MCP method")
        e = self.current
        if e["kind"] == "review":
            scene, choice = cases.CASES[e["game"]][1], "observe"
            if e["data"].get("phase") == "B1.honor":
                scene = "NAMELESS_HONOR"
        elif e["kind"] == "training":
            scene, choice = "TRAINING_PLAN", e["options"][0]
        else:
            scene = None
            choice = self.choices.pop(0) if self.choices else self.plan_choice or e["options"][0]
        answer = {
            "ref": e["ref"],
            "scene": scene,
            "choice": choice,
            "reason": "模拟传输回执",
        }
        hook(
            self.root,
            self.sid,
            {
                "session_id": self.sid,
                "hook_event_name": "Stop",
                "last_assistant_message": json.dumps(answer),
            },
        )


class TransportTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = Binding("offline", str(uuid4()), "medium", False, "auto")
        atomic(
            self.root / "host.json",
            {
                "session": self.cfg.resume,
                "model": "test",
                "effort": "medium",
                "protocol": PROTOCOL,
                "pid": os.getpid(),
            },
        )
        hook(
            self.root,
            self.cfg.resume,
            {"session_id": self.cfg.resume, "hook_event_name": "SessionStart"},
        )
        self.enterContext(patch("scripts.claude_channel_host.active_root", return_value=self.root))
        self.owner = self.enterContext(
            patch("scripts.claude_channel_host.cli_owner", return_value=None)
        )
        self.no_process = self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("No processes"))
        )
        self.enterContext(
            patch("apps.claude_cli.invoke", side_effect=AssertionError("Unexpected CLI"))
        )
        self.enterContext(
            patch(
                "apps.claude_control.invoke",
                side_effect=AssertionError("Unexpected CLI"),
            )
        )

    def start(self):
        self.peer = ControlledPeer(self.root, self.cfg.resume)
        self.addCleanup(self.peer.close)
        self.peer.start()
        until = time() + 2
        while time() < until and not read(self.root / "mcp.json"):
            Event().wait(0.01)
        self.assertEqual(resident(self.cfg), self.root)

    def agent(self, game):
        return ClaudeControl(self.cfg, "live", game, root=self.root / "mail", timeout=3)

    def test_auto_cold_start_uses_cli_once_without_terminal(self):
        atomic(self.root / "ended.json", {"code": 0})
        cli = Mock(return_value=({"choice": "adopt"}, {}))
        _, stats = exchange(self.cfg, {}, b"sample", cli)
        self.assertEqual(stats["transport"], "cli")
        cli.assert_called_once()
        self.no_process.assert_not_called()
        self.owner.return_value = 10001
        with self.assertRaises(BlockingIOError):
            exchange(self.cfg, {}, b"sample", cli)
        cli.assert_called_once()

    def test_mobile_mode_waits_before_request_and_never_silently_uses_cli(self):
        cfg = replace(self.cfg, transport="mobile")
        with patch(
            "scripts.claude_channel_host.open_or_reuse", return_value="waiting_session"
        ) as prepare:
            with self.assertRaises(TimeoutError):
                ClaudeControl(cfg, "live", "starrail", root=self.root / "mail")
            prepare.assert_called_once()
        self.start()
        agent = ClaudeControl(cfg, "replay", "starrail", root=self.root / "mail")
        self.assertEqual(resident(agent.cfg), self.root)
        self.assertEqual(self.peer.events, [])
        atomic(self.root / "ended.json", {"code": 0})
        with self.assertRaises(ConnectionError):
            resident(agent.cfg)
        self.no_process.assert_not_called()

    def test_no_fallback_on_busy_cancel_or_expiry(self):
        with self.assertRaises(BlockingIOError):
            resident(self.cfg)
        self.start()
        with patch("apps.claude_transport.send_event", side_effect=TimeoutError("late")) as submit:
            self.assertIsNone(self.agent("starrail")._ask("starrail", "plan", {"candidate": {}}))
            submit.assert_called_once()
        cancel = Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            exchange(self.cfg, {}, b"", Mock(), cancel=cancel)
        self.assertFalse(self.peer.events)

    def test_scoped_frame_only(self):
        self.start()
        with patch("apps.terra.preview", return_value=b"verified"):
            for game in GAMES:
                result = self.agent(game).review(
                    game,
                    "world",
                    "unknown",
                    3,
                    3,
                    None,
                    control={
                        "allowed": ["observe", "hold"],
                        "uid": "private",
                        "account": "private",
                    },
                )
                self.assertEqual(result["choice"], "observe")
        self.assertEqual(self.peer.frames, [b"verified"] * 5)
        self.assertNotIn("private", str(self.peer.events))
        self.assertFalse(list(self.root.glob("*.png")))
        self.assertFalse((self.root / "pending.json").exists())
        for args in ({"ref": self.peer.events[0]["ref"]}, {"path": "other.png"}):
            with self.assertRaises(ValueError):
                current_frame(
                    self.root,
                    self.cfg.resume,
                    {"name": "current_frame", "arguments": args},
                )

    def test_optional_plan_image_available_but_never_required(self):
        self.start()
        agent = self.agent("zzz")
        payload = {"candidate": {"disc": {"cost": 60}}, "budget": 120}
        for want in (False, True):
            self.peer.want_optional = want
            self.assertEqual(agent._ask("zzz", "plan", payload, b"image")["choice"], "disc")
            self.assertEqual(self.peer.events[-1]["data"]["evidence"], "optional")
            self.assertEqual(agent.records[-1]["frame_read"], want)
        # A resident old server needs no restart and can still take the plan once.
        host = read(self.root / "mcp.json")
        host.pop("plan_preview")
        atomic(self.root / "mcp.json", host)
        self.assertEqual(agent._ask("zzz", "plan", payload, b"image")["choice"], "disc")
        self.assertNotIn("evidence", self.peer.events[-1]["data"])
        self.assertFalse(agent.records[-1]["frame_read"])
        self.assertEqual(self.peer.frames, [b"image"])
        self.assertEqual(len(self.peer.events), 3)
        self.assertFalse(list(self.root.rglob("*.png")))

    def test_preview_single_use_and_exact_binding(self):
        req = {
            "schema": SCHEMA,
            "id": uuid4().hex,
            "game": "zzz",
            "kind": "plan",
            "context": context("zzz", "plan", {}),
            "candidate": {"disc": {}},
            "mode": "replay",
            "expires": time() + 30,
            "preview_sha256": sha256(b"exact").hexdigest(),
        }
        with self.assertRaises(ValueError):
            make_event(req, b"other")
        event = make_event(req, b"exact")
        with self.assertRaises(ValueError):
            validate_event({**event, "preview": None})
        atomic(self.root / "pending.json", event)
        atomic(self.root / "sent.json", {"binding": event_hash(event)})
        frame = self.root / (event["ref"] + ".png")
        params = {"name": "current_frame", "arguments": {"ref": event["ref"]}}
        frame.write_bytes(b"other")
        with self.assertRaises(ValueError):
            current_frame(self.root, self.cfg.resume, params)
        frame.write_bytes(b"exact")
        with self.assertRaises(ValueError):
            current_frame(self.root, str(uuid4()), params)
        current_frame(self.root, self.cfg.resume, params)
        with self.assertRaises(ValueError):
            current_frame(self.root, self.cfg.resume, params)

    def test_only_coarse_read_only_checks_resize(self):
        controller = self.agent("zzz")
        read_only = {"allowed": ["observe", "wait", "hold"]}
        width = controller._review_width
        self.assertEqual(width("login", False, (), read_only), 960)
        self.assertEqual(width("login", True, (), read_only), 1600)
        self.assertEqual(width("login", False, (), {"allowed": ["retry"]}), 1600)
        self.assertEqual(width("disc.reward", False, (), read_only), 1600)

    def test_f2_correct_guess_does_not_count_as_a_read(self):
        request, frame, truth = cases.disc_case()
        self.start()
        self.peer.plan_choice = "disc"
        for want in (False, True):
            self.peer.want_optional = want
            agent = ClaudeControl(self.cfg, "replay", "zzz", root=self.root / "mail", timeout=5)
            result = cases.replay(request, frame, truth, agent)
            self.assertTrue(result["stage_match"])
            self.assertEqual(result["frame_read"], want)
            self.assertEqual(result["ok"], want)
            brief = self.peer.events[-1]["data"]
            self.assertEqual(brief["evidence"], "optional")
            self.assertIsNone(brief["snapshot"]["stage"])
            self.assertIsNone(brief["snapshot"]["training"])
            self.assertNotIn("attributes", brief["snapshot"])
            self.assertEqual(brief["kind"], "plan")
        self.assertEqual(len(self.peer.frames), 1)
        self.assertFalse(list(self.root.rglob("*.png")))

    def test_vi_read_latest_then_history_and_decline_images(self):
        from importlib.util import find_spec

        from ext_intf import FrameBuffer
        from tests.test_frame_buffer import sample

        if not find_spec("cv2"):
            self.skipTest("Requires capture packages")
        self.start()
        self.peer.plan_choice = "disc"
        agent = ClaudeControl(self.cfg, "replay", "zzz", root=self.root / "mail", timeout=5)
        buf = FrameBuffer("zzz", origin="REPLAY")
        self.addCleanup(buf.close)
        first = sample(1)
        for f in (first, sample(2), sample(3)):
            buf.publish(f)
        payload = {"candidate": {"disc": {"cost": 60}}, "budget": 120}
        for want in (False, True):
            self.peer.want_optional = want
            self.peer.frame_views = ["latest", "history"] if want else []
            answer = agent._ask(
                "zzz",
                "plan",
                payload,
                planning_preview("zzz", "replay", first),
                recapture=(first, buf.reader),
            )
            self.assertEqual(answer["choice"], "disc")
            rows = agent.records[-1]["frame_reads"]
            self.assertEqual([r["frame_id"] for r in rows], [3, 1] if want else [])
            self.assertEqual([r["batch"] for r in rows], [1, 2] if want else [])
        self.assertEqual(len(self.peer.events), 2)
        self.assertEqual(len(self.peer.frames), 2)
        self.assertFalse(list(self.root.glob("*.images.json")))

    def test_vi_pair_and_older_channels_host(self):
        req, first, truth = cases.disc_case()
        self.start()
        self.peer.want_optional = True
        self.peer.plan_choice = "disc"
        agent = ClaudeControl(self.cfg, "replay", "zzz", root=self.root / "mail", timeout=8)
        result = cases.stream_replay(req, first, truth, agent)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["frame_transport"], "native")
        self.assertEqual(len(self.peer.events), 1)
        reads = result["frame_reads"]
        self.assertEqual([r["view"] for r in reads], ["history", "latest"])
        self.assertEqual([r["batch"] for r in reads], [1, 1])
        self.assertEqual(
            [sha256(p).hexdigest() for p in self.peer.frames],
            [r["sha256"] for r in reads],
        )
        self.assertNotEqual(self.peer.frames[0], self.peer.frames[1])
        self.assertFalse(list(self.root.glob("*.query.json")))
        self.assertFalse(list(self.root.glob("*.images.json")))
        host = read(self.root / "mcp.json")
        host.pop("frame_buffer")
        atomic(self.root / "mcp.json", host)
        self.peer.choices = ["recapture", "disc"]
        result = cases.stream_replay(req, first, truth, agent)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["frame_transport"], "legacy")
        self.assertEqual(len(self.peer.events), 3)
        self.assertEqual(len(self.peer.frames), 4)
        self.assertFalse(list(self.root.glob("*.png")))

    def test_recapture_on_demand_only_and_bounded(self):
        req, first, truth = cases.disc_case()
        self.start()
        agent = ClaudeControl(self.cfg, "replay", "zzz", root=self.root / "mail", timeout=6)
        self.peer.want_optional = True
        self.peer.choices = ["disc", "recapture", "disc"]
        source = cases.NextFrame()
        guess = cases.replay(req, first, truth, agent, source)
        self.assertFalse(guess["ok"])
        self.assertEqual(source.calls, 0)
        result = cases.replay(req, first, truth, agent, source)
        self.assertTrue(result["ok"])
        self.assertEqual(source.calls, 1)
        old, new = self.peer.events[-2:]
        self.assertEqual(new["data"]["follow_up_of"], old["ref"])
        self.assertNotEqual(new["ref"], old["ref"])
        self.assertNotEqual(self.peer.frames[-2], self.peer.frames[-1])
        self.assertIn("recapture", old["options"])
        self.assertNotIn("recapture", new["options"])
        self.assertEqual(new["data"]["snapshot"], old["data"]["snapshot"])
        self.assertFalse(list(self.root.rglob("*.png")))
        self.assertEqual(len(agent.records), 2)

    def test_recapture_needs_two_reads_and_cannot_chain(self):
        req, first, truth = cases.disc_case()
        self.start()
        self.peer.want_optional = True
        for skip, choices in (
            (1, ["recapture"]),
            (2, ["recapture", "disc"]),
            (0, ["recapture", "recapture"]),
        ):
            with self.subTest(skip=skip):
                self.peer.skip_reads = {len(self.peer.events) + skip}
                self.peer.choices = choices.copy()
                agent = ClaudeControl(self.cfg, "replay", "zzz", root=self.root / "mail", timeout=5)
                reader = cases.NextFrame()
                result = cases.replay(req, first, truth, agent, reader)
                self.assertFalse(result["ok"])
                self.assertEqual(reader.calls, int(skip != 1))
                self.assertFalse(list(self.root.rglob("*.png")))
                self.assertFalse(list(self.root.rglob("answer.json")))

    def test_vi_five_routes_use_one_native_tool_protocol(self):

        from ext_intf import FrameBuffer
        from tests.test_frame_buffer import sample
        from tests.test_genshin_training import sample as training, weapon
        from apps.genshin.growth import candidates
        from scripts.probe_genshin_training import handoff

        self.start()
        self.peer.want_optional = True
        for game in GAMES:
            with self.subTest(game=game):
                agent = ClaudeControl(self.cfg, "replay", game, root=self.root / "mail", timeout=5)
                buf = FrameBuffer(game, origin="REPLAY")
                self.addCleanup(buf.close)
                for i in (1, 2):
                    f = sample(i)
                    buf.publish(replace(f, window=replace(f.window, game=game)))
                first, latest = buf.reader.get_frame(1), buf.reader.get_frame(2)
                if game == "genshin":
                    # A later screen cannot become evidence for this training decision.
                    f = sample(3)
                    buf.publish(replace(f, window=replace(f.window, game=game)))
                    facts = dict(training(), weapon=weapon())
                    folder = self.root / game
                    folder.mkdir()
                    handoff(
                        self.cfg,
                        folder,
                        facts,
                        candidates(facts),
                        mode="replay",
                        frame=latest,
                        frames=buf.reader,
                    )
                    record = read(folder / "preference.json")
                else:
                    key = {"zzz": "disc", "nte": "coin"}.get(game, "adopt")
                    result = agent._ask(
                        game,
                        "plan",
                        {"candidate": {key: {}}, "budget": 40},
                        planning_preview(game, "replay", first),
                        recapture=(first, buf.reader),
                    )
                    self.assertEqual(result["choice"], key)
                    record = agent.records[-1]
                self.assertEqual(record["frame_transport"], "native")
                self.assertEqual([v["frame_id"] for v in record["frame_reads"]], [1, 2])
                self.assertIn("frame_source", self.peer.events[-1]["data"])
                phase, expected, _ = cases.CASES[game]
                reply = agent.review(game, phase, "unknown", 3, 3, latest, frames=buf.reader)
                self.assertEqual(reply["scene"], expected)
                self.assertTrue(agent.records[-1]["frame_read"])
                self.assertEqual(agent.records[-1]["frame_transport"], "native")
                self.assertEqual([e["game"] for e in self.peer.events[-2:]], [game, game])
        self.assertEqual(len(self.peer.events), 10)
        for pattern in ("*.png", "*.query.json", "*.images.json", "pending.json"):
            self.assertFalse(list(self.root.rglob(pattern)))

    def test_vi_review_requires_the_trigger(self):
        from ext_intf import FrameBuffer
        from tests.test_frame_buffer import sample

        self.start()
        agent = ClaudeControl(self.cfg, "replay", "zzz", root=self.root / "mail", timeout=4)
        buf = FrameBuffer("zzz", origin="REPLAY")
        buf.publish(sample(1))
        f = buf.share(sample(2))
        self.peer.frame_views = ["history"]
        result = agent.review("zzz", "daily.COFFEE_REWARD", "unknown", 3, 3, f)
        self.assertTrue(result.get("unavailable"))
        self.assertEqual(len(self.peer.frames), 1)
        self.assertFalse(list(self.root.rglob("answer.json")))

    def test_preview_rejects_cross_game_and_wrong_origin(self):
        from tests.test_frame_buffer import sample

        f = sample(1)
        self.assertTrue(planning_preview("zzz", "replay", f).startswith(b"\x89PNG"))
        for game, mode in (("zzz", "live"), ("starrail", "replay")):
            with self.assertRaises(ValueError):
                planning_preview(game, mode, f)
        self.start()
        with patch.object(Binding, "load", return_value=self.cfg) as load:
            cfg = cases.replay_binding(channels_only=True)
            self.assertEqual(load.call_count, len(GAMES))
        self.assertEqual(cfg.transport, "channels")

    def test_channels_only_replay_stops_on_missing_host_or_conflicting_bindings(self):
        atomic(self.root / "ended.json", {"code": 0})
        with (
            patch.object(Binding, "load", return_value=self.cfg),
            self.assertRaises(ConnectionError),
        ):
            cases.replay_binding(channels_only=True)
        with (
            patch.object(Binding, "load", return_value=replace(self.cfg, transport="cli")),
            self.assertRaises(ValueError),
        ):
            cases.replay_binding(channels_only=True)
        with (
            patch.object(
                Binding,
                "load",
                side_effect=lambda game, mode: replace(self.cfg, resume=game),
            ),
            self.assertRaises(ValueError),
        ):
            cases.replay_binding(channels_only=True)
        self.no_process.assert_not_called()

    def test_parked_after_registration_fails_before_delivery_and_is_logged(self):
        import numpy as np

        self.start()
        agent = self.agent("nte")
        with patch("scripts.claude_channel_host.status", return_value="parked"):
            image = np.zeros((40, 64, 3), dtype=np.uint8)
            response = agent.review("nte", "login", "timeout", 0, 3, image)
            self.assertTrue(response["unavailable"])
        self.assertEqual(agent.records[-1]["status"], "unavailable")
        self.assertEqual(agent.records[-1]["channel_state"], "parked")
        self.assertFalse(self.peer.events)
        self.assertFalse((self.root / "pending.json").exists())
