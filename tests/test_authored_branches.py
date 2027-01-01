"""Safety, provenance, true LA handoff and automatic compaction accounting."""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from apps.adaptive_rules import AdaptiveRuleManager
from apps.authored_branches import Branch, parse
from apps.claude_authoring import attest, make_request
from apps.claude_channel import event_hash, validate_event
from apps.claude_context import compact_stats, narrow, update
from apps.recovery import Supervisor


def answer():
    return {
        "choice": "propose_patch",
        "scene": "WORLD",
        "reason": "规则|2|30,40,100,120,75|200,300,400,500,80",
    }


def frame(n, session="train", seed=1):
    w = SimpleNamespace(
        game="nte", pid=1, hwnd=2, process_started=3, client_rect=(0, 0, 300, 180), display_key=1
    )
    return SimpleNamespace(
        origin="REPLAY",
        input_ready=False,
        window=w,
        frame_id=n,
        session_id=session,
        captured_ns=n * 300_000_000,
        pixels=np.random.default_rng(seed).integers(0, 255, (180, 300, 4), dtype=np.uint8),
    )


class BranchTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manager = AdaptiveRuleManager("nte", replay_root=self.root)
        self.trigger = frame(1)
        self.scope = {"node": "test", "intent": "leave", "pages": ["WORLD"]}
        e, _, digest = make_request("nte", "test", "leave", ["WORLD"], self.trigger)
        validate_event(e)
        self.record = {
            "event": e,
            "binding": event_hash(e),
            "frame_id": 1,
            "answer": answer(),
            "source_sha256": digest,
            "transport": {
                "channel_ref": e["ref"],
                "transport": "channels",
                "session_verified": True,
                "frame_read": True,
            },
            "audit": {"source_read": True},
        }
        self.owner = Supervisor("nte", context={"intent": "leave"})

    def trial(self):
        return self.manager.authored(self.record, self.trigger, **self.scope, pending=False)

    def apply(self, trial, frames, *, accept=True, train=True, pending=False):
        def continuation(scene, pair):
            self.assertEqual(scene, "WORLD")
            return (scene if accept else None), {"next": "field"}

        return self.owner.resume_branch(
            trial,
            frames,
            continuation,
            node="test",
            expected=["WORLD"],
            pending=pending,
            training=train,
        )

    def test_no_candidate_or_output_via_channel(self):
        e = self.record["event"]
        self.assertEqual(e["options"], ["propose_patch", "hold"])
        self.assertEqual(
            set(e["data"]),
            {
                "game_id",
                "kind",
                "mode",
                "allowed",
                "phase",
                "last_intent",
                "pending",
                "pages",
                "source",
                "rules",
            },
        )
        self.assertNotIn("adaptive", e["data"])
        with patch("apps.claude_authoring.request", return_value=self.record) as request:
            w = self.owner.window("test")
            for pending in (True, None):
                with self.assertRaises(ValueError):
                    w.propose_branch(
                        self.trigger, None, expected=["WORLD"], pending=pending, folder=self.root
                    )
            request.assert_not_called()
            self.assertEqual(
                w.propose_branch(
                    self.trigger, None, expected=["WORLD"], pending=False, folder=self.root
                ),
                self.record,
            )
            with self.assertRaises(ValueError):
                w.propose_branch(
                    self.trigger, None, expected=["WORLD"], pending=False, folder=self.root
                )
            request.assert_called_once()

    def test_reject_malformed_overlapping_or_out_of_scope(self):
        for value in (
            "import os",
            "规则|1|1,1,99,99,80",
            "规则|2|0,0,100,100,80|50,50,200,200,60",
            "规则|3|1,2,33,44,80|100,100,200,200,74",
            "规则|2|1,2,33,44,80|100,100,200,200,10",
        ):
            with self.assertRaises(ValueError):
                parse(dict(answer(), reason=value), ["WORLD"])
        with self.assertRaises(ValueError):
            parse(answer(), ["DOOR"])
        with self.assertRaises(ValueError):
            parse(dict(answer(), command="escape"), ["WORLD"])
        self.trigger.pixels[:] = 0
        with self.assertRaises(ValueError):
            Branch.compile("nte", "test", "leave", ["WORLD"], answer(), self.trigger)

    def test_reject_missing_proof_changed_frame_or_live(self):
        for field in ("session_verified", "frame_read"):
            self.record["transport"][field] = False
            with self.assertRaises(ValueError):
                self.trial()
            self.record["transport"][field] = True
        self.record["audit"]["source_read"] = False
        with self.assertRaises(ValueError):
            self.trial()
        self.record["audit"]["source_read"] = True
        with self.assertRaises(ValueError):
            AdaptiveRuleManager("nte").authored(
                self.record, self.trigger, **self.scope, pending=False
            )
        self.trigger = frame(1, seed=8)
        with self.assertRaises(ValueError):
            self.trial()

    def test_frame_and_provenance_guards(self):
        t = self.trial()
        for pair in ([frame(1), frame(2)], [frame(2), frame(4)], [frame(2), frame(3, "other")]):
            with self.assertRaises(ValueError):
                self.apply(t, pair)
        with self.assertRaises(ValueError):
            self.apply(t, [frame(2), frame(3)], pending=True)
        self.assertFalse(t.path.exists())
        pair = [frame(2), frame(3)]
        pair[-1].input_ready = True
        with self.assertRaises(ValueError):
            self.apply(t, pair)
        self.assertFalse(self.apply(t, [frame(2), frame(3, seed=32)])["resumed"])
        self.assertFalse(self.owner.recent)

    def test_local_veto_is_final(self):
        t = self.trial()
        self.assertFalse(self.apply(t, [frame(2), frame(3)], accept=False)["resumed"])
        with self.assertRaises(ValueError):
            self.apply(t, [frame(2, "new"), frame(3, "new")], train=False)
        self.assertFalse(self.owner.recent)

    def test_frozen_branch_only_reloads_crops(self):
        t = self.trial()
        self.assertTrue(self.apply(t, [frame(2), frame(3)])["resumed"])
        digest = sha256(t.path.read_bytes()).hexdigest()
        with patch("apps.claude_authoring.request", side_effect=AssertionError):
            frozen = self.manager.frozen_branch(self.record["binding"], **self.scope, digest=digest)
            self.assertIsNone(frozen.trigger)
            self.assertTrue(
                self.apply(frozen, [frame(8, "new"), frame(9, "new")], train=False)["resumed"]
            )
            self.assertFalse(
                self.apply(frozen, [frame(8, "new", 2), frame(9, "new", 2)], train=False)["resumed"]
            )
            with self.assertRaises(ValueError):
                self.apply(frozen, [frame(8), frame(9)], train=False)
            t.path.write_bytes(t.path.read_bytes() + b" ")
            with self.assertRaises(ValueError):
                self.manager.frozen_branch(self.record["binding"], **self.scope, digest=digest)

    def test_audit_needs_a_correlated_read_tool(self):
        with (
            patch(
                "scripts.claude_channel_usage.measure",
                return_value={
                    self.record["event"]["ref"]: {
                        "reads": 1,
                        "research_tools": {"Read": 1},
                        "errors": 0,
                        "game": "nte",
                    }
                },
            ),
            self.assertRaises(ValueError),
        ):
            attest([], "session", {}, self.record["event"])


