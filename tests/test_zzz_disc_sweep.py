"""Offline only. Reassembled archive frames exercise decisions, never real input."""

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.zzz import disc_sweep as sweep
from ext_intf import LaunchError
from ext_intf.frame_capture import Frame
from visual_processing.games.zzz_disc import parse_power

ROOT = Path(__file__).resolve().parents[1] / "traces" / "zzz"


class DiscGuards(TestCase):
    def test_insufficient_power_and_unknown_disc_do_not_start_another_run(self):
        with (
            patch.object(sweep, "installed", return_value="3.4.0"),
            patch.object(sweep, "InputController"),
            patch.object(sweep, "FrameCapture"),
            patch.object(sweep, "_Route") as routes,
        ):
            route = routes.return_value
            route.enter.return_value = (None, None, "STAGE", 59)
            calls = {
                "remaining": 300,
                "update": Mock(),
                "before_start": Mock(),
                "settled": Mock(),
            }
            args = (
                SimpleNamespace(game="zzz", monitor="secondary"),
                (10, 12, 1),
                ROOT,
                "3.4.0",
                Mock(),
            )
            result = sweep.run(*args, **calls)
            self.assertEqual((result["runs"], result["reason"]), (0, "low_power"))
            route.click.assert_not_called()
            route.fight.assert_not_called()
            calls["before_start"].assert_not_called()
            calls["settled"].assert_not_called()

            route.enter.return_value = (None, None, "STAGE", 223)
            route.wait.side_effect = [
                (None, None, "TEAM", 223),
                (None, None, "RESULT", 163),
                (None, None, "STAGE", 163),
            ]
            route.fight.return_value = {
                "items": [{"choice": "review", "verified": False}],
                "power_after": 163,
            }
            result = sweep.run(*args, **calls)
            self.assertEqual((result["runs"], result["reason"]), (1, "item_review"))
            route.fight.assert_called_once()
            calls["settled"].assert_called_once()
            self.assertEqual(route.click.call_args.args[1], "FINISH")

    def test_require_consistent_complete_counter(self):
        for power in (0, 9, 60, 223, 301, 999):
            self.assertEqual(parse_power(f"{power}/60" * 2), power)
        for text in (
            "223/60",
            "223/60222/60",
            "123/80" * 2,
            "023/60" * 2,
            "2?3/60" * 2,
        ):
            self.assertIsNone(parse_power(text))

    def test_only_one_paid_run_and_one_unit_regeneration(self):
        sweep.verify_power(223, 163, 60)
        sweep.verify_power(163, 104, 60)
        for pair in ((59, 0), (223, 223), (223, 103), (223, None), (163, 105)):
            with self.assertRaises(LaunchError):
                sweep.verify_power(*pair, 60)

    def test_unusable_budget_never_opens_capture_or_input(self):
        for remaining in (0, 59, 301, 60.5, True):
            with self.assertRaises(LaunchError) as caught:
                sweep.run(
                    None,
                    None,
                    None,
                    None,
                    Mock(),
                    remaining=remaining,
                    update=Mock(),
                    before_start=Mock(),
                    settled=Mock(),
                )
            self.assertEqual(caught.exception.code, "BUDGET")

    def test_unknown_power_stops_before_any_disc_action(self):
        route = object.__new__(sweep._Route)
        route.cam, route.ctrl, route.guard = Mock(), Mock(), Mock()
        route.profile, route.owner, route.model = (
            SimpleNamespace(game="zzz", monitor="secondary"),
            (10, 12, 1),
            Mock(),
        )
        route.folder, route.preceding, route.pages = ROOT, None, Mock()
        route.pages.read.return_value = None
        route.model.party.return_value = sweep.PATROL_TEAM
        route.model.cleared.return_value = True
        route.model.gold.side_effect = lambda _, i: i == 0
        route.click = Mock()
        win = SimpleNamespace(
            game="zzz",
            pid=10,
            hwnd=12,
            process_started=1,
            is_foreground=True,
            client_size=(1920, 1080),
            monitor="DISPLAY2",
            client_rect=(1920, 0, 3840, 1080),
            display_layout=(("DISPLAY2", False, (1920, 0, 3840, 1080)),),
            window_mode="fullscreen_like",
        )
        route.cam.read.side_effect = (Frame("a" * 32, i, win, i, i, i, None) for i in range(8))
        opened = Mock()
        with (
            patch.object(sweep.patrol, "installed", return_value="3.4.0"),
            patch.object(sweep.patrol, "Trace") as trace,
            self.assertRaises(LaunchError) as caught,
        ):
            trace.return_value.send.return_value = None
            route.fight(1, 223, opened, None)
        self.assertEqual(caught.exception.code, "UNVERIFIED_POWER")
        self.assertEqual(route.pages.read.call_count, 6)
        opened.assert_called_once()
        route.click.assert_called_once()
        route.model.detail.assert_not_called()
        self.assertEqual(trace.return_value.send.call_count, 1)
