"""Combat-only regressions. All controller calls here are simulated."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.combo_library import HUMAN, Combo
from apps.genshin.domain import Rotation
from tests.combo_fixtures import synthetic_rotations
from visual_processing.games.genshin_domain import selected_domain


class PartyDaily(TestCase):
    def test_practice_cli_passes_macro_and_domain(self):
        from contextlib import nullcontext
        from scripts import practice_domains
        from apps.domain_practice import practice_domain
        from apps.field_routine import Review

        argv = [
            "practice",
            "--execute",
            "--rounds",
            "3",
            "--steel-mode",
            "macro",
            "--genshin-domain",
            "artifact",
            "冬隙",
            "IV",
            "genshin",
        ]
        with (
            patch("sys.argv", argv),
            patch.object(practice_domains, "launch_lock", return_value=nullcontext()),
            patch.object(practice_domains, "run", return_value={"client": "NOT_RUNNING"}) as run,
        ):
            practice_domains.main()
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["steel_mode"], "macro")
        report = dict(
            steel_mode=kwargs["steel_mode"],
            practice_domain=kwargs["domain"],
            mode="practice",
            budget=0,
        )
        self.assertEqual(practice_domain(report), ("artifact", "冬隙", "IV"))
        for bad in (
            dict(mode="production"),
            dict(budget=20),
            dict(pending="resin"),
            dict(practice_domain=["invalid", "冬隙", "IV"]),
        ):
            with self.assertRaises(Review):
                practice_domain(dict(report, **bad))

    def test_low_before_start_is_not_a_death_or_a_debit(self):
        from apps.genshin.daily import Daily
        from apps.field_routine import Review

        report = dict(selection=dict(kind="artifact", stage="冬隙"), spent=0, defeat_retries=1)
        visits = []

        def step(node, expected, goal, **detail):
            visits.append(node)
            if node == "entry":
                return {"scene": "START"}
            if node == "combat":
                self.assertIn("LOW_HP", expected)
                return {"scene": "LOW_HP"}
            self.assertEqual(node, "revive")
            return {"scene": "HEALED"}

        with self.assertRaisesRegex(Review, "health_recheck_limit"):
            Daily(report, lambda: None).farm(step, 120)
        self.assertEqual(visits, ["entry", "combat", "revive"] * 2)
        self.assertEqual((report["spent"], report["defeat_retries"]), (0, 1))

    def test_early_swap_needs_low_pair_healthy_successor_and_receipt(self):
        synthetic_rotations(self)
        team = HUMAN["steel"]
        rot = Rotation(team.version, ("冬隙", "IV"), practice=True, macro=True)
        pair = [SimpleNamespace(pixels=None, captured_ns=t) for t in (100, 200)]
        with patch("apps.genshin.domain.current_party", return_value=team.slots):
            rot.observe(pair)
        rot.policy.cursor = 4
        model = Mock()
        model.slot.return_value = 2
        with patch("apps.genshin.domain.protect_rotation", side_effect=[False, True]) as guard:
            self.assertEqual(rot.propose(model, pair)[0], "gi_series")
            self.assertEqual(rot.propose(model, pair)[0], "field_4")
            self.assertEqual(rot.pending.reason, "protect_slot")
            self.assertEqual(rot.policy.cursor, 4)
            guard.assert_called_with(pair, 4)
        rot.sent(201)
        self.assertEqual(rot.policy.cursor, 6)
        model.slot.return_value = 4
        pair[1].captured_ns = 210
        self.assertEqual(rot.propose(model, pair)[0], "field_skill")

    def test_burst_extension_never_delays_known_scenes(self):
        from apps.genshin.live_daily import wait_for_combat_hud

        for scene in ("DOWN", "CLEAR", "PAUSED", "START", "FIGHT"):
            self.assertIsNone(wait_for_combat_hud(scene, 0, 10, 20))
        self.assertIsNone(wait_for_combat_hud("UNKNOWN", 4, 10, 0))
        self.assertIsNone(wait_for_combat_hud("UNKNOWN", 5, 20, 20))
        self.assertEqual(wait_for_combat_hud("UNKNOWN", 4, 10, 20), "BURST_TRANSITION")

    def test_roster_drives_rotation_even_with_no_local_entry(self):
        team = HUMAN["steel"]
        demo = Combo(
            "test",
            team,
            (
                ("FIGHT", 1, "field_skill", 0.1),
                ("FIGHT", 1, "field_2", 0.2),
                ("FIGHT", 2, "field_attack", 0.1),
            ),
            "test",
        )
        frames = [SimpleNamespace(pixels=None, captured_ns=i) for i in (1, 2)]
        model = Mock()
        model.slot.return_value = 1
        for route in (None, ("冬隙", "IV"), ("新关卡", "I"), ("断钢", "IV")):
            moves = Rotation(team.version, route)
            with (
                patch("apps.genshin.domain.current_party", return_value=team.slots),
                patch("apps.combo_library.demonstrated", return_value=demo),
            ):
                moves.observe(frames)
            self.assertEqual(moves.domain, route)
            self.assertEqual(moves.propose(model, frames)[0], "field_skill")
            moves.sent(3)
            frames[-1].captured_ns = 4
            self.assertEqual(moves.propose(model, frames)[0], "field_2")
            moves.sent(5)
            frames[-1].captured_ns = 10
            self.assertEqual(moves.propose(model, frames)[0], "field_attack")
            self.assertEqual(moves.pending.reason, "cover_swap")
            frames[-1].captured_ns = 2

    def test_mismatched_order_never_gets_slot_one_loop(self):
        team = HUMAN["steel"]
        moves = Rotation(team.version, None)
        pair = [SimpleNamespace(pixels=None)] * 2
        with patch("apps.genshin.domain.current_party", return_value=team.slots[::-1]):
            moves.observe(pair)
        self.assertIsNone(moves.combo)
        self.assertEqual(moves.next(1), (None, None))

    def test_sunday_scroll_and_ambiguous_highlight(self):
        import numpy as np
        from visual_processing.games.genshin_domain import highlighted_domain_row

        im = np.zeros((1080, 1920, 4), np.uint8)
        self.assertIsNone(highlighted_domain_row(im))
        im[928:1035, 52:891, :3] = (211, 226, 243)
        self.assertEqual(highlighted_domain_row(im), 928)
        im[473:583, 52:891, :3] = (211, 226, 243)
        self.assertIsNone(highlighted_domain_row(im))
        im[928:] = 0
        im[666:, 52:891, :3] = 221
        self.assertEqual(highlighted_domain_row(im), 473)

    def test_entry_label_cannot_authorize_another_kind(self):
        import numpy as np

        im = np.zeros((1080, 1920, 4), np.uint8)
        im[928:1035, 52:891, :3] = 225
        with patch("visual_processing.games.genshin_domain.for_image") as lines:
            for prefix, kind in (("精通", "talent"), ("祝圣", "artifact"), ("炼武", "weapon")):
                lines.return_value.line.return_value = prefix + "秘境：测试IV"
                for other in ("weapon", "talent", "artifact", None):
                    self.assertEqual(
                        selected_domain(im, other), ("测试", "IV") if other == kind else None
                    )
