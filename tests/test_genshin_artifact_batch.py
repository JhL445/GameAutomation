"""Synthetic branches that the historical first-card-only trace cannot cover."""

from contextlib import nullcontext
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
        poor = panel(main="生命值7.0%")[0], {"lock": (30, 50, 60, 90)}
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
        self.assertEqual(self.rows[0]["advice"], "discard")
        self.assertEqual(self.rows[0]["reason"], "missing_action")
        self.assertEqual([r["reason"] for r in self.rows[1:]], ["no_criteria"] * 2)
        self.assertEqual(self.status["visited"], 3)
        self.assertFalse(self.sent("discard") or self.sent("lock"))
        self.assertEqual(len(self.sent("back_to_loot")), 3)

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
