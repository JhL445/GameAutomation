"""Synthetic branches that the historical first-card-only trace cannot cover."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.field_routine import Review
from apps.gear_advice import artifacts
from apps.genshin import screening as la
from apps.screening_summary import action_rows
from tests.test_action_screening import RULE, facts, panel
from visual_processing.games.genshin_artifacts import Tile

A = Tile(580, "示例之杯", "unmarked")
B = replace(A, x=720)
C = replace(A, x=860)
LOCKED = replace(B, mark="lock")
PERFECT = panel()
CONFIRMED = panel(lock="取消锁定")
UNKNOWN = (dict(PERFECT[0], set="未标定套装"), PERFECT[1])


class ArtifactBatch(TestCase):
    def setUp(self):
        self.report = {
            "selection": {"kind": "artifact", "stage": "甲本"},
            "target": "角色甲",
            "target_verified": True,
            "screening": {
                "stage": "甲本",
                "schema": artifacts(facts()),
                "target": "角色甲",
                "rules": {"甲套": RULE},
            },
            "events": [{"scene": "LOOT"}],
            "spent": 40,
            "balance_after": 80,
            "pending": None,
        }
        self.session = Mock(r=self.report, s=NS(incidents=[]))
        self.session.trace.return_value.directory.name = "mock"
        self.session.trace.return_value.send.return_value = NS(state="SENT", completed_ns=123)
        self.identities = {"faded": A.title, "other": "另一个名字"}
        for attr in ("FrameCapture", "InputController"):
            self.enterContext(patch.object(la, attr, return_value=nullcontext()))
        self.enterContext(patch.object(la, "publish"))
        self.warn = self.enterContext(patch.object(la, "gap"))
        self.enterContext(patch.object(la, "Command", for_frame=lambda frame, op, box: (op, box)))
        self.enterContext(
            patch.object(
                la,
                "grid",
                side_effect=lambda im, *args: im if isinstance(im, list) else None,
            )
        )
        self.enterContext(
            patch.object(
                la,
                "detail",
                side_effect=lambda im, *args, **kw: im if isinstance(im, tuple) else None,
            )
        )
        self.enterContext(
            patch.object(
                la,
                "panel_identity",
                side_effect=lambda im: self.identities.get(im) if isinstance(im, str) else None,
            )
        )

    def feed(self, *images):
        self.session.pair.side_effect = [
            tuple(NS(frame_id=2 * i + j, session_id="batch", pixels=im) for j in (1, 2))
            for i, im in enumerate(images)
        ]
        la.inspect_batch(self.session)

    @property
    def rows(self):
        return self.report["artifact_audit"]["40"]

    @property
    def status(self):
        return self.report["artifact_batches"]["40"]

    def sent(self, intent):
        return [
            c.args[1]
            for c in self.session.trace.return_value.send.call_args_list
            if c.args[2] == intent
        ]

    def test_unreadable_first_then_skip_existing_then_lock_duplicate_title(self):
        grid = [A, LOCKED, C]
        final = [A, LOCKED, replace(C, mark="lock")]
        self.feed(
            grid,
            grid,
            "faded",
            "faded",
            "faded",
            "faded",
            grid,
            grid,
            PERFECT,
            PERFECT,
            CONFIRMED,
            CONFIRMED,
            final,
        )
        self.assertEqual(
            self.sent("inspect_artifact"),
            [("click_element", A.box), ("click_element", C.box)],
        )
        self.assertEqual(len(self.sent("back_to_loot")), 2)
        self.assertEqual(len(self.sent("lock")), 1)
        self.assertEqual(self.rows[0]["reason"], "unconfirmed_detail")
        self.assertEqual(self.rows[1]["decision"], "existing")
        self.assertEqual(self.rows[2]["mark_after"], "lock")
        self.assertEqual(self.status["state"], "traversed")
        self.assertEqual(self.status["detail_pairs"], 1)
        self.assertIn("五星 3 · 打开 2 · 读全 1", str(action_rows(self.report)))
        la.inspect_batch(self.session)
        self.assertEqual(len(self.sent("lock")), 1)

    def test_no_unknown_control_or_star_click_and_three_items_visited(self):
        grid = [A, B, C]
        poor = (
            dict(panel(main="生命值7.0%")[0], subs=["def", "def%", "em", "er"]),
            {"lock": (30, 50, 60, 90)},
        )
        self.feed(
            grid,
            grid,
            poor,
            poor,
            grid,
            grid,
            UNKNOWN,
            UNKNOWN,
            grid,
            grid,
            UNKNOWN,
            UNKNOWN,
            grid,
        )
        self.assertEqual(self.rows[0]["advice"], "review")
        self.assertEqual(self.rows[0]["reason"], "leave_unlocked")
        self.assertEqual([r["reason"] for r in self.rows[1:]], ["no_criteria"] * 2)
        self.assertEqual(self.status["visited"], 3)
        self.assertFalse(self.sent("discard") or self.sent("lock"))
        self.assertEqual(len(self.sent("back_to_loot")), 3)

    def enable_research(self):
        self.session.folder = Path(self.enterContext(TemporaryDirectory()))
        self.session.s.advisor = NS(
            provider_name="Claude",
            bound_game="genshin",
            mode="live",
            cfg=NS(tool_access="full"),
            cancel=None,
        )

    def test_replay_requires_dedicated_full_channel_and_cannot_enter_live_lookup(self):
        from apps.claude_control import ClaudeControl

        advisor = Mock(spec=ClaudeControl)
        advisor.provider_name, advisor.mode, advisor.bound_game = "Claude", "replay", "genshin"
        advisor.cfg = NS(scope_game="genshin", transport="channels", tool_access="full")
        self.assertTrue(la._can_research(advisor, True))
        self.assertFalse(la._can_research(advisor, False))
        for key, value in (
            ("scope_game", "zzz"),
            ("scope_game", None),
            ("transport", "cli"),
            ("tool_access", "restricted"),
        ):
            with patch.object(advisor.cfg, key, value):
                self.assertFalse(la._can_research(advisor, True))
        advisor.mode = "live"
        self.assertFalse(la._can_research(advisor, True))
        self.assertTrue(la._can_research(advisor, False))

    def test_missing_companion_research_through_training_contract_then_recheck(self):
        from apps.claude_transport import make_event
        from apps.claude_channel import validate_answer

        self.enable_research()
        name = UNKNOWN[0]["set"]

        def reply(cfg, req, *args, **kwargs):
            event = make_event(req, None, allow_tools=True)
            self.assertEqual(event["kind"], "training")
            self.assertIn("WebSearch", event["data"]["rules"])
            self.assertNotIn("本轮验证联网补查", event["data"]["rules"])
            replay = dict(req, mode="replay", training={**req["training"], "mode": "replay"})
            offline = make_event(replay, None, allow_tools=True)
            self.assertIn("本轮验证联网补查", offline["data"]["rules"])
            self.assertNotIn("禁止调用任何工具", event["data"]["rules"])
            self.assertEqual(event["data"]["farm"]["stages"], {"甲本": [name]})
            self.assertEqual(event["options"], ["t1a1", "defer"])
            answer = dict(
                ref=event["ref"],
                choice="t1a1",
                scene="TRAINING_PLAN",
                reason="示例 https://example.org/guide",
                advice={"artifacts": {name: RULE}},
            )
            validate_answer(event, answer)
            long = dict(answer, reason="依据" * 180 + " https://example.org/guide")
            self.assertEqual(validate_answer(event, long), long)
            with self.assertRaises(ValueError):
                validate_answer(event, dict(long, reason="长" * 1025))
            del event["data"]["farm"]["lookup"]
            with self.assertRaises(ValueError):
                validate_answer(event, long)
            return long, dict(cli_wall_ms=1)

        locked = dict(UNKNOWN[0], mark="lock"), {}
        after = [replace(A, mark="lock"), B]
        final = [after[0], LOCKED]
        with patch("apps.claude_transport.exchange", side_effect=reply) as ask:
            self.feed(
                [A, B],
                [A, B],
                UNKNOWN,
                UNKNOWN,
                locked,
                locked,
                after,
                after,
                UNKNOWN,
                UNKNOWN,
                locked,
                locked,
                final,
            )
        ask.assert_called_once()
        self.assertEqual(len(self.sent("lock")), 2)
        self.assertEqual(self.report["screening"]["rules"], {"甲套": RULE, name: RULE})
        self.assertEqual(self.report["screening"]["lookups"][name]["state"], "accepted")
        self.assertEqual(self.report["selection"]["stage"], "甲本")
        self.assertEqual(self.status["state"], "traversed")
        self.warn.assert_not_called()

    def test_research_recovers_a_missing_primary_but_not_a_broken_plan(self):
        self.enable_research()
        plan = self.report["screening"]
        plan["rules"] = {"甲套": dict(RULE, core=["unknown"])}
        self.assertFalse(la.fill_missing(self.report))
        plan["rules"] = {}
        proposal = dict(
            name="角色甲",
            artifact="甲本",
            artifacts={"甲套": RULE},
            reason="资料 https://example.org/primary",
        )
        with patch("scripts.probe_genshin_training.handoff", return_value=proposal) as ask:
            self.feed([A], [A], PERFECT, PERFECT, CONFIRMED, CONFIRMED, [replace(A, mark="lock")])
        ask.assert_called_once()
        self.assertEqual(self.rows[0]["mark_after"], "lock")
        self.assertEqual(plan["rules"], {"甲套": RULE})

    def test_loot_evidence_shares_public_labels_only(self):
        item = PERFECT[0]
        r = dict(
            self.report,
            domain_verified=["甲本", "IV"],
            events=[dict(scene="LOOT", node="drops", reason="private")],
        )
        proof = la._loot_evidence(r, item)
        self.assertEqual(
            proof,
            dict(
                stage="甲本",
                difficulty="IV",
                title=item["title"],
                slot=item["slot"],
                set="甲套",
                evidence="verified_domain_and_loot_pair",
            ),
        )
        for change in [
            dict(pending="debit"),
            dict(domain_verified=["乙本", "IV"]),
            dict(events=[]),
            dict(events=[dict(scene="WORLD", node="drops")]),
        ]:
            self.assertIsNone(la._loot_evidence(r | change, item))

    def test_lookup_cannot_authorize_stale_click(self):
        self.enable_research()
        name = UNKNOWN[0]["set"]
        proposal = dict(
            name="角色甲",
            artifact="甲本",
            artifacts={name: RULE},
            reason="资料 https://example.org/guide",
        )
        with patch("scripts.probe_genshin_training.handoff", return_value=proposal):
            self.feed([A], [A], UNKNOWN, PERFECT, PERFECT, [A])
        self.assertEqual(self.rows[0]["reason"], "detail_changed")
        self.assertFalse(self.sent("lock"))

    def test_missing_rules_timeout_is_once_and_does_not_block_other_items(self):
        self.enable_research()
        grid = [A, B, C]
        with patch("scripts.probe_genshin_training.handoff", side_effect=TimeoutError) as ask:
            self.feed(
                grid,
                grid,
                UNKNOWN,
                UNKNOWN,
                grid,
                grid,
                UNKNOWN,
                UNKNOWN,
                grid,
                grid,
                PERFECT,
                PERFECT,
                CONFIRMED,
                CONFIRMED,
                [A, B, replace(C, mark="lock")],
            )
        ask.assert_called_once()
        self.assertEqual(
            [r["reason"] for r in self.rows], ["no_criteria"] * 2 + ["priority_covered"]
        )
        self.assertEqual(len(self.sent("lock")), 1)
        self.assertEqual(self.status["state"], "traversed")

    def test_empty_table_research_refuses_wrong_binding_extra_sets_invalid_and_unsourced(self):
        self.enable_research()
        plan = self.report["screening"]
        name = PERFECT[0]["set"]
        base = dict(
            name="角色甲",
            artifact="甲本",
            artifacts={name: RULE},
            reason="资料 https://example.org/guide",
        )
        for change in [
            dict(name="角色乙"),
            dict(artifact="乙本"),
            dict(artifacts={"乙套": RULE}),
            dict(artifacts={name: RULE, "乙套": RULE}),
            dict(reason="未核实"),
            dict(artifacts={name: dict(RULE, core=["hp"])}),
            dict(weapon="另一副本"),
        ]:
            plan.update(rules={}, lookups={})
            self.assertTrue(la.fill_missing(self.report))
            with patch("scripts.probe_genshin_training.handoff", return_value=base | change):
                self.assertFalse(la.supplement(self.session, PERFECT[0]))
            self.assertEqual(plan["rules"], {name: "review"})
        self.report["pending"] = "artifact"
        plan.update(lookups={})
        with patch("scripts.probe_genshin_training.handoff") as ask:
            self.assertFalse(la.supplement(self.session, PERFECT[0]))
            ask.assert_not_called()

    def test_changed_grid_and_unidentified_overlays_stop_without_more_actions(self):
        grid = [A, B]
        self.feed(grid, grid, UNKNOWN, UNKNOWN, [LOCKED])
        self.assertEqual(self.status["state"], "interrupted")
        self.assertEqual(self.status["remaining"], 1)
        self.assertEqual(len(self.sent("inspect_artifact")), 1)
        self.assertEqual(len(self.rows), 2)

    def test_unrelated_overlay_is_not_dismissed(self):
        self.feed([A, B], [A, B], None, None)
        self.assertFalse(self.sent("back_to_loot"))
        self.assertEqual(self.status["state"], "interrupted")
        self.assertEqual(len(self.sent("inspect_artifact")), 1)

    def test_retries_noop_selection_once_and_visits_next(self):
        grid = [A, B]
        self.feed(*([grid] * 8), UNKNOWN, UNKNOWN, grid)
        self.assertEqual([cmd[1] for cmd in self.sent("inspect_artifact")], [A.box, A.box, B.box])
        self.assertEqual(self.rows[0]["reason"], "select_no_effect")
        self.assertEqual(self.status["visited"], 1)

    def test_mark_timeout_neither_repeats_nor_moves_to_next_slot(self):
        grid = [A, B]
        with self.assertRaises(Review):
            self.feed(grid, grid, PERFECT, PERFECT, PERFECT, PERFECT)
        self.assertEqual(self.report["pending"], "artifact")
        self.assertEqual(self.status["remaining"], 1)
        self.assertEqual(len(self.sent("lock")), 1)
        self.assertFalse(self.sent("back_to_loot"))

    def test_policy_mismatch_is_visible_and_never_starts(self):
        self.report["target"] = "另一个角色"
        self.feed([A, B])
        self.assertEqual(self.status["expected"], 2)
        self.assertEqual(self.status["state"], "interrupted")
        self.assertFalse(self.sent("inspect_artifact"))

    def test_rereads_faded_grid_and_panel_then_verifies_unchanged_slot(self):
        grid = [A, B]
        self.feed(
            None,
            grid,
            grid,
            None,
            PERFECT,
            PERFECT,
            PERFECT,
            CONFIRMED,
            CONFIRMED,
            None,
            [replace(A, mark="lock"), B],
            [replace(A, mark="lock"), B],
            UNKNOWN,
            UNKNOWN,
            [replace(A, mark="lock"), B],
        )
        self.assertEqual(len(self.sent("lock")), 1)
        self.assertEqual(self.status["remaining"], 0)
        self.assertEqual(self.status["detail_pairs"], 2)
        self.assertEqual(self.rows[0]["mark_after"], "lock")