class ContextTest(TestCase):
    def test_switch_preserves_transactions(self):
        event = {
            "kind": "review",
            "game": "nte",
            "ref": "A",
            "mode": "replay",
            "options": ["observe", "hold"],
            "data": {"rules": "current", "pending": False, "control": {"recent": [1, 2, 3, 4]}},
        }
        state = {}
        for i in range(5):
            state = update(state, event, {"auto_compacts": i % 2})
        self.assertTrue(state["pressure"])
        d = deepcopy(event)
        d["game"] = "zzz"
        narrow(d, state)
        self.assertIn("切换", d["data"]["rules"])
        self.assertEqual(d["data"]["control"]["recent"], [3, 4])
        for pending, options in [(True, ["hold"]), (False, ["control"])]:
            d = deepcopy(event)
            d["data"]["pending"] = pending
            d["options"] = options
            narrow(d, state)
            self.assertEqual(d["data"]["control"]["recent"], [1, 2, 3, 4])
        for _ in range(5):
            state = update(state, event, {"auto_compacts": 0})
        self.assertFalse(state["pressure"])

    def test_native_boundary_and_repeated_tool_id(self):
        channel = '<channel source="ga_control">' + json.dumps({"ref": "X"}) + "</channel>"

        def row(role, blocks, **kw):
            return json.dumps(
                {"type": role, "sessionId": "s", "message": {"content": blocks, **kw}}
            )

        usage = {
            "input_tokens": 1,
            "cache_creation_input_tokens": 4,
            "cache_read_input_tokens": 100,
            "output_tokens": 8,
        }
        start = row("user", channel)
        compact = json.dumps(
            {
                "sessionId": "s",
                "subtype": "compact_boundary",
                "compactMetadata": {"trigger": "auto", "durationMs": 25000},
            }
        )
        tool = row("assistant", [], id="a", usage=usage)
        reply = row("assistant", [{"type": "text", "text": "X"}], id="b", usage=usage)
        stats = compact_stats([start, tool, tool, compact, reply], "s", "X")
        self.assertEqual(
            stats,
            {
                "context_input": 105,
                "new_input": 10,
                "cache_read": 200,
                "output": 16,
                "auto_compacts": 1,
                "compact_ms": 25000,
            },
        )
        self.assertIsNone(compact_stats([start, row("user", "other"), reply], "s", "X"))
        self.assertIsNone(compact_stats([start, reply], "other", "X"))


class LocalEvidence(TestCase):
    def test_case_requires_pairs_for_training_and_holdout(self):
        from scripts import author_la_branches as author

        spec = dict(
            node="world",
            intent="inspect",
            expected=["WORLD"],
            train=["first", [1, 2]],
            held=[["second", [3, 4]]],
            negative=["third", [5]],
        )
        with TemporaryDirectory() as tmp, patch.object(author, "PROJECT", Path(tmp)):
            path = Path(tmp) / ".local" / "branch-cases.json"
            path.parent.mkdir()
            with self.assertRaises(ValueError):
                author.Cases()["genshin"]
            for change in (
                dict(train=["first", [1]]),
                dict(held=[["second", [3]]]),
                dict(negative=["third", [False]]),
            ):
                path.write_text(json.dumps({"genshin": spec | change}), encoding="utf8")
                with self.assertRaises(ValueError):
                    author.Cases()["genshin"]
            path.write_text(json.dumps({"genshin": spec}), encoding="utf8")
            self.assertEqual(author.Cases()["genshin"].train, ("first", (1, 2)))
