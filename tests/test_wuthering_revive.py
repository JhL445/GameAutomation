"""Offline regression for the split between failure, revival, and paid settlement."""

from pathlib import Path
from itertools import count
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.field_progress import ChallengeProgress
from apps.wuthering import agent, revive
from ext_intf import LaunchError
from tests.test_field_progress import record
from tests.test_menu_ocr import Lines
from visual_processing.games.wuthering_menu import revival


class RevivalTests(TestCase):
    def test_specific_prompt_is_not_an_ordinary_confirmation(self):
        self.assertFalse(revival(Lines({"revive.use": "确认"})))
        self.assertFalse(revival(Lines({"revive.title": "选择复苏物品"})))
        self.assertTrue(revival(Lines({"revive.title": "选择复苏物品", "revive.use": "确认"})))

    def test_verify_in_world_requires_actual_second_third_and_first_slot(self):
        model = Mock()
        model.match.return_value = True
        model.slot.side_effect = [1, 1, 2, 3, 1]

        def verify(index):
            return revive.verify_slots(model, None, index)

        self.assertEqual(verify(0)[1], "field_2")
        self.assertIsNone(verify(1))
        self.assertEqual(verify(1)[1], "field_3")
        self.assertEqual(verify(2)[1], "field_1")
        self.assertEqual(verify(3), ("WORLD", None, 1))
        model.match.return_value = False
        self.assertIsNone(verify(3))

    def test_checkpoint_detour_stays_on_the_same_unpaid_challenge(self):
        checkpoints = []
        progress = ChallengeProgress(Path("offline"), checkpoints.append)
        for n, scene in enumerate(
            [
                "TEAM",
                "START",
                "FIGHT",
                "PARTY_RESTORED",
                "TEAM",
                "START",
                "FIGHT",
                "CLEAR",
                "IN_RANGE",
                "REWARD",
                "SINGLE",
            ]
        ):
            record(progress, str(n), scene)
            progress.pair(scene)
        self.assertEqual(checkpoints[3]["phase"], "restored")
        self.assertEqual(checkpoints[-1]["phase"], "payment")
        record(progress, "bad", "PARTY_RESTORED")
        with self.assertRaises(ValueError):
            progress.pair("PARTY_RESTORED")

    def trial(self, *, second_error=False, recovered_balance=124):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        combo = Mock(id="wuthering.ash.vi.main.400")
        model = Mock()
        model.match.return_value = True
        self.routes = []

        def route(*args, **kw):
            name = args[4].name
            self.routes.append(name)
            if name == "budget":
                kw["decide"](None, 0)
            if kw.get("combat"):
                return combo
            return Mock()

        down = LaunchError("REVIVE_REQUIRED", "复苏")
        # Import field_single before replacing traverse so its module-level
        # reference cannot retain this mock in a later daily test.
        with (
            patch("apps.field_single.tab_balance", return_value=recovered_balance),
            patch("apps.field_route.traverse", side_effect=route),
            patch(
                "apps.field.play", side_effect=[down, down if second_error else {"verified": True}]
            ) as play,
            patch("apps.wuthering.revive.restore") as restore,
            patch("apps.wuthering.agent.collect", return_value=124) as collect,
        ):
            self.play, self.collect, self.restore = play, collect, restore
            return agent.trial(Mock(), (), model, Path(folder.name) / "trial", expected_balance=124)

    def test_restore_before_reentry_then_only_one_reward(self):
        self.assertTrue(self.trial()["rewards"])
        self.assertEqual(self.routes, ["pre", "entry", "target", "budget", "entry", "after"])
        self.restore.assert_called_once()
        self.collect.assert_called_once()
        self.assertEqual(self.play.call_count, 2)

    def test_exit_then_nexus_never_confirms_revive_item(self):
        # Synthetic sequence after the one archived picker. No real agent or game.
        profile = SimpleNamespace(game="wuthering", monitor=1)
        window = SimpleNamespace(
            game=profile.game,
            is_foreground=True,
            is_minimized=False,
            pid=1,
            hwnd=2,
            process_started=3,
            window_mode="fullscreen_like",
        )
        ids = count(1)

        def frame():
            i = next(ids)
            return SimpleNamespace(
                frame_id=i,
                captured_ns=i * 250_000_000,
                session_id="mock",
                origin="WGC",
                input_ready=True,
                pixels=None,
                window=window,
            )

        supervisor = Mock(game=profile.game)
        phases = []

        def review(node):
            phases.append(node)
            w = Mock()
            w.gate.result = {"choice": "rejoin" if len(phases) == 3 else "control"}
            w.gate.delegation.audit = {"operation": "click_element"}
            return w

        supervisor.window.side_effect = review
        scenes = ["REVIVE_PROMPT", "FIGHT", "UNKNOWN", "WORLD", "UNKNOWN", "WORLD"]
        with (
            patch.object(revive, "FrameCapture") as cam,
            patch.object(revive, "InputController"),
            patch.object(revive, "Trace") as trace,
            patch.object(revive, "validate_after"),
            patch.object(revive, "target_matches", return_value=True),
            patch.object(revive, "model_view", return_value=True),
            patch.object(revive.time, "sleep"),
            patch.object(revive, "observe", side_effect=[s for s in scenes for _ in range(2)]),
        ):
            cam.return_value.__enter__.return_value.read.side_effect = frame
            revive._guide(profile, (1, 2, 3), Mock(), Path("offline"), supervisor, None, None)
        self.assertEqual(phases, ["C4.leave", "C4.revive", "C4.revive"])
        self.assertEqual(
            [c.args[1].operation for c in trace.return_value.send.call_args_list],
            ["escape", "escape", "field_map"],
        )

    def test_changed_balance_or_second_defeat_does_not_claim_or_loop(self):
        for options, code in [
            ({"second_error": True}, "REVIVE_REQUIRED"),
            ({"recovered_balance": 84}, "BALANCE_CHANGED"),
        ]:
            with self.assertRaises(LaunchError) as caught:
                self.trial(**options)
            self.assertEqual(caught.exception.code, code)
            self.restore.assert_called_once()
            self.collect.assert_not_called()
            self.assertLessEqual(self.play.call_count, 2)
