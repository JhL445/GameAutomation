"""Live adapter tests with mocked traversal, plus optional offline WGC samples."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps import field_single as single
from apps.field_policy import GAMES
from ext_intf import LaunchError


class SingleChallenge(TestCase):
    def test_wuthering_balance_requires_full_counter_and_valid_range(self):
        import numpy as np

        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        model = Mock(game="wuthering")
        model.match.return_value = True
        counter = Mock()
        counter.read.side_effect = [None, 240]
        self.assertEqual(single.tab_balance(model, frame, counter), 240)
        self.assertEqual(
            counter.read.call_args_list[0].args[1], counter.read.call_args_list[1].args[1]
        )
        counter.read.side_effect = [None, 241]
        self.assertIsNone(single.tab_balance(model, frame, counter))
        frame[50:70, 1310:1350] = 255
        counter.read.side_effect = [None, 240]
        self.assertIsNone(single.tab_balance(model, frame, counter))
        model.match.return_value = False
        counter.read.reset_mock()
        self.assertIsNone(single.tab_balance(model, frame, counter))
        counter.read.assert_not_called()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.owner = (1, 2, 3.0)
        mock_traverse = patch.object(single, "traverse")
        self.walk = mock_traverse.start()
        self.addCleanup(mock_traverse.stop)
        self.walk.return_value.pixels = "pixels"

    def inputs(self, game):
        profile = SimpleNamespace(game=game)
        model = Mock(game=game, version=GAMES[game].VERSION)
        model.daily.return_value = {"game": game, "complete": None}
        return profile, self.owner, model, self.folder / game

    @patch.object(single, "tab_balance", return_value=240)
    def test_target_and_waveplates_must_stabilize_together(self, counter):
        args = self.inputs("wuthering")
        old = dict(name="旧", source="training_target")
        new = dict(name="新", source="training_target")
        args[2].target.side_effect = [old, new, new]
        seen = []

        def walk(*args, decide, **kwargs):
            a, b, c = [decide(i, 1) for i in range(3)]
            self.assertNotEqual(a, b)
            self.assertEqual(b, c)
            self.assertEqual(c[2:], (240, new))
            self.assertFalse(seen)

        self.walk.side_effect = walk
        self.assertEqual(single.read_balance(*args, on_training=seen.append), 240)
        self.assertEqual(seen, [new])

    def test_reject_unreviewed_cost_version_balance_or_stage_before_io(self):
        for game, rules in GAMES.items():
            args = self.inputs(game)
            for stage, balance, cost in (
                (rules.FARM, 120, 40),
                (rules.DEFAULT, 120, 80),
                (rules.DEFAULT, 120, 40.0),
                (rules.DEFAULT, 39, 40),
                (rules.DEFAULT, 241, 40),
                (rules.DEFAULT, None, 40),
            ):
                with self.assertRaises(LaunchError):
                    single.run_one(*args, stage=stage, balance=balance, cost=cost)
            args[2].version = "unknown"
            with self.assertRaises(LaunchError):
                single.run_one(*args, stage=rules.DEFAULT, balance=120)
        self.walk.assert_not_called()

    def test_reject_already_complete(self):
        for game, rules in GAMES.items():
            args = self.inputs(game)
            args[2].daily.return_value["complete"] = True
            with patch.object(single.ROUTES[game][0], "trial") as trial:
                with self.assertRaises(LaunchError) as caught:
                    single.run_one(*args, stage=rules.DEFAULT, balance=120)
                self.assertEqual(caught.exception.code, "DAILY_COMPLETE")
                trial.assert_not_called()

    def test_balance_navigation_and_zero(self):
        for game in GAMES:
            agent = single.ROUTES[game][0]
            args = self.inputs(game)
            args[2].match.return_value = True

            def walk(*unused, decide, agent=agent):
                self.assertEqual(decide("daily", 0)[1], agent.TARGET[1][1])
                self.assertEqual(decide("tab", 1), ("BALANCE", agent.DAILY[1][1], 0))
                self.assertIsNone(decide("daily", 2)[1])

            self.walk.side_effect = walk
            with (
                patch.object(single, "Counter"),
                patch.object(single, "tab_balance", return_value=0),
            ):
                self.assertEqual(single.read_balance(*args), 0)

    def test_payment_guard_is_inside_claim_before_the_click(self):
        def walk(*args, decide):
            if args[4].name == "claim":
                return decide("payment", 1)

        for game, (agent, *_) in single.ROUTES.items():
            args = self.inputs(game)
            args[2].resin.return_value = args[2].payment.return_value = 121
            with (
                patch("apps.field_route.traverse", side_effect=walk),
                patch("visual_processing.games.resource.Counter"),
                self.assertRaises(LaunchError) as caught,
            ):
                agent.collect(*args, expected_balance=120)
            self.assertEqual(caught.exception.code, "BALANCE_CHANGED")

    def test_recheck_context_just_before_payment(self):
        def walk(*args, decide):
            if args[4].name == "claim":
                return decide("payment", 1)

        for game, (agent, *_) in single.ROUTES.items():
            args = self.inputs(game)
            args[2].resin.return_value = args[2].payment.return_value = 120
            guard = Mock(side_effect=LaunchError("NEW_DAY", "crossed reset"))
            with (
                patch("apps.field_route.traverse", side_effect=walk),
                patch("visual_processing.games.resource.Counter"),
                self.assertRaises(LaunchError) as caught,
            ):
                agent.collect(*args, expected_balance=120, guard=guard)
            self.assertEqual(caught.exception.code, "NEW_DAY")
            guard.assert_called_once()

    def test_require_verified_reward_and_balance_change_once(self):
        for game, rules in GAMES.items():
            agent, _, currency, _ = single.ROUTES[game]
            for rewards, after in ((False, 80), (True, 81), (True, 80)):
                p, owner, model, folder = self.inputs(game)
                folder = folder / f"{rewards}-{after}"
                kwargs = {"stage": rules.DEFAULT, "balance": 120}
                with (
                    patch.object(single, "read_balance", return_value=after) as read,
                    patch.object(
                        agent, "trial", return_value={"rewards": rewards, "cost": 40}
                    ) as trial,
                ):
                    if rewards and after == 80:
                        result = single.run_one(p, owner, model, folder, **kwargs)
                        self.assertTrue(result["settled"])
                        self.assertEqual(result["currency"], currency)
                        self.assertEqual(result["balance_after"], 80)
                    else:
                        with self.assertRaises(LaunchError):
                            single.run_one(p, owner, model, folder, **kwargs)
                    self.assertEqual(read.call_count, int(rewards))
                    with self.assertRaises(LaunchError) as caught:
                        single.run_one(p, owner, model, folder, **kwargs)
                    self.assertEqual(caught.exception.code, "PENDING")
                    trial.assert_called_once_with(
                        p,
                        owner,
                        model,
                        folder / "one",
                        expected_balance=120,
                        guard=None,
                    )
