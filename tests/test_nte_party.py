"""Offline gallery regressions. No account, controller, or Channels calls."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.nte.city import check_party
from apps.nte.gallery import Gallery
from ext_intf import LaunchError
from visual_processing.games.nte_city import party_health


def hud(second="full"):
    im = np.zeros((1080, 1920, 3), np.uint8)
    im[1012:1017, 819:905] = 255
    for y in (250, 382, 514, 646):
        if y != 382 or second == "full":
            im[y : y + 45, 1750:1840] = 241
        elif second == "low":
            im[y : y + 14, 1752:1769] = (16, 8, 215)
    return im


def frames(im, start=10):
    return [
        SimpleNamespace(pixels=im, session_id="trial", frame_id=n, captured_ns=n * 250_000_000)
        for n in (start, start + 1)
    ]


class PartyTests(TestCase):
    def test_landing_rechecks_one_faded_pair_but_never_delays_red(self):
        from tests.test_nte_navigation import Navigation

        for statuses, accepted in ((["unknown", "ok"], 3), (["unknown"] * 2, 3), (["low"], 1)):
            s = Navigation().stream(["WORLD"] * 4)
            s.intent = "confirm_practice_exit"
            s.guard = Mock()
            with patch(
                "visual_processing.games.nte_city.party_health",
                side_effect=[dict(status=x) for x in statuses],
            ):
                self.assertEqual(s.observe(5, expected=("WORLD", "DOOR")), "WORLD")
            self.assertEqual(s.pair[-1].frame_id, accepted)
            s.controller.perform.assert_not_called()

    def test_bench_counted_but_dark_screen_and_single_flash_do_not_prove_low(self):
        for kind in ("low", "empty"):
            hp = party_health(frames(hud(kind)))
            self.assertEqual((hp["active"], hp["slots"][1], hp["status"]), ("ok", kind, "low"))
        self.assertEqual(party_health(frames(np.zeros_like(hud())))["status"], "unknown")
        self.assertEqual(party_health(frames(np.full_like(hud(), 255)))["status"], "unknown")
        f = frames(hud("low"))
        f[-1].pixels = hud()
        self.assertEqual(party_health(f)["status"], "unknown")
        f[-1].session_id = "other"
        self.assertEqual(party_health(f)["slots"], [])

    def test_free_recovery_needs_a_new_full_party_pair_in_the_world(self):
        port = Mock()
        port.s.state = {}
        for n, status, expected in ((12, "low", False), (10, "full", False), (12, "full", True)):
            port.s.pair = frames(hud("low"))

            def visit():
                port.s.pair = frames(hud(status), n)
                return "WORLD"

            port.s.restore_party.side_effect = visit
            if expected:
                self.assertEqual(check_party(port, "DOOR"), "WORLD")
            else:
                with self.assertRaises(LaunchError):
                    check_party(port, "WORLD")
        port.s.state["pending"] = "claim_80"
        with self.assertRaises(LaunchError):
            check_party(port, "WORLD")
        self.assertEqual(port.s.restore_party.call_count, 3)
        port.s.submit.assert_not_called()

    def test_reopen_preserves_budget_and_checks_difficulty(self):
        for vi, balance in ((False, 120), (True, 40), (True, 121)):
            port = Mock()
            state = dict(
                spent=80,
                costs=[80, 80, 40],
                balance=120,
                ledger=[dict(cost=80, after=120, screening={"items": []})],
                party_hp=dict(status="full"),
                target=dict(name="target"),
                restored_batch=1,
            )
            port.s.state = state
            port.consensus.return_value = vi
            port.balance.return_value = balance
            run = Gallery(port, state.update)
            run.flow.current = "heal"
            with patch("apps.nte.city.locate_gallery", return_value="GALLERY"):
                if vi and balance == 121:
                    run.restore_before_repeat("GALLERY")
                    self.assertEqual(run.flow.current, "entry")
                    self.assertEqual(state["balance"], 121)
                else:
                    with self.assertRaises(LaunchError):
                        run.restore_before_repeat("GALLERY")
            self.assertEqual((state["spent"], len(state["ledger"])), (80, 1))
            port.s.submit.assert_not_called()

    def test_external_world_label_cannot_bypass_red_slot(self):
        from apps.nte.evidence import FailureWindow
        from tests.test_nte_patch import Navigation
        from tests.test_observation import sample

        s = Navigation().bind(dict(choice="rejoin", scene="WORLD", reason="已返回世界"), hud("low"))
        s.restoring = True
        s.intent = "restore_party"
        s.state["node"] = "heal"
        s.camera.read.side_effect = [
            sample(i, game="nte", pixels=hud("low" if i < 238 else "full")) for i in range(236, 240)
        ]
        expected = ("WORLD", "DOOR")
        evidence = FailureWindow(s, expected)
        self.assertEqual(s._observe(5, expected, None, False, evidence), "WORLD")
        self.assertEqual(evidence.reason, "party_not_restored")
        self.assertEqual([f.frame_id for f in s.pair], [238, 239])
        s.controller.perform.assert_not_called()

    def test_brake_on_fading_prompt_is_not_an_interaction(self):
        from tests.test_nte_navigation import Navigation

        s = Navigation().stream(["VICTORY", "VICTORY", "LOOT", "LOOT"])
        s.state.update(gallery_step="arena")
        s.vision.marker.return_value = (480, 305)
        with patch("visual_processing.games.human_cues.souvenir_label", side_effect=[False, True]):
            self.assertEqual(s.observe(), "LOOT")
        self.assertEqual([f.frame_id for f in s.pair], [2, 3])
        s.controller.perform.assert_not_called()
