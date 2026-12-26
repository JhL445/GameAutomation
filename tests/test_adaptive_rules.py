"""Offline regression tests. No client, host or OS input is needed."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apps.adaptive_rules import HEADERS, AdaptiveRuleManager
from apps.growth import atomic, read
from apps.recovery import Supervisor
from apps.terra import allowed_review, fingerprint, validate
from tests.test_observation import sample

NODES = {
    "genshin": "world",
    "nte": "login",
    "starrail": "world",
    "wuthering": "B1.daily",
    "zzz": "daily.WORLD",
}
BOX = (865, 737, 1054, 758)


def frame(n, game="genshin", *, sid="run"):
    return replace(
        sample(n, game=game),
        origin="REPLAY",
        input_ready=False,
        captured_ns=1_000_000_000 + n * 250_000_000,
        session_id=sid,
    )


class RulesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manager = AdaptiveRuleManager("genshin", replay_root=self.root)
        self.caption = "点击空白区域继续"
        self.box = BOX
        self.visible = True

        def overlay(image, game):
            if self.visible:
                return HEADERS[game][0], self.caption, self.box

        for name, callback in (
            ("apps.adaptive_rules.read_overlay", overlay),
            ("apps.agent_recovery.blank_prompt", lambda _: None),
        ):
            p = patch(name, side_effect=callback)
            p.start()
            self.addCleanup(p.stop)

    def open(
        self,
        game="genshin",
        *,
        node=None,
        advisor=True,
        expected="WORLD",
        choice="learn_branch",
        **kw,
    ):
        self.visible = True
        manager = AdaptiveRuleManager(game, replay_root=self.root)
        agent = Mock(mode="replay") if advisor else None
        if agent:
            agent.review.return_value = {
                "choice": choice,
                "scene": "OVERLAY",
                "reason": "test",
                "id": "id",
            }
        owner = Supervisor(game, agent)
        w = owner.window(node or NODES[game])
        w.enable()
        ok = w.ask(
            frame(1, game),
            kw.pop("trigger", "unknown"),
            scene=kw.pop("scene", "UNKNOWN"),
            expected=[expected],
            attempts=kw.pop("attempts", 3),
            replay_rules=manager,
            **kw,
        )
        return ok, w

    def dispatch(self, w):
        game = w.owner.game
        d = w.gate.delegation
        self.assertFalse(w.admit(frame(2, game)))
        self.assertFalse(d.used)
        self.assertFalse(w.admit(frame(3, game)))
        self.assertEqual(d.audit["operation"], "simulated_dismiss")
        self.assertTrue(d.used)
        self.assertIsNone(d.controller)
        self.visible = False

    def confirm(self, w):
        game = w.owner.game
        self.dispatch(w)
        self.assertFalse(w.admit(frame(3, game)))
        self.assertTrue(w.admit(frame(4, game)))
        f = frame(5, game)
        self.assertTrue(w.admit(f))
        self.assertTrue(w.agrees("WORLD"))
        w.owner.confirm(f, "WORLD", w.node)
        w.owner.finish()
        self.assertEqual(w.gate.adaptation.audit["status"], "learned")
        return w.gate.adaptation.pattern.key

    def test_five_local_handoffs_and_fresh_process_equivalent(self):
        self.assertEqual(set(NODES), set(HEADERS))
        keys = set()
        for game in NODES:
            with self.subTest(game=game):
                self.assertFalse(self.open(game, advisor=False)[0])
                ok, w = self.open(game)
                self.assertTrue(ok)
                self.assertEqual(w.gate.adaptation.audit["status"], "temporary")
                self.assertEqual(w.owner.reviews[-1]["choice"], "learn_branch")
                key = self.confirm(w)
                keys.add(key)
                ok, local = self.open(game, advisor=False)
                self.assertTrue(ok)
                self.assertEqual(key, self.confirm(local))
                self.assertFalse(local.owner.reviews)
                self.assertEqual(local.owner.incidents[0]["rule_source"], "local")
                self.assertNotIn("external", local.owner.incidents[0])
                _, hot = self.open(game)
                hot.owner.advisor.review.assert_not_called()
                self.assertEqual(self.confirm(hot), key)
                path = AdaptiveRuleManager(game, replay_root=self.root).path(key)
                self.assertEqual(read(path)["verified_runs"], 1)
        self.assertEqual(len(keys), 5)

    def test_alias_does_not_change_other_phrases_or_nodes(self):
        self.caption = "轻触任意位置继续"
        ok, w = self.open(choice="learn_alias")
        self.assertTrue(ok)
        self.confirm(w)
        for override in ({"node": "daily"}, {"expected": "ENTRY"}, {"game": "starrail"}):
            self.assertFalse(self.open(advisor=False, **override)[0])
        self.assertTrue(self.open(advisor=False)[0])
        self.caption = "点击空白处继续"
        self.assertFalse(self.open(advisor=False)[0])

    def test_unsupported_context_or_malformed_proposal_never_enters_handler(self):
        for kw in (
            {"pending": True},
            {"node": "drops"},
            {"node": "pay"},
            {"attempts": 2},
            {"scene": "NETWORK_ERROR"},
            {"scene": "REVIVE_PROMPT"},
            {"expected": "LOADING"},
            {"trigger": "network"},
            {"detail": {"pending": "commission"}},
            {"choice": "learn_alias"},
        ):
            with self.subTest(kw=kw):
                ok, w = self.open(**kw)
                self.assertFalse(ok)
                self.assertIsNone(w.gate.adaptation)
        self.assertFalse(self.manager.has_rules())

    def test_response_is_bound_and_carries_no_executable_fields(self):
        _, w = self.open()
        ctx = w.owner.advisor.review.call_args.kwargs["control"]
        req = {
            "schema": "terra/v1",
            "kind": "review",
            "game": "genshin",
            "control": ctx,
            "pending": False,
            "id": "a",
        }
        reply = {
            "id": "a",
            "binding": fingerprint(req),
            "choice": "learn_branch",
            "scene": "OVERLAY",
            "reason": "ok",
        }
        validate(req, reply)
        for edit in (
            {"id": "b"},
            {"scene": "WORLD"},
            {"binding": "wrong"},
            {"command": {"op": "escape"}},
        ):
            with self.assertRaises(ValueError):
                validate(req, {**reply, **edit})
        for text in ("确认支付", "使用原粹树脂", "点击领取今日奖励", "购买", "点击空白处继续购买"):
            ctx["adaptive"]["caption"] = text
            for op in ("learn_branch", "learn_alias"):
                ctx["adaptive"]["operation"] = op
                self.assertFalse(allowed_review(req, op, "OVERLAY"))

    def test_disjoint_frame_pairs_cannot_approve(self):
        _, w = self.open()
        self.assertFalse(w.admit(frame(2, sid="wrong")))
        self.assertFalse(w.admit(frame(2)))
        self.assertFalse(w.admit(frame(4)))
        self.assertFalse(w.gate.delegation.used)
        self.box = (950, 737, 1100, 758)
        self.assertTrue(w.admit(frame(5)))
        self.assertEqual(w.gate.delegation.audit["operation"], "prompt_gone")
        w.owner.finish()
        self.assertFalse(self.manager.has_rules())

    def test_only_proven_exit_can_commit(self):
        for case in (
            "unverified",
            "repeated",
            "unrelated",
            "stale",
            "overlay",
            "wrong_scene",
            "wrong_node",
        ):
            _, w = self.open()
            self.dispatch(w)
            self.visible = case == "overlay"
            w.admit(frame(4))
            f = frame(4 if case == "repeated" else 5, sid="other" if case == "unrelated" else "run")
            w.admit(f)
            if case != "unverified":
                w.owner.confirm(
                    frame(6) if case == "stale" else f,
                    "DAILY_DONE" if case == "wrong_scene" else "WORLD",
                    "daily" if case == "wrong_node" else w.node,
                )
            w.owner.finish()
            self.assertFalse(self.manager.has_rules(), case)

    def test_replay_cannot_bind_live_camera_or_controller(self):
        for f, controller in (
            (sample(game="genshin"), None),
            (frame(1), Mock()),
            (replace(frame(1), input_ready=True), None),
        ):
            w = Supervisor("genshin", Mock(mode="replay")).window("world")
            w.enable(controller)
            self.assertFalse(
                w.ask(f, "timeout", scene="UNKNOWN", expected=["WORLD"], replay_rules=self.manager)
            )
            w.owner.advisor.review.assert_not_called()
            if controller:
                controller.perform.assert_not_called()
        self.assertFalse(self.manager.has_rules())

    def test_bad_exit_quarantines_existing_rule(self):
        key = self.confirm(self.open()[1])
        _, w = self.open(advisor=False)
        self.dispatch(w)
        w.unresolved()
        self.assertEqual(read(self.manager.path(key))["status"], "disabled")
        self.assertFalse(self.open(advisor=False)[0])
        self.assertFalse(self.open()[0])

    def test_live_and_replay_stores_are_disjoint(self):
        key = self.confirm(self.open()[1])
        with patch("apps.adaptive_rules.LIVE", self.root / "live"):
            live = AdaptiveRuleManager("genshin")
            self.assertFalse(live.path(key).exists())
            with self.assertRaises(ValueError):
                AdaptiveRuleManager("genshin", replay_root=self.root / "live")
            with self.assertRaises(ValueError):
                self.manager.promote(key, regression="unit")
            with self.assertRaises(ValueError):
                self.manager.rollback("../escaped", "no")
            row = read(self.manager.path(key))
            atomic(live.path(key), row)
            with self.assertRaises(ValueError):
                live.promote(key, regression="unit")
            row.update(mode="live", verified_runs=2)
            atomic(live.path(key), row)
            live.promote(key, regression="unit")
            self.assertEqual(read(live.path(key))["status"], "stable")
            self.assertTrue(live.rollback(key, "test"))
            self.assertEqual(read(live.path(key))["status"], "disabled")
            self.assertEqual(read(self.manager.path(key))["status"], "learned")

    def test_five_synthetic_controllers_use_existing_one_shot_input_path(self):
        # WGC-shaped test doubles only. Never create an input device or a capture.
        with patch("apps.adaptive_rules.LIVE", self.root / "test-only"):
            for game, node in NODES.items():
                for cold in (True, False):
                    self.visible = True
                    controller = Mock()
                    controller.perform.side_effect = lambda f, cmd: SimpleNamespace(
                        completed_ns=f.captured_ns + 1,
                        frame_id=f.frame_id,
                        session_id=f.session_id,
                        state="SENT",
                    )
                    model = Mock(mode="live") if cold else None
                    if model:
                        model.review.return_value = {
                            "id": "id",
                            "choice": "learn_branch",
                            "scene": "OVERLAY",
                            "reason": "ok",
                        }
                    owner = Supervisor(game, model)
                    w = owner.window(node)
                    w.enable(controller)
                    self.assertTrue(
                        w.ask(sample(game=game), "timeout", scene="UNKNOWN", expected=["WORLD"])
                    )
                    self.assertFalse(w.admit(sample(2, game=game, is_foreground=False)))
                    self.assertFalse(w.admit(sample(3, game=game)))
                    controller.perform.assert_not_called()
                    self.assertFalse(w.admit(sample(4, game=game)))
                    self.visible = False
                    self.assertTrue(w.admit(sample(5, game=game)))
                    last = sample(6, game=game)
                    self.assertTrue(w.admit(last))
                    owner.confirm(last, "WORLD", node)
                    owner.finish()
                    controller.perform.assert_called_once()
                    self.assertEqual(
                        controller.perform.call_args.args[1].operation, "click_element"
                    )
                    self.assertEqual(w.gate.adaptation.audit["status"], "learned")
                    self.assertEqual(w.gate.adaptation.hit, not cold)

    def test_existing_safe_caption_keeps_precedence(self):
        with patch("apps.agent_recovery.blank_prompt", return_value=(self.caption, BOX)):
            self.assertFalse(self.open()[0])
            self.assertFalse(self.manager.has_rules())

    def test_rotation_of_rule_while_waiting_does_not_resurrect_it(self):
        key = self.confirm(self.open()[1])
        _, w = self.open(advisor=False)
        self.dispatch(w)
        self.manager.rollback(key, "operator")
        w.admit(frame(4))
        f = frame(5)
        w.admit(f)
        w.owner.confirm(f, "WORLD", w.node)
        self.assertEqual(w.gate.adaptation.audit["status"], "discarded")
        self.assertEqual(read(self.manager.path(key))["status"], "disabled")

    def test_rollback_between_proof_frames_suppresses_operation(self):
        key = self.confirm(self.open()[1])
        _, w = self.open(advisor=False)
        w.admit(frame(2))
        self.manager.rollback(key, "operator")
        w.admit(frame(3))
        self.assertFalse(w.gate.delegation.completed)
        self.assertEqual(w.gate.adaptation.audit["status"], "discarded")
        self.assertEqual(read(self.manager.path(key))["reason"], "operator")

    def test_corrupt_or_changed_definition_does_not_execute(self):
        key = self.confirm(self.open()[1])
        path = self.manager.path(key)
        row = read(path)
        row["rule"]["handler"] = "arbitrary"
        atomic(path, row)
        self.assertFalse(self.open(advisor=False)[0])
        path.write_text("not JSON", encoding="utf8")
        self.assertFalse(self.open(advisor=False)[0])
