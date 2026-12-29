"""Party binding, roster permutations, and trace-only NTE combat regression."""

from dataclasses import replace
from itertools import permutations
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.combo_library import HUMAN, Combo, select
from apps.human_rotation import Feedback
from apps.nte.battle import fight, fitted_party, fitted_rotation, paired_health
from apps.nte.canhong import enabled_segment
from apps.nte.characters import CHARACTERS, Canhong
from apps.party import Character, PartyState, TeamPlan, Turn
from ext_intf import LaunchError

TRAINED = HUMAN["gallery"]
LIVE = replace(TRAINED, version="1.6.10", opener=1)
DUTY = {"mode": "production", "gallery_step": "arena", "package": LIVE.version}
STEPS = (
    (2, "field_attack"),
    (2, "field_3"),
    (3, "field_attack"),
    (3, "field_4"),
    (4, "field_skill"),
    (4, "field_3"),
    (3, "field_skill"),
    (3, "field_2"),
)
SOURCE = Combo(
    "nte.gallery.l1",
    TRAINED,
    tuple(("FIGHT", slot, op, 0.2) for slot, op in STEPS),
    "fixture",
)
PAIR = (NS(pixels=0), NS(pixels=1))


def hud(*orders):
    return NS(
        portrait_order=lambda i: orders[i],
        read=lambda _: "FIGHT",
        fresh=lambda _: True,
        coin_combo=select(LIVE),
    )


