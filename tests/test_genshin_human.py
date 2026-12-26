"""Offline checks for demonstration-derived rules. No controller or external provider."""

from unittest import TestCase
from unittest.mock import Mock


from apps.field_routine import Review
from apps.genshin.daily import plan_fields, resin_plan, reuse_selection
from apps.genshin.domain import Practice, Rotation
from scripts.genshin_practice import practice_click
from visual_processing.games.genshin_rewards import Cue, agree, guild_map


class Rules(TestCase):
    def test_objective(self):
        for name in ["炼武秘境：断钢", "炼武秘境「断钢」", "断钢"]:
            self.assertEqual(
                plan_fields("角色=甲（培养中），副本=" + name + "，周三开放"), ("甲", "断钢")
            )
        for name in ["炼武秘境", "断钢，副本=另一个"]:
            with self.assertRaises(Review):
                plan_fields("角色=甲，副本=" + name)
        old = {
            "game": "genshin",
            "account": "test",
            "mode": "production",
            "target": "甲",
            "target_verified": True,
            "version": "x",
            "day": "day",
            "recommendation": {"weapon": ["断钢"]},
            "spent": 0,
            "node": "combat",
            "selection": {"kind": "weapon", "reason": "角色=甲，副本=炼武秘境：断钢"},
        }
        base = {k: v for k, v in old.items() if k != "selection"}
        for change in (
            {"target": "乙"},
            {"target_verified": False},
            {"day": "tomorrow"},
            {"account": "other"},
            {"recommendation": {"weapon": []}},
        ):
            self.assertFalse(reuse_selection(old, {**base, **change}))
        self.assertFalse(reuse_selection(dict(old, pending="resin"), base))
        self.assertTrue(reuse_selection(old, base))
        self.assertEqual(base["selection"]["stage"], "断钢")
        self.assertEqual(resin_plan(120), [40, 40, 40])
        self.assertEqual(resin_plan(120, 63), [40, 20])
        self.assertEqual(resin_plan(19), [])

    def test_practice_never_uses_the_payment_row(self):
        p = Practice()
        self.assertIsNone(p.advance("UNKNOWN")[0])
        self.assertEqual(p.advance("START")[0], "field_interact")
        self.assertEqual(p.advance("FIGHT")[0], "rotate")
        payment = Cue("DOUBLE", (1200, 480, 1270, 515), 200)
        self.assertEqual(p.advance("CLEAR", payment), ("escape", None))
        self.assertEqual(p.advance("CLEAR"), ("escape", None))
        with self.assertRaises(Review):
            p.advance("CLEAR", payment)
        for phase in ("level", "team", "load", "combat", "seek", "leave", "confirm", "return"):
            self.assertFalse(practice_click(payment, phase, payment.box))
            self.assertFalse(practice_click(Cue("LOCKED_ONLY"), phase, None))
        exit_cue = Cue("UNCLAIMED_EXIT", (1153, 743, 1209, 769))
        self.assertIsNone(agree(payment, exit_cue))
        self.assertTrue(practice_click(exit_cue, p.phase, exit_cue.box))
        self.assertEqual(p.advance("UNKNOWN", exit_cue), ("click_element", exit_cue.box))
        self.assertIsNone(p.advance("UNKNOWN", exit_cue)[0])
        p.advance("WORLD")
        self.assertEqual(p.phase, "done")

    def test_interrupted_is_not_complete(self):
        for scene in ("DOWN", "PAUSED", "LOOT"):
            with self.assertRaises(Review):
                Practice().advance(scene)
        moves = Rotation("unknown")
        # Unknown rosters must not be forced back to a single character.
        self.assertEqual(moves.next(3), (None, None))

    def test_city_does_not_select_a_route(self):
        lines = Mock()
        lines.read.return_value = "冒险家协会"
        for city in ("璃月港", "蒙德城", "枫丹廷"):
            lines.line.return_value = "传送至" + city
            self.assertEqual(guild_map(lines).kind, "GUILD_MAP")
        lines.read.return_value = "探索派遣"
        self.assertIsNone(guild_map(lines))
        lines.read.return_value = "冒险家协会"
        lines.line.return_value = "解锁珍珠纪行"
        self.assertIsNone(guild_map(lines))
