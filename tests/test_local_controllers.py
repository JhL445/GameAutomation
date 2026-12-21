"""Regression examples from per-game recoveries. No windows or input."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from apps.combo_library import ASH_TEAM, Battle, select
from apps.field_routine import intent
from apps.starrail.controller import animation_pending
from apps.wuthering import controller as wu
from apps.zzz.controller import reward_source
from visual_processing.games.field_steps import Steps


class Controllers(TestCase):
    def test_supplement_requires_evidence_and_support(self):
        facts = dict(
            game="wuthering",
            scene="daily",
            activity=90,
            claimed_tiers=4,
            task_ready=False,
            claimable=False,
            waveplate_task_remaining=0,
            defeated=12,
            echo_box_ready=True,
            echo_box_points=20,
            nightmare_ready=True,
            nightmare_points=20,
        )
        self.assertEqual(wu.supplement(facts, {"nightmare", "echo_box"}), "echo_box")
        self.assertEqual(wu.supplement(facts, {"nightmare", "free_clear"}), "nightmare")
        self.assertEqual(wu.supplement(facts, {"free_clear"}), "free_clear")
        self.assertIsNone(wu.supplement(dict(facts, activity=100), {"echo_box"}))
        self.assertIsNone(wu.supplement(dict(facts, pending=True), {"free_clear"}))
        self.assertIsNone(wu.supplement(facts, set()))

    def test_echo_preference_never_invents_availability(self):
        from apps.field_policy import select
        from apps.wuthering.strategy import DEFAULT, FARM, VERSION

        ctx = dict(
            game="wuthering",
            account="local",
            day="2026-12-16",
            version=VERSION,
            available={DEFAULT: 40},
            prefer_echo=True,
        )
        self.assertEqual(select(ctx).stage, DEFAULT)
        ctx["available"][FARM] = 60
        self.assertEqual(select(ctx).stage, FARM)

    def test_chest_arrows(self):
        t = wu.ChestTracker()
        for i, marker in enumerate(((425, 420), (195, 282), (190, 261), (189, 246))):
            self.assertEqual(t.move(marker, i), "field_left")
        self.assertEqual(t.move((493, 239), 4), "field_walk")
        self.assertEqual(wu.chest_direction((648, 391)), "field_right")
        self.assertEqual(wu.chest_direction((529, 336)), "field_walk")

    def test_approach_can_change_bearing_before_the_next_move(self):
        t = wu.ChestTracker()
        self.assertEqual(t.move((606, 217), 4), "field_walk")
        self.assertEqual(t.move((620, 230), 5), "field_walk")
        self.assertIsNone(t.move((667, 263), 5))
        for _ in range(2):
            self.assertEqual(t.move((667, 263), 5), "field_right")

    def test_stalled_movement_counts_inputs_not_frames(self):
        t = wu.ChestTracker()
        for i in (0, 0, 0, 1, 1, 1):
            self.assertEqual(t.move((425, 267), i), "field_walk")
        self.assertEqual(t.move((426, 267), 2), "field_left")

    def test_bounded_combat_extensions(self):
        c = select(Battle("wuthering", "3.8.0", "余烬终课", "VI/90", ASH_TEAM, 3))
        for state in [("CLEAR", None), (None, None), ("FIGHT", 2)]:
            self.assertFalse(wu.extend_combat(c, state, 0))
        self.assertEqual(len(wu.extend_combat(c, ("FIGHT", 1), 2)), 8)
        self.assertFalse(wu.extend_combat(c, ("FIGHT", 1), 3))

    def test_tiny_recovery_only(self):
        self.assertTrue(wu.payment_matches(121, 122))
        for value in (120, 123, None, True, 122.0):
            self.assertFalse(wu.payment_matches(121, value))
        self.assertFalse(wu.payment_matches(240, 241))

    def test_reordered_waveplate_row(self):
        s = Steps.__new__(Steps)
        s.waveplate_rows = {"after_login": 2, "after_dodge": 3}
        s.counter = Mock()
        s.counter.read.side_effect = [0, 80, 160, 180, 181, None]
        for key, expected in [
            ("after_login", 180),
            ("after_dodge", 100),
            ("after_login", 20),
            ("after_login", 0),
            ("after_login", None),
            ("after_login", None),
        ]:
            self.assertEqual(s.progress(key, None), expected)
        self.assertEqual(s.counter.read.call_args_list[1].args[1], (219, 273, 289, 297))

    def test_daily_outcomes_are_game_specific(self):
        base = dict(
            game="wuthering",
            scene="daily",
            activity=30,
            claimable=False,
            claimed_tiers=1,
            task_ready=False,
            waveplate_task_remaining=20,
        )
        self.assertEqual(intent("wuthering", base), "challenge")
        self.assertEqual(intent("wuthering", dict(base, task_ready=True)), "claim_activity")
        self.assertEqual(intent("genshin", base), "inspect_daily")
        self.assertEqual(reward_source([]), "already_claimed")
        self.assertEqual(reward_source([dict(scene="DAILY_FULL")]), "verified")
        self.assertEqual(
            reward_source([dict(scene="DAILY_FULL", result="DAILY_REWARD")]),
            "claimed_this_run",
        )

    def test_rail_animation_retains_deadline(self):
        o = SimpleNamespace(scene="DAILY_TRAINING", facts={"activity": 100}, issues=())
        old = (o.scene, {"activity": 100})
        self.assertTrue(animation_pending(o, "CLAIM_TASK", old))
        o.facts["activity"] = 300
        self.assertFalse(animation_pending(o, "CLAIM_TASK", old))