class PartyRotationTests(TestCase):
    def test_all_orders_bind_the_same_characters_and_complete_one_cycle(self):
        for order in permutations(range(4)):
            with (
                self.subTest(order=order),
                patch("apps.nte.battle.demonstrated", return_value=SOURCE),
            ):
                combo = fitted_rotation(hud(order, order), PAIR, LIVE)
                slots = combo.battle.slots
                self.assertEqual(combo.battle.version, LIVE.version)
                self.assertEqual(slots[combo.battle.opener - 1], TRAINED.slots[1])
                self.assertEqual(enabled_segment(combo, DUTY), 1)
                party = TeamPlan.from_demo(SOURCE, CHARACTERS).bind(combo.battle)
                self.assertIsInstance(party.members[combo.battle.opener - 1], Canhong)
                policy = Feedback(combo)
                active = combo.battle.opener
                for index, (original, action) in enumerate(STEPS):
                    self.assertEqual(slots[active - 1], TRAINED.slots[original - 1])
                    self.assertEqual(party.step(index)["owner"], slots[active - 1])
                    move = policy.propose(active, 2 * index + 1)
                    if action[-1].isdigit():
                        active = int(move.operation[-1])
                        self.assertEqual(slots[active - 1], TRAINED.slots[int(action[-1]) - 1])
                    else:
                        self.assertEqual(move.operation, action)
                    policy.sent(move, 2 * index + 2)
                self.assertEqual((active, policy.cursor), (combo.battle.opener, 0))
                self.assertEqual(
                    [party.step(i)["next_member"] for i in (2, 6)],
                    [TRAINED.slots[3], TRAINED.slots[1]],
                )
                self.assertFalse(party.members[order.index(0)].segments)
                self.assertEqual(
                    [part[0][2] for part in party.moves_for(TRAINED.slots[2])],
                    ["field_attack", "field_skill"],
                )

    def test_profile_from_same_party_does_not_change_stage(self):
        current = replace(LIVE, version="3.0.0", stage="other", difficulty="II")
        order = (0, 1, 2, 3)
        with patch("apps.nte.battle.demonstrated", return_value=SOURCE) as load:
            combo = fitted_rotation(hud(order, order), PAIR, current)
            load.assert_called_once_with(TRAINED)
        self.assertEqual(combo.battle, replace(current, opener=2))
        self.assertEqual(enabled_segment(combo, dict(DUTY, package=current.version)), 1)
        self.assertIsNone(enabled_segment(combo, dict(DUTY, pending="claim")))
        plan = TeamPlan.from_demo(SOURCE)
        with self.assertRaises(ValueError):
            plan.bind(replace(current, game="genshin"))
        with self.assertRaises(ValueError):
            plan.bind(replace(current, slots=(*LIVE.slots[:3], "unknown")))

    def test_replace_one_member_without_retraining_or_copying_others(self):
        class Substitute(Character):
            def moves(self, key):
                if key == "support":
                    return (("field_skill", 0.25), ("field_burst", 0.5))
                return super().moves(key)

        plan = TeamPlan.from_demo(SOURCE, CHARACTERS)
        original = plan.bind(LIVE)
        first, second, _, final = plan.turns

        def build(base):
            return base.with_member(
                LIVE.slots[3],
                Substitute("new"),
                name="nte.other",
                evidence="fixture",
                turns=(first, second, Turn("new", "support", 0.19), final),
            )

        alternate = build(plan)
        observed = replace(LIVE, slots=(*LIVE.slots[:3], "new"))
        view = hud((0, 1, 2, 4), (0, 1, 2, 4))
        view.extra_portraits = {"new": object()}
        with patch("apps.nte.battle.demonstrated", return_value=SOURCE):
            self.assertIsNone(fitted_party(view, PAIR, LIVE))
            with patch.dict("apps.nte.battle.TEAM_BUILDERS", {frozenset(observed.slots): build}):
                changed = fitted_party(view, PAIR, LIVE)
        self.assertEqual(changed.combo.id, "nte.other")
        self.assertEqual(
            changed.moves_for("new")[0],
            (
                ("FIGHT", 4, "field_skill", 0.25),
                ("FIGHT", 4, "field_burst", 0.5),
                ("FIGHT", 4, "field_3", 0.19),
            ),
        )
        self.assertEqual(changed.step(2)["next_member"], "new")
        for key in observed.slots[:3]:
            self.assertEqual(changed.moves_for(key), original.moves_for(key))
        leader = changed.members[1]
        self.assertIs(leader.opener(first.routine, DUTY), leader)
        self.assertIsNone(leader.opener(first.routine, dict(DUTY, pending="claim_40")))
        changed.members[2].hp_percent = 15
        self.assertIsNone(original.members[2].hp_percent)
        self.assertIsNone(alternate.bind(observed).members[2].hp_percent)
        with self.assertRaises(ValueError):
            alternate.bind(LIVE)

    def test_recorded_plans_round_trip_exactly(self):
        from apps.combo_library import demonstrated

        for key in ("gallery", "clock", "judge"):
            source = demonstrated(HUMAN[key])
            if not source:
                self.skipTest("private NTE demonstration unavailable")
            plan = TeamPlan.from_demo(source, CHARACTERS)
            self.assertEqual(plan.bind(source.battle).combo.steps, source.steps)
            for character in plan.characters:
                for routine in character.routines.values():
                    self.assertFalse(any(action[-1].isdigit() for action, _ in routine))

    def test_no_obsolete_macro_if_roster_or_model_missing(self):
        order = (0, 1, 2, 3)
        for other in (None, (0, 1, 2, 2), (1, 0, 2, 3), order):
            s = NS(
                vision=hud(order, other),
                pair=PAIR,
                state=DUTY.copy(),
                use_demonstrations=True,
                submit=Mock(),
            )
            with (
                patch("apps.nte.battle.demonstrated", return_value=None) as load,
                self.assertRaises(LaunchError) as exc,
            ):
                fight(s, "FIGHT", LIVE.stage, LIVE.difficulty)
            self.assertEqual(exc.exception.code, "NO_PARTY")
            self.assertEqual(load.call_count, int(other == order))
            s.submit.assert_not_called()
            self.assertIn("rotation_issue", s.state)

    def test_stale_receipts_and_faded_bars_never_confirm_a_character(self):
        party = PartyState("wuthering", 3)
        a, b = (NS(session_id="camera", frame_id=i, captured_ns=i * 1000) for i in (1, 2))
        hp = {
            "session_id": "camera",
            "frames": [1, 2],
            "slots": ["full", "low", "unknown"],
            "percentages": [100, 18, 100],
        }
        self.assertTrue(party.observe(b, 2, hp))
        self.assertIs(paired_health(NS(pair=(a, b), party_state=party)), hp)
        self.assertFalse(party.observe(a, 1, {}))
        self.assertEqual(party.active_slot, 2)
        self.assertEqual([m.hp_percent for m in party.members], [100, 18, None])
        self.assertFalse(party.observe(NS(session_id="new", frame_id=3, captured_ns=3000), 3, hp))
        self.assertTrue(
            party.observe(NS(session_id="camera", frame_id=3, captured_ns=3000), None, {})
        )
        self.assertIsNone(party.active_slot)
        self.assertTrue(all(m.hp_percent is None for m in party.members))
