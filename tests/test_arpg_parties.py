"""Character routines, switch axes and observed state. No game or provider needed."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from apps.combo_library import HUMAN, bind_combat, demonstrated, party_rotation
from apps.genshin import characters as gi
from apps.genshin.domain import Rotation as Traveler
from apps.human_rotation import Action
from apps.party import TeamPlan
from apps.wuthering import characters as wu
from apps.wuthering.reflex import Rotation, fitted_rotation
from itertools import permutations


def by_actor(combo):
    """Normalize only slot numbers. Every delay, action and target must still match."""
    names = combo.battle.slots
    return [
        (names[slot - 1], names[int(op[-1]) - 1] if op[-1].isdigit() else op, delay)
        for _, slot, op, delay in combo.steps
    ]


def check_orders(source, battle, style):
    from dataclasses import replace

    before = by_actor(bind_combat(source, battle, style=style).combo)
    count = 0
    for order in permutations(battle.slots):
        after = bind_combat(source, replace(battle, slots=order), style=style)
        if by_actor(after.combo) != before:
            raise ValueError("character, timing or switch target changed")
        count += 1
    return count


def frame(n):
    return SimpleNamespace(session_id="demo", frame_id=n, captured_ns=n * 10_000_000, pixels=None)


class Characters(TestCase):
    def test_xin_and_suoming_only_advance_their_own_cues_on_receipt(self):
        xin, suo = wu.Xin("心"), wu.Suoming("锁暝")
        hold = Action("wu_charge", 0.14, "combo", 0)
        prep = xin.adjust(hold, "blue_form")
        self.assertEqual(prep.operation, "field_echo")
        self.assertFalse(xin.prepared_form)
        xin.sent(prep)
        self.assertIs(xin.adjust(hold, "blue_form"), hold)
        echo = replace(hold, operation="field_echo")
        e = suo.adjust(echo, "dark_q")
        self.assertEqual(e.operation, "field_skill")
        suo.sent(e)
        wait = suo.adjust(echo, "dark_q")
        self.assertEqual(wait.operation, "wu_flurry")
        suo.sent(wait)
        self.assertEqual(suo.adjust(wait, "lit_q").reason, "late_q")
        self.assertFalse(suo.at_slot(3).used_e)
        self.assertFalse(xin.at_slot(2).prepared_form)

    def test_relay_does_not_skip_required_techniques(self):
        actor = wu.Lili("莉莉", slot=1)
        steps = (("FIGHT", 1, "wu_flurry", 0.16), ("FIGHT", 1, "field_3", 0.21))
        self.assertEqual(actor.relay(steps, 0), (1, "field_3", 0.21))
        self.assertIsNone(actor.relay((("FIGHT", 1, "field_skill", 0.2), *steps), 0))

    def test_burst_template_moves_with_actor_and_cooldown_is_local(self):
        a = gi.Mitiya("米提亚", slot=1)
        swap = Action("field_4", 0.2, "combo", 1)
        opts = {"macro": False, "single_taps": False, "daily": True, "lead": 3}
        pair = (frame(1), frame(2))
        with (
            patch.object(gi.vp, "health_ink", return_value=0.90),
            patch.object(gi.vp, "lit_party_burst", return_value=True) as lit,
        ):
            q = a.before_swap(swap, pair, **opts)
            lit.assert_called_with(None, 4)
            self.assertEqual(q.operation, "field_burst")
            self.assertIsNone(a.burst_at)
            a.sent(q, pair[1].captured_ns)
            self.assertIs(a.before_swap(swap, pair, **opts), swap)
            self.assertIsNone(a.at_slot(2).burst_at)


class Demonstrations(TestCase):
    def source(self, key):
        source = demonstrated(HUMAN[key])
        if not source:
            self.skipTest("L1 combat artifacts unavailable")
        return source

    def test_all_demonstrations_preserve_every_delay_and_terminal_segment(self):
        for key, expected in (("steel", 22), ("tacet", 45), ("keto", 60)):
            source = self.source(key)
            party = bind_combat(source, source.battle)
            self.assertEqual(len(party.combo.steps), expected)
            self.assertEqual(party.combo.steps, source.steps)
            for index, (_, slot, op, _) in enumerate(source.steps):
                receipt = party.step(index)
                self.assertEqual(receipt["owner"], source.battle.slots[slot - 1])
                if op[-1].isdigit():
                    self.assertEqual(receipt["next_slot"], int(op[-1]))
            if key != "keto":
                self.assertIsNone(party.step(expected - 1)["next_slot"])
                self.assertEqual(len(party.members[0].segments), 2)

    def test_slot_rebinding_preserves_gestures_for_each_game(self):
        for key, size in (("steel", 24), ("tacet", 6)):
            source = self.source(key)
            battle = replace(source.battle, version="19.0.7", stage="different")
            self.assertEqual(check_orders(source, battle, "macro"), size)
            self.assertEqual(party_rotation(battle).battle, battle)
            with self.assertRaises(ValueError):
                bind_combat(source, replace(battle, slots=("?", *battle.slots[1:])))
            with self.assertRaises(ValueError):
                bind_combat(source, replace(battle, slots=(battle.slots[1], *battle.slots[1:])))

    def test_two_uninterrupted_cycles_through_the_executors(self):
        # Inject perfect switch acknowledgements. This checks the dispatch
        # contract, independently of the held-out footage's actual transfers.
        for key, style in (
            ("steel", "macro"),
            ("tacet", "adaptive"),
            ("keto", "macro"),
        ):
            source = self.source("tacet" if key == "keto" else key)
            battle = HUMAN[key]
            if key == "steel":
                policy = Traveler(battle.version)
                with patch("apps.genshin.domain.current_party", return_value=battle.slots):
                    policy.observe((frame(1), frame(2)))
                policy.group_attacks()
            else:
                party = bind_combat(source, battle, style=style, as_party=style == "macro")
                policy = Rotation(party.combo, party=party, adaptive=True)
            combo = policy.party.combo
            slot = combo.battle.opener
            for i, (_, expected, op, delay) in enumerate(combo.steps * 2):
                self.assertEqual(slot, expected)
                pair = frame(3 * i + 4), frame(3 * i + 5)
                sent_at = pair[-1].captured_ns + 1
                if key == "steel":
                    model = SimpleNamespace(slot=lambda image, cur=slot: cur)
                    self.assertEqual(policy.propose(model, pair), (op, delay))
                    self.assertEqual(policy.pending.index, i % len(combo.steps))
                    policy.sent(sent_at)
                else:
                    move = policy.propose(("FIGHT", slot), pair[-1].captured_ns)
                    self.assertEqual((move.operation, move.delay), (op, delay))
                    self.assertEqual(move.step, i % len(combo.steps))
                    policy.sent(move, slot, sent_at)
                if op[-1].isdigit():
                    slot = int(op[-1])
            self.assertEqual(slot, battle.opener)

    def test_new_member_reuses_all_other_segments(self):
        class Guest(gi.Adventurer):
            name = "practice"
            attack = "gi_triple"

        source = self.source("steel")
        plan = TeamPlan.from_demo(source, gi.CHARACTERS)
        base = plan.bind(source.battle, style="macro")
        old = gi.Mitiya.name
        guest = Guest(Guest.name, {"short": (("field_attack", 0.2),)})
        turns = [
            replace(t, actor=guest.identity, routine="short") if t.actor == old else t
            for t in plan.turns
        ]
        revised = plan.with_member(old, guest, turns=turns, name="fixture", evidence="synthetic")
        party = revised.bind(
            replace(source.battle, slots=(*source.battle.slots[:3], guest.identity)),
            style="macro",
        )
        for name in source.battle.slots[:3]:
            self.assertEqual(base.moves_for(name), party.moves_for(name))
        self.assertEqual(party.moves_for(guest.identity)[0][0][2], "gi_triple")
        self.assertEqual(
            party.step(party.members[1].segments[0].start)["next_member"],
            guest.identity,
        )
        self.assertFalse(base.moves_for(guest.identity))

    def test_new_formation_needs_two_fresh_observations_and_rekeys_lead(self):
        source = self.source("steel")
        roster = source.battle.slots[::-1]
        actor = Traveler("8.0.0")
        with patch("apps.genshin.domain.current_party", return_value=roster):
            actor.observe((frame(1), frame(1)))
            self.assertIsNone(actor.party)
            actor.observe((frame(1), frame(2)))
            actor.group_attacks()
        self.assertEqual(actor.party.combo.battle.opener, 4)
        self.assertIsInstance(actor.party.members[3], gi.Mavuika)
        self.assertEqual(actor.party.step(0)["next_slot"], 3)
        self.assertIsInstance(actor.party.members[2], gi.Xilonen)

    def test_resonator_bench_and_animation_do_not_inherit_active_hp(self):
        source = self.source("tacet")
        party = bind_combat(source, source.battle, style="adaptive")
        rotation = Rotation(party.combo, adaptive=True, party=party)
        with patch(
            "visual_processing.games.wuthering_menu.combat_health",
            side_effect=[98, 97, 20, 21],
        ):
            rotation.observe_party((frame(1), frame(2)), ("FIGHT", 1), 0)
            snap = rotation.observe_party((frame(3), frame(4)), ("FIGHT", 2), 0)
            self.assertEqual(snap["hp_percent"], [None, 21, None])
            self.assertEqual(snap["last_hp"][0], (97, 2))
            self.assertFalse(party.observe(frame(3), 1, {}))
            hidden = rotation.observe_party((frame(5), frame(6)), ("ECHO", None), 0)
            self.assertIsNone(hidden["observed_slot"])
            self.assertEqual(hidden["hp_percent"], [None] * 3)

    def test_version_does_not_identify_an_arena_or_a_team(self):
        source = self.source("tacet")
        battle = replace(source.battle, version="5.0.0")
        vision = SimpleNamespace(
            version=battle.version,
            arena=lambda im: im,
            read=lambda im: ("FIGHT", 1),
            party=lambda im, hud: battle.slots,
        )
        self.assertEqual(fitted_rotation(vision, ["tacet"] * 2, battle), source)
        self.assertIsNone(fitted_rotation(vision, ["tacet", "keto"], battle))
        self.assertIsNone(
            fitted_rotation(vision, ["tacet"] * 2, replace(battle, slots=battle.slots[::-1]))
        )

    def test_demonstration_cannot_inject_a_gesture_or_navigation(self):
        raw = self.source("tacet")
        for op in ("field_interact", "wu_sustain", "gi_pair", "field_4"):
            with self.assertRaises(ValueError):
                bind_combat(
                    replace(raw, steps=(("FIGHT", 1, op, 0.15), *raw.steps[1:])),
                    raw.battle,
                    style="macro",
                )
