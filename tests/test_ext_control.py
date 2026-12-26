"""End-to-end command validation against an in-memory game and Claude reply."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import numpy as np

from apps.agent_recovery import GAMES
from apps.claude_channel import validate_answer
from apps.claude_cli import decode
from apps.claude_control import Binding, ClaudeControl
from apps.claude_transport import make_event
from apps.ext_control import operations, valid_command
from apps.recovery import Supervisor
from apps.terra import submit
from scripts.claude_channel_host import configuration
from tests.test_observation import sample


class TestControl(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = Binding("claude", str(uuid4()), "medium", False, "auto", "full")
        self.pixels = np.zeros((1080, 1920, 4), np.uint8)

    def test_terminal_and_cli_tool_results(self):
        cmd = configuration(self.cfg, self.root)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "bypassPermissions")
        self.assertFalse(set(cmd) & {"--restricted", "--tools", "--model"})
        data = {"ref": "ref", "scene": None, "choice": "adopt", "reason": "养成"}
        lines = [
            dict(type="assistant", message={"content": [dict(type="tool_use", name="WebSearch")]}),
            dict(
                type="result",
                session_id=self.cfg.resume,
                subtype="success",
                result=json.dumps(data),
            ),
        ]
        raw = "\n".join(map(json.dumps, lines))
        with self.assertRaises(ValueError):
            decode(raw, self.cfg.resume, "ref")
        self.assertEqual(
            decode(raw, self.cfg.resume, "ref", allow_tools=True)[1]["tool_names"], ["WebSearch"]
        )

    def window(self, game, *, owned=True, pending=False, mode="live", abort=False):
        self.ctrl = Mock()
        self.ctrl.perform.side_effect = lambda f, c: SimpleNamespace(
            state="SENT",
            session_id=f.session_id,
            frame_id=f.frame_id,
            completed_ns=f.captured_ns + 1,
        )
        advisor = ClaudeControl(self.cfg, mode, game, root=self.root / "mail")

        def dispatch(req, image, record, **kwargs):
            self.event = make_event(req, image, allow_tools=True)
            opts = self.event["options"]
            if abort and "abort" in opts:
                choice = "abort"
            else:
                choice = "control" if "control" in opts else "hold"
            response = dict(choice=choice, scene="DIALOG", reason="测试")
            if choice == "control":
                response.update(command={"op": "click_element", "x": 500, "y": 500})
            validate_answer(self.event, dict(ref=self.event["ref"], **response))
            submit(req["id"], root=advisor.root, **response)

        advisor._dispatch = dispatch
        owner = Supervisor(game, advisor, owned=owned)
        w = owner.window(
            {
                "starrail": "entry",
                "zzz": "daily.ENTRY",
                "nte": "login",
                "wuthering": "C4.fight",
                "genshin": "world",
            }[game]
        )
        w.enable(self.ctrl)
        with patch("apps.agent_recovery.blank_prompt", return_value=None):
            ok = w.ask(
                sample(game=game, pixels=self.pixels),
                "timeout",
                scene="UNKNOWN",
                expected=("WORLD",),
                pending=pending,
            )
        return w, ok

    def test_five_games_controller_handback(self):
        for game in GAMES:
            with self.subTest(game=game):
                w, ok = self.window(game)
                self.assertTrue(ok)
                self.assertIn("abort", self.event["options"])
                self.assertIn("control", self.event["options"])
                self.assertFalse(w.admit(sample(2, self.pixels, game=game)))
                self.ctrl.perform.assert_not_called()
                self.assertFalse(w.admit(sample(3, self.pixels, game=game)))
                self.ctrl.perform.assert_called_once()
                self.assertEqual(w.gate.delegation.audit["delivery"], "sent_unverified")
                f, cmd = self.ctrl.perform.call_args.args
                self.assertEqual(cmd.point(f), (960, 519))
                self.assertTrue(w.admit(sample(4, self.pixels, game=game)))
                self.assertTrue(w.agrees("WORLD"))
                self.assertFalse(w.agrees("DIALOG"))

    def test_changed_scene_consumes_the_proposal_without_input(self):
        w, ok = self.window("wuthering")
        self.assertTrue(ok)
        for n in (2, 3, 4):
            w.admit(sample(n, self.pixels + 255, game="wuthering"))
        self.ctrl.perform.assert_not_called()
        self.assertEqual(w.gate.delegation.audit["operation"], "scene_changed")
        self.assertEqual(w.gate.delegation.audit["delivery"], "not_sent")

    def test_zzz_pulsing_signin_needs_same_glyphs_on_both_new_frames(self):
        from apps.ext_control import unchanged

        self.pixels[497:541, 840:1080, :3] = (0, 193, 150)
        for x in range(936, 984, 10):
            self.pixels[509:530, x : x + 5, :3] = 0
        bright = self.pixels.copy()
        bright[bright[:, :, 1] == 193, :3] = (0, 220, 254)
        changed = bright.copy()
        changed[509:530, 936:984, :3] = (0, 220, 254)
        for final, sent in ((bright, 1), (changed, 0)):
            w, ok = self.window("zzz")
            self.assertTrue(ok)
            d = w.gate.delegation
            d.audit["decision"]["scene"] = "SIGN_IN"
            self.assertFalse(unchanged(self.pixels, bright, d.command))
            for n, image in enumerate((bright, final), 2):
                self.assertFalse(w.admit(sample(n, image, game="zzz")))
            self.assertEqual(self.ctrl.perform.call_count, sent)

    def test_close_scope_and_unsettled_debit(self):
        for game in GAMES:
            for pending in (True, False):
                w, ok = self.window(game, pending=pending, abort=True)
                self.assertFalse(ok)
                self.assertEqual(w.owner.disposition, "abort")
                self.assertFalse(w.owner.preserve)
                if pending:
                    self.assertNotIn("control", self.event["options"])
                self.ctrl.perform.assert_not_called()
            w, ok = self.window(game, owned=False, pending=True, abort=True)
            self.assertNotIn("abort", self.event["options"])
            self.assertNotIn("control", self.event["options"])

    def test_replay_control_is_proposal_only_and_needs_an_archived_frame(self):
        from apps.agent_recovery import SCOPE
        from apps.terra import allowed_review

        cfg = replace(self.cfg, transport="channels")
        agent = ClaudeControl(cfg, "replay", "wuthering", root=self.root / "mail")
        ctx = dict(
            scope=SCOPE,
            expected=["FIGHT"],
            allowed=["control"],
            simulation_only=True,
            control_intf=operations("wuthering"),
        )
        live = sample(game="wuthering", pixels=self.pixels)
        replay = replace(live, origin="REPLAY", input_ready=False)
        reply = dict(
            scene="REVIVE_PROMPT", choice="control", reason="复苏", command={"op": "escape"}
        )

        def dispatch(req, image, record, **kwargs):
            event = make_event(req, image, allow_tools=True)
            answer = dict(ref=event["ref"], **reply)
            validate_answer(event, answer)
            self.assertTrue(allowed_review(req, "control", reply["scene"]))
            self.assertFalse(allowed_review(dict(req, mode="live"), "control", reply["scene"]))
            event["data"]["control"].pop("simulation_only")
            with self.assertRaises(ValueError):
                validate_answer(event, answer)
            submit(req["id"], root=agent.root, **reply)

        agent._dispatch = dispatch

        def review(frame):
            return agent.review("wuthering", "C4.fight", "timeout", 0, 3, frame, control=ctx)

        for bad in (live, self.pixels, replace(replay, input_ready=True)):
            self.assertTrue(review(bad)["unavailable"])
        self.assertEqual(agent.records, [])
        self.assertEqual(review(replay)["command"], {"op": "escape"})
        self.assertEqual(len(agent.records), 1)

    def test_unsupported_inputs(self):
        for command in (
            {"op": "shell"},
            {"op": "f1"},
            {"op": "escape", "x": 42},
            {"op": "click_element", "x": 1000, "y": 0},
            {"op": "click_element", "x": True, "y": 500},
        ):
            self.assertFalse(valid_command("wuthering", command, operations("wuthering")))
        self.assertFalse(valid_command("wuthering", {"op": "escape"}, []))
