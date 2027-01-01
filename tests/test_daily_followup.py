"""Offline, no user history needed. Exercise negative gates and payment boundaries."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.genshin.daily import Daily
from apps.genshin.domain import Rotation
from apps.genshin.screening import decide
from apps.human_rotation import Feedback
from apps.starrail.route import DailyRoute, ECHO
from apps.target_tracking import TargetTrackingController
from tests.test_local_agent import obs
from visual_processing.games.combat_targets import Sight
from visual_processing.games.genshin_domain import lit_party_burst
from visual_processing.games.genshin_navigation import loading, route


class Echo(TestCase):
    def prepare(self, left=2, current=270):
        monday = datetime(2026, 12, 28, 6, tzinfo=timezone.utc)
        job = DailyRoute({}, max_runs=3, now=lambda: monday, feedback_dir=None)
        job.phase = "battle"
        job.runs = 3
        job.origin = ECHO
        job.echo_stage = "weekly"
        job.echo_remaining = left + 1
        job.snapshot.update(
            allocation="weekly_then_cavern",
            pending_battle=dict(
                stage="weekly",
                difficulty="VI",
                origin=ECHO,
                cost=30,
                runs=1,
                echo_before=left + 1,
                before=dict(current=current + 30, cap=300, reserve=200),
                payment={"开拓力": 30},
                support_slot=3,
            ),
        )
        result = obs(
            "BATTLE_RESULT",
            dict(
                success=True,
                runs=1,
                echo_after=left,
                echo_price=30,
                power=dict(current=current, cap=300, reserve=200),
                reward_layout="weekly_mixed",
            ),
            "exit_stage",
            "repeat_echo",
        )
        result.issues.append("incomplete_drop_grid")
        return job, result

    def test_fresh_debits_only(self):
        job, view = self.prepare()
        self.assertFalse(job.preview_review(view))
        self.assertEqual(job.snapshot["battles"], [])
        self.assertEqual(job.step(view).intent, "REPEAT_ECHO")
        self.assertEqual(job.snapshot["pending_battle"]["before"]["current"], 270)
        self.assertEqual(job.step(view).intent, "REVIEW")
        self.assertEqual(len(job.snapshot["battles"]), 1)

    def test_budget_and_unpriced_exit(self):
        for case in (
            "zero",
            "power",
            "budget",
            "allocation",
            "price",
            "recovery",
            "duplicate",
        ):
            job, view = self.prepare(
                left=0 if case == "zero" else 2, current=29 if case == "power" else 270
            )
            if case == "budget":
                job.runs = 1
            if case == "allocation":
                job.snapshot.pop("allocation")
            if case == "price":
                view.facts.pop("echo_price")
            if case == "recovery":
                job.snapshot["echo_readback"] = True
            if case == "duplicate":
                view.elements.append(dict(view.elements[-1]))
            self.assertEqual(job.step(view).intent, "EXIT_STAGE", case)
            self.assertNotIn("pending_battle", job.snapshot)


class Gallery(TestCase):
    def test_native_lock_requires_a_pair_and_reacquisition(self):
        tracker = TargetTrackingController("nte", middle_bound=True, mid_fight=True)
        arrow = Sight(pointer=(500, 897))
        bar = Sight(bar=(876, 290))
        self.assertNotEqual(tracker.plan(arrow, Sight(), 1).phase, "LOCK")
        self.assertNotEqual(tracker.plan(arrow, bar, 1).phase, "LOCK")
        initial = tracker.plan(arrow, arrow, 1)
        self.assertEqual(initial.operation, "nte_lock")
        tracker.sent(initial, 2)
        self.assertNotEqual(tracker.plan(arrow, arrow, 4_000_000_000).phase, "LOCK")
        tracker.sent(tracker.plan(bar, bar, 4_000_000_001), 4_000_000_002)
        self.assertEqual(tracker.plan(arrow, arrow, 4_000_000_003).phase, "LOCK")
        self.assertNotEqual(
            TargetTrackingController("nte", mid_fight=True).plan(arrow, arrow, 1).phase,
            "LOCK",
        )
        self.assertEqual(tracker.paired([], scene="LOOT").phase, "STOP")

    def test_veto_mismatched_set(self):
        from tests.test_farm_advice import build, card
        from apps.nte.strategy import Plan, GALLERY, BOXER, CURSE
        from apps.nte.live import Live

        plan = Plan("local", "day", "target", *GALLERY, "external", advice=build())
        port = Live.__new__(Live)
        port.report = Mock()
        port.s = Mock()
        port.s.pair = [SimpleNamespace(pixels=i) for i in range(2)]
        port.s.vision.read.return_value = "GALLERY_REWARD"
        port.s.vision.drops.return_value = [(153, None)]
        port.s.vision.cassette.return_value = card()
        opposite = BOXER if card()["set"] == CURSE else CURSE
        port.go = Mock()
        with (
            patch(
                "visual_processing.games.nte_cards.gallery_emblem",
                return_value=opposite,
            ),
            patch("apps.learning.skipped_item"),
        ):
            row = port.process_drops(plan, "batch")["items"][0]
        self.assertEqual(row["decision"], "review")
        self.assertEqual([c.args[0] for c in port.go.call_args_list], ["detail", "dismiss_detail"])


class Resin(TestCase):
    def test_preventive_recovery_only_on_bound_batch(self):
        for spent in (40, 80):
            r = dict(
                spent=spent,
                balance_after=120,
                selection={"kind": "artifact", "stage": "test"},
                party_at_tree=dict(status="low", settlement=40),
            )
            calls = []

            def visit(node, expected, goal, **kwargs):
                calls.append(node)
                if node == "entry":
                    self.assertEqual(kwargs["repeat"], spent != 40)
                    return dict(scene="LOW_RESIN")

            Daily(r, lambda: None).farm(visit, 40)
            self.assertEqual(calls, ["world", "revive", "entry"] if spent == 40 else ["entry"])

    def test_swap_cursor_survives_burst(self):
        from tests.combo_fixtures import synthetic_rotations

        synthetic_rotations(self)
        from apps.combo_library import HUMAN, formation_combo
        from apps.genshin.steel import cadence

        team = HUMAN["steel"]
        combo = cadence(formation_combo(team.game, team.version, team.slots))
        frames = [SimpleNamespace(pixels=0, captured_ns=t) for t in (1, 2)]
        for slot in (2, 3, 4):
            r = Rotation(team.version)
            r.policy = Feedback(combo)
            r.steps = tuple(s[1:] for s in combo.steps)
            j = next(i for i, (k, op, _) in enumerate(r.steps) if k == slot and op[-1].isdigit())
            r.policy.cursor = j
            reader = Mock()
            reader.slot.return_value = slot
            with (
                patch(
                    "visual_processing.games.genshin_domain.health_ink",
                    return_value=0.92,
                ),
                patch(
                    "visual_processing.games.genshin_domain.lit_party_burst",
                    return_value=True,
                ),
            ):
                self.assertEqual(r.propose(reader, frames)[0], "field_burst")
                r.sent(3)
                self.assertEqual(r.policy.cursor, j)
                frames[-1].captured_ns += 10
                self.assertEqual(r.propose(reader, frames)[0], r.steps[j][1])

    def test_unknown_stage_and_unlit_disc(self):
        dark = np.zeros((1080, 1920, 3), np.uint8)
        self.assertTrue(loading(dark))
        self.assertIsNone(route(dark, "artifact", "new", True))
        for slot in (1, 2, 3, 4):
            self.assertFalse(lit_party_burst(dark, slot))
        dark[:] = (0, 190, 255)
        self.assertFalse(lit_party_burst(dark, 2))

    def test_icons_only_offer_lock(self):
        item = dict(
            title="x",
            slot="时之沙",
            set="a",
            main="atk%",
            subs=["cd", "cr", "er", "em"],
            mark="new",
            level=0,
            rarity=5,
            equipped=False,
            verified=True,
        )
        rules = {
            "a": dict(
                main={"时之沙": ["atk%"]},
                good=item["subs"],
                core=["cr", "cd"],
                three="review",
            )
        }
        view = item, {"lock": (10, 20, 30, 40)}
        self.assertEqual(decide([view, view], rules)[0], "lock")
        self.assertEqual(decide([view, None], rules)[0], "review")
        other = dict(item, main="hp%"), view[1]
        self.assertEqual(decide([other, other], rules), ("review", "off_main_keep"))
        poor = dict(item, subs=["def", "hp", "er", "em"]), view[1]
        self.assertEqual(decide([poor, poor], rules), ("review", "variable_main_keep"))
