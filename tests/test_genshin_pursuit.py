"""Offline Genshin approach, feedback and no-resin practice safeguards."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from apps.genshin.pursuit import Strike, assess
from apps.target_tracking import TargetTrackingController
from scripts.genshin_practice import can_pullback
from visual_processing.games.combat_targets import Sight
from visual_processing.games.genshin_targets import Gauge
from tests.test_target_tracking import pair


def view(*enemies):
    return Sight(bar=enemies[0].bar, enemies=enemies)


class PursuitTests(TestCase):
    def test_unrelated_flashes_do_not_reverse_search(self):
        tracker = TargetTrackingController("genshin", mid_fight=True)
        right = Sight(pointer=(1398, 729))
        turn = tracker.plan(right, right, 1_000_000_000, planned="gi_charge")
        tracker.sent(turn, 1_100_000_000)
        mismatched = (view(Gauge(701, 677, 33, 155, 11)), view(Gauge(180, 372, 42, 158, 12)))
        for t, sights in enumerate((mismatched, (Sight(), Sight())), 2):
            proposal = tracker.plan(*sights, t * 1_000_000_000, planned="gi_charge")
            self.assertEqual(proposal.reason, "reacquire")
            tracker.sent(proposal, t * 1_000_000_000 + 1)
        sweep = tracker.plan(Sight(), Sight(), 4_000_000_000, planned="gi_charge")
        self.assertEqual((sweep.reason, sweep.operation), ("scan", "field_right"))

    def test_seek_budget_starts_after_clear_and_is_bounded(self):
        from scripts.genshin_practice import idle_count

        self.assertEqual(idle_count(13, "combat", "seek", 100, 100, 0), 0)
        self.assertEqual(idle_count(0, "seek", "seek", 100, 5_900_000_000, 0), 0)
        self.assertEqual(idle_count(0, "seek", "seek", 100, 6_000_000_100, 0), 1)
        self.assertEqual(idle_count(13, "seek", "seek", 100, 6_000_000_100, 0), 14)
        self.assertEqual(idle_count(2, "seek", "seek", 100, 900, 1), 3)
        self.assertEqual(idle_count(2, "combat", "combat", None, 900, 0), 3)

    def test_slot_two_finishes_kicks_then_heals_without_losing_switch(self):
        import numpy as np
        from apps.genshin.domain import Rotation
        from apps.human_rotation import Feedback
        from apps.combo_library import STEEL_TEAM
        from visual_processing.games import genshin_domain as vp

        model = NS(slot=lambda _: 2)
        rotation = Rotation("test", practice=True, macro=True)
        rotation.combo = "genshin.party.l1"
        rotation.policy = Feedback(
            NS(
                steps=(("FIGHT", 2, "field_4", 0.2), ("FIGHT", 4, "gi_pair", 0.1)),
                battle=NS(slots=STEEL_TEAM),
            )
        )
        frame = NS(pixels=np.zeros((1080, 1920, 3), dtype=np.uint8), captured_ns=0)
        self.assertFalse(vp.sampler_open(frame.pixels))
        with (
            patch.object(vp, "health_ink", return_value=0.9) as bar,
            patch.object(vp, "sampler_open", return_value=True),
            patch.object(vp, "support_ready", return_value=True),
        ):
            bar.return_value = 0.32
            self.assertEqual(rotation.propose(model, (frame, frame))[0], "field_4")
            bar.return_value = 0.9
            for i, expected in enumerate(("gi_triple", "gi_triple", "field_burst", "field_4"), 1):
                frame.captured_ns = i * 1_000_000_000
                self.assertEqual(rotation.propose(model, (frame, frame))[0], expected)
                self.assertEqual(rotation.policy.cursor, 0)
                rotation.sent(frame.captured_ns + 1)
            self.assertEqual(rotation.policy.cursor, 1)
            self.assertEqual(rotation.extra_kicks, 0)

    def test_reacquire_before_burst_after_occlusion_and_limit_still_arrow(self):
        t = TargetTrackingController("genshin", mid_fight=True)
        empty = Sight()
        right = Sight(pointer=(1407, 719))
        for i in range(3):
            step = t.plan(right, right, (i + 1) * 1_000_000_000, planned="field_burst")
            self.assertEqual(step.operation, "field_right")
            t.sent(step, (i + 1) * 1_000_000_000 + 10)
        for frame in (right, empty):
            self.assertEqual(
                t.plan(frame, frame, 4_000_000_000, planned="field_burst").operation, "field_attack"
            )
        advanced = Sight(pointer=(1443, 648))
        self.assertEqual(
            t.plan(advanced, advanced, 5_000_000_000, planned="field_burst").operation,
            "field_right",
        )
        contact = view(Gauge(960, 155, 224, 248, 12))
        self.assertEqual(
            t.plan(contact, contact, 6_000_000_000, planned="field_burst").phase, "COMBO"
        )

    def test_scan_after_two_taps_then_use_tag_despite_prior_turns(self):
        from visual_processing.games.genshin_marks import Tag

        t = TargetTrackingController("genshin", mid_fight=True)
        t.recoveries = 8
        for i in range(2):
            d = t.plan(Sight(), Sight(), (i + 1) * 1_000_000_000, planned="gi_charge")
            self.assertEqual(d.operation, "field_attack")
            t.sent(d, (i + 1) * 1_000_000_000 + 10)
        d = t.plan(Sight(), Sight(), 3_000_000_000, planned="gi_charge")
        self.assertEqual(d.reason, "scan")
        t.sent(d, 3_000_000_010)
        flank = Sight(labels=(Tag(1528, 406, 27, 0.8),))
        d = t.plan(flank, flank, 4_000_000_000, planned="gi_charge")
        self.assertEqual(d.operation, "field_fine_right")
        t.sent(d, 4_000_000_010)
        far = Sight(labels=(Tag(1251, 349, 22, 0.82),))
        d = t.plan(far, far, 5_000_000_000, planned="gi_charge")
        self.assertEqual(d.operation, "field_walk")

    def test_visible_label_can_recover_direction_before_slot_is_read(self):
        from visual_processing.games.genshin_marks import Tag

        t = TargetTrackingController("genshin")
        far = Sight(labels=(Tag(870, 339, 22, 0.81),))
        flank = Sight(labels=(Tag(1640, 178, 27, 0.805),))

        def decide(a, b, blind=False):
            return t.plan(a, b, 2_000_000_000, planned="field_attack", steer_only=blind)

        self.assertEqual(decide(far, far).operation, "field_walk")
        self.assertIsNone(decide(far, far, True).operation)
        self.assertEqual(decide(flank, flank, True).operation, "field_fine_right")
        self.assertIsNone(decide(flank, far, True).operation)
        self.assertNotEqual(decide(Sight(), far).operation, "field_walk")

    def test_snow_translucent_digit_and_no_arbitrary_slot(self):
        import numpy as np
        from visual_processing.games.genshin_marks import slot_contrast

        im = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for y in (276, 366, 458, 549):
            im[y - 9 : y + 9, 1860:1884] = 255
            im[y - 5 : y + 5, 1869:1875] = 52
        self.assertIsNone(slot_contrast(im))
        im[449:467, 1860:1884] = 244
        im[453:463, 1869:1875] = 136
        self.assertEqual(slot_contrast(im), 3)

    def test_healthy_unpaid_practice_only(self):
        ok = dict(
            mode="practice",
            budget=0,
            payment_allowed=False,
            spent=0,
            track_tree=True,
            pullback=4,
            steel_mode="macro",
            practice_domain=["weapon", "断钢", "IV"],
        )
        args = (NS(slot=lambda im: 1), pair(), NS(combo=NS(battle=NS(opener=1))))
        with patch(
            "visual_processing.games.genshin_domain.active_hp", return_value=(88, 100)
        ) as hp:
            self.assertTrue(can_pullback(ok, *args))
            for k, v in dict(
                pending="pay",
                mode="daily",
                spent=40,
                budget=40,
                payment_allowed=True,
                pullback=6,
                track_tree=False,
                steel_mode="baseline",
            ).items():
                self.assertFalse(can_pullback({**ok, k: v}, *args))
            hp.return_value = (45, 100)
            self.assertFalse(can_pullback(ok, *args))

    def test_two_far_enemies_hold_skill_until_approach(self):
        t = TargetTrackingController("genshin")
        a, b = Gauge(800, 258, 109, 109, 6), Gauge(1110, 260, 110, 110, 6)
        v = view(a, b)
        op = t.plan(v, v, 1, planned="field_skill")
        self.assertEqual(op.operation, "field_walk")
        self.assertFalse(t.started)
        t.sent(op, 2)
        self.assertIsNone(t.plan(v, v, 600_000_000, planned="field_skill").operation)
        close = view(a, Gauge(1110, 180, 142, 156, 11))
        self.assertIsNone(t.plan(close, close, 700_000_000, planned="field_skill").operation)
        self.assertIsNone(t.plan(v, v, 800_000_000, planned="field_burst").operation)

    def test_demand_two_compatible_hp_losses(self):
        old = Gauge(960, 269, 108, 108, 6)
        hit = view(Gauge(970, 268, 85, 110, 6))
        attack = Strike(7, 1, "field_skill", (old,))
        self.assertEqual(assess(attack, (hit, hit), 2)["result"], "hp_drop")
        for after in [
            (view(old), hit),
            (hit, Sight()),
            (view(old, old), hit),
            (view(old), view(old)),
            (view(Gauge(965, 262, 83, 83, 6)),) * 2,
        ]:
            self.assertNotEqual(assess(attack, after, 2)["result"], "hp_drop")
        self.assertEqual(assess(attack, (hit, hit), 3_000_000_000)["result"], "unknown")

    def test_low_hp_is_still_protected_when_one_number_is_lost(self):
        import numpy as np
        from visual_processing.games.genshin_domain import protect_rotation
        import visual_processing.games.genshin_domain as vp

        frames = [NS(pixels=np.empty((1080, 1920, 3), dtype=np.uint8)) for _ in range(2)]
        with (
            patch.object(vp, "bench_percent", return_value=95),
            patch.object(vp, "health_ink", return_value=0.533),
            patch.object(vp, "active_hp", side_effect=[(10914, 19855), None, None, None]),
        ):
            self.assertTrue(protect_rotation(frames, 2))
            self.assertFalse(protect_rotation(frames, 2))
