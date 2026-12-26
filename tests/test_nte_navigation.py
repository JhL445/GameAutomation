"""Synthetic frame sequences for the NTE session. No desktop or input required."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from apps.nte.agent import Routine
from apps.nte.session import Session
from apps.nte.strategy import DOVE, TARGET, Plan
from ext_intf import LaunchError


class Navigation(TestCase):
    def stream(self, names):
        w = SimpleNamespace(
            pid=1,
            hwnd=2,
            process_started=3,
            monitor="side",
            display_key="layout",
            game="nte",
            client_size=(1920, 1080),
            window_mode="fullscreen_like",
            is_foreground=True,
        )
        camera, vision, ctrl = Mock(), Mock(), Mock()
        camera.read.side_effect = [
            SimpleNamespace(
                session_id="session",
                frame_id=i,
                captured_ns=i * 250_000_000,
                input_ready=True,
                origin="WGC",
                window=w,
                pixels=i,
            )
            for i in range(len(names))
        ]
        vision.read.side_effect = names
        return Session(camera, ctrl, vision, (1, 2, 3, "side", "layout"))

    def test_wait_out_occlusion_and_rotation(self):
        s = self.stream(["VICTORY"] * 5)
        s.vision.marker.side_effect = [
            (100, 270),
            None,
            (190, 270),
            (450, 270),
            (455, 271),
        ]
        self.assertEqual(s.observe(), "VICTORY")
        self.assertEqual([f.frame_id for f in s.pair], [3, 4])
        s.controller.perform.assert_not_called()

    def test_prompt_wins_over_missing_marker(self):
        s = self.stream(["VICTORY", "LOOT", "LOOT"])
        s.vision.marker.return_value = None
        self.assertEqual(s.observe(), "LOOT")
        s.controller.perform.assert_not_called()

    def test_switch_animation_and_loading(self):
        for option, method in (
            ({"active": 1}, "active_slot"),
            ({"opening": True}, "fresh"),
        ):
            s = self.stream(["FIGHT"] * 4)
            getattr(s.vision, method).side_effect = [True, False, True, True]
            self.assertEqual(s.observe(**option), "FIGHT")
            self.assertEqual([f.frame_id for f in s.pair], [2, 3])

    def test_single_run_and_claim(self):
        port = Mock()
        port.balance.side_effect = [41, 1]
        port.perform.side_effect = ["FIGHT", "DOVE40", "WORLD"]
        port.battle.return_value = "PAY"
        data = {}
        plan = Plan("local", "2026-12-16", TARGET, *DOVE, "experiment")
        route = Routine(port, data.update, plan=plan)
        self.assertEqual(route.challenge("DOVE", costs=(40,)), "WORLD")
        self.assertEqual(
            [x.args[0].name for x in port.perform.call_args_list],
            ["enter", "claim_40", "leave"],
        )
        self.assertEqual((data["spent"], data["pending"]), (40, None))
        with self.assertRaises(LaunchError):
            route.challenge("DOVE", costs=(80,))
        port.battle.assert_called_once_with(*DOVE)
