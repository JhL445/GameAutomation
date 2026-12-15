from unittest import TestCase
from unittest.mock import Mock, patch

from apps.genshin import agent as gen
from apps.wuthering import agent as wu
from scripts import run_field


class Guards(TestCase):
    def test_spending_requires_explicit_opt_in(self):
        for game in ("genshin", "wuthering"):
            for args in (
                [],
                ["--execute"],
                ["--execute", "--claim-cost", "80"],
                ["--claim-cost", "40"],
            ):
                with (
                    patch("sys.argv", ["run", game, "rehearsal", *args]),
                    patch("sys.stderr"),
                    patch.object(run_field, "run") as run,
                ):
                    with self.assertRaises(SystemExit):
                        run_field.main()
                    run.assert_not_called()

    def test_direct_call_rejects_wrong_budget_before_capture(self):
        for task, cost in (("rehearsal", None), ("rehearsal", 80), ("combat", 40), ("typo", None)):
            with self.assertRaises(ValueError):
                run_field.run("genshin", task, claim_cost=cost)

    def test_counter_requires_agreement(self):
        from unittest.mock import AsyncMock

        from visual_processing.games.resource import Counter

        reader = Counter.__new__(Counter)
        reader.ocr = Mock()
        for results, expected in (
            (("40", "", "40"), 40),
            (("40", "40", "80"), None),
            (("40", "", "x40"), None),
        ):
            reader.ocr.read = AsyncMock(side_effect=[[Mock(text=n)] for n in results])
            with patch("visual_processing.games.resource.patch"):
                self.assertEqual(reader.read(None, (0, 0, 1, 1), r"([0-9]+)"), expected)

    def test_balance_and_no_other_currency(self):
        for agent, method in ((gen, "resin"), (wu, "payment")):
            m = agent.MODEL.__new__(agent.MODEL)
            counter = Mock()
            m.match = Mock(return_value=True)
            for n in (0, 39, None, 40, 120, 300):
                counter.read.side_effect = [n, 40]
                self.assertEqual(getattr(m, method)(None, counter), n if n in (40, 120) else None)
            m.match.return_value = False
            counter.read.side_effect = [120, 40]
            self.assertIsNone(getattr(m, method)(None, counter))

    def test_no_walking_during_combat(self):
        m = Mock()
        m.after_clear.return_value = False
        m.read.return_value = ("FIGHT", 1)
        m.chest.return_value = None
        self.assertIsNone(gen.steer(m, None, 0))
        self.assertIsNone(wu.steer(m, None, 0))
