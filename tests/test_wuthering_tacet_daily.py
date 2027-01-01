"""Exercise the real daily adapter with synthetic observations and no device I/O."""

from contextlib import redirect_stdout
from io import StringIO
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.combo_library import HUMAN
from apps.field_live import LivePort
from apps.field_progress import ChallengeProgress
from apps.field_routine import Challenge, Review
from apps.wuthering import nodes, strategy
from apps.wuthering.tacet_daily import Ticket
from ext_intf import LaunchError
from scripts.field_daily import scenario


class TrialDenial(TestCase):
    def test_only_explicit_refusal(self):
        from visual_processing.games.wuthering_tacet import trial_block

        with patch("visual_processing.games.wuthering_tacet.for_image") as reader:
            for text, expected in (
                ("角色试用状态无法进入声之领域", True),
                ("角色试用状态下无法进入声之领域", True),
                ("试用", False),
                ("无法进入", False),
                ("", False),
            ):
                reader.return_value.read.return_value = text
                self.assertEqual(trial_block(NS(shape=(1080, 1920, 3))), expected)

    def test_claim_or_missing_evidence_is_not_a_denial(self):
        from apps.wuthering.trial_lock import denied_before_entry

        row = dict(
            game="wuthering",
            mode="production",
            day="2026-12-27",
            stop="UNVERIFIED",
            run_id="a" * 32,
            pending="challenge",
            spent=0,
            events=[dict(action="challenge")],
            failure={"phase": "entry"},
        )
        for change in ({}, {"spent": 60}, {"pending": "claim"}, {"stop": "running"}):
            self.assertFalse(
                denied_before_entry({**row, **change}, row["run_id"], "2026-12-28", Path("."))
            )


class TacetDaily(TestCase):
    def setUp(self):
        ctx, rows = scenario("wuthering", "tacet_180")
        self.before = next(r["view"] for r in rows if r["ack"] == "open_daily")
        self.enterContext(redirect_stdout(StringIO()))
        port = self.port = LivePort.__new__(LivePort)
        port.folder = Path(self.enterContext(TemporaryDirectory()))
        port.game, port.owner, port.serial = "wuthering", (1, 2, 3), 0
        port.profile = NS(game=port.game, monitor="offline")
        port.assume_points, port.farm = True, False
        port.start, port.guard = Mock(return_value=self.before), Mock()
        port.model = Mock(game=port.game, version=ctx["version"])
        port.model.daily.return_value = self.before
        port.model.match.return_value = True
        port.supervisor = Mock(game=port.game, context={})
        port.supervisor.window.return_value.interruption.observe.return_value = None
        self.actions, self.checked = [], []
        self.paid_from, self.after = 240, 120
        window = NS(
            game=port.game,
            pid=1,
            hwnd=2,
            process_started=3,
            is_foreground=True,
            window_mode="fullscreen_like",
        )
        ticks = count(1)

        def frame():
            n = next(ticks)
            if n > 180:
                raise AssertionError("observation loop")
            return NS(
                session_id="run",
                frame_id=n,
                captured_ns=n * 500_000_000,
                window=window,
                pixels=None,
                input_ready=True,
            )

        def segment(folder, *args, **kwargs):
            def send(ctrl, cmd, scene):
                self.actions.append(scene)
                return NS(completed_ns=0, action="fixture")

            return Mock(directory=folder, send=send)

        def combat(*args, progress, **kwargs):
            for scene in ("FIGHT", "CLEAR"):
                progress.segment(NS(directory=args[4] / scene), scene)
                progress.frame(frame())
                progress.frame(frame())
                progress.pair(scene)
            return True

        def stub(target, **kwargs):
            return self.enterContext(patch(target, **kwargs))

        for key in (
            "InputController",
            "Command",
            "validate_after",
            "target_matches",
            "model_view",
            "emit",
            "time.sleep",
        ):
            stub("apps.field_route." + key)
        stub(
            "apps.field_route.FrameCapture"
        ).return_value.__enter__.return_value.read.side_effect = frame
        stub("apps.field_route.Trace", side_effect=segment)
        stub("visual_processing.games.menu_ocr.interruption", return_value=None)
        stub("apps.wuthering.strategy.live_routes", return_value={strategy.FARM: 60})
        stub("apps.wuthering.reflex.rescue", side_effect=combat)
        stub(
            "apps.wuthering.tacet_daily.demonstrated",
            return_value=NS(battle=HUMAN["tacet"], id="demo"),
        )
        self.guide = stub("apps.field_single.tab_balance")
        vp = stub("apps.wuthering.tacet_daily.vp")
        vp.direct_button.return_value = (1730, 576)
        vp.offer.side_effect = lambda *_: self.paid_from
        # The old result stays on screen until the re-challenge click.
        vp.result.side_effect = lambda _, im, multiplier: (
            self.paid_from
            if self.checked and self.checked[-1]["phase"] == "settled"
            else self.after
        )

    def attempt(self, n, previous=None, unit=60, stage=strategy.FARM):
        progress = ChallengeProgress(self.port.folder, self.checked.append)
        gap = 60 if previous else 180
        plan = Challenge(stage, unit, n, gap, gap, previous)
        result = self.port.perform(
            "challenge", self.before, plan, self.paid_from, progress=progress
        )
        progress.reconcile()
        return result

    def test_other_field_reuses_combat_and_keeps_same_stage_on_repeat(self):
        stage = "烬心域无音区"
        self.port.tacet_rows = [dict(stage=stage, action="直接挑战")]
        self.guide.side_effect = [240, 240, 60, 60]
        first = self.attempt(2, stage=stage)
        self.assertEqual(first["stage"], stage)
        self.assertEqual(self.port._repeat[-1].stage, stage)
        self.paid_from, self.after = 120, 60
        second = self.attempt(1, 2, stage=stage)
        self.assertEqual(second["stage"], stage)
        self.assertEqual(self.actions.count("TACET"), 1)
        self.assertEqual(self.actions.count("RECHALLENGE"), 1)
        self.assertEqual(self.actions.count("SINGLE"), 1)
        self.assertEqual(self.actions.count("DOUBLE"), 1)

    def test_tacet_names_and_web_routes_alone_are_not_entry_proof(self):
        stage = "测试无音区"
        for rows in (
            [],
            [dict(stage=stage, action="前往")],
            [dict(stage=stage, action="直接挑战")] * 2,
        ):
            self.port.tacet_rows = rows
            with self.assertRaises(Review):
                self.attempt(1, stage=stage)
        self.assertFalse(self.actions)

    def test_old_ticket_cannot_cross_fields(self):
        stage = "烬心域无音区"
        self.port.tacet_rows = [dict(stage=stage, action="直接挑战")]
        self.paid_from = 120
        self.port._repeat = (self.port.owner, stage, 120, 2, Ticket(self.port.owner, 240, 2, 120))
        with self.assertRaises(LaunchError):
            self.attempt(1, 2, stage=stage)
        self.assertFalse(self.actions)

    def test_paid_chain_does_not_reopen_guide_until_done(self):
        self.guide.side_effect = [240, 240, 60, 60]
        first = self.attempt(2)
        self.assertTrue(first["at_settlement"])
        self.assertEqual(first["balance_after"], 120)
        self.assertEqual(self.actions, ["DAILY", "TACET_TAB", "TACET", "TEAM", "REWARD", "DOUBLE"])
        self.paid_from, self.after = 120, 60
        second = self.attempt(1, 2)
        self.assertEqual(self.actions[6:10], ["RECHALLENGE", "REWARD", "SINGLE", "SETTLED"])
        self.assertTrue(second["read_daily"])
        self.assertEqual(second["balance_after"], 60)
        self.assertEqual(
            [row["scene"] for row in self.checked if row["phase"] == "payment"],
            ["DOUBLE", "SINGLE"],
        )
        self.assertTrue(all("previous_frame_id" in row for row in self.checked))
        with self.assertRaises(Review):
            self.attempt(1, 2)
        self.assertEqual(self.actions.count("RECHALLENGE"), 1)

    def test_low_waveplates_exit_and_reconcile(self):
        self.paid_from, self.after = 178, 58
        self.guide.side_effect = [178, 178, 58, 58]
        result = self.attempt(2)
        self.assertEqual(result["balance_after"], 58)
        self.assertNotIn("RECHALLENGE", self.actions)
        self.assertIn("SETTLED", self.actions)
        self.assertNotIn("_repeat", vars(self.port))

    def test_wrong_owner_or_price_stops_before_input(self):
        self.paid_from = 120
        self.port._repeat = (self.port.owner, strategy.FARM, 120, 2, Ticket((9, 9, 9), 240, 2, 120))
        with self.assertRaises(LaunchError):
            self.attempt(1, 2)
        with self.assertRaises(Review):
            self.attempt(2, unit=40)
        self.assertEqual(self.actions, [])

    def test_guide_cannot_overrule_disagreeing_settlement(self):
        self.paid_from, self.after = 178, 59
        self.guide.side_effect = [178, 178, 58, 58]
        with self.assertRaises(LaunchError) as caught:
            self.attempt(2)
        self.assertEqual(caught.exception.code, "UNVERIFIED_SETTLEMENT")
        self.assertEqual(self.actions.count("DOUBLE"), 1)
        self.assertNotIn("_repeat", vars(self.port))

    def test_legacy_preview_uses_selected_unit(self):
        from apps.wuthering.agent import daily_plan

        target = dict(
            source=strategy.SOURCE,
            name="demo",
            fillable=True,
            echo=dict(set=strategy.TARGET_SET, domain=strategy.FARM),
        )
        status = dict(
            game="wuthering",
            activity=20,
            waveplate_task_remaining=180,
            target=target,
            waveplates=178,
        )
        self.assertEqual(daily_plan(status)["cost"], 120)
        self.assertEqual(daily_plan(dict(status, budget=100))["cost"], 60)

    def test_offer_checks_both_prices_without_requiring_unaffordable_red_digits(self):
        from visual_processing.games import wuthering_tacet as vp

        with patch.object(vp, "matches", return_value=True), patch.object(vp, "for_image") as ocr:
            for values, multiplier, expected in [
                ([178, 60, 120], 2, 178),
                ([178, 40, 120], 2, None),
                ([178, 60, 80], 1, None),
                ([100, 60, None], 1, 100),
                ([100, 60, 120], 2, None),
                ([58, 60, 120], 1, None),
            ]:
                counter = Mock()
                counter.read.side_effect = values
                ocr.return_value.read.side_effect = ["单倍领取", "双倍领取"]
                self.assertEqual(vp.offer(None, counter, multiplier), expected)

    def test_price_pairs_cannot_cross_domains(self):
        for pair, accepted in [
            ((60, 120), True),
            ((40, 80), True),
            ((60, 80), False),
            ((40, 120), False),
        ]:
            facts = dict(
                waveplate={"current": 178, "maximum": 240},
                reward_options=[dict(multiplier=i, cost=c) for i, c in enumerate(pair, 1)],
            )
            state = nodes.classify(NS(scene="REWARD_CONFIRM"), facts, "C4.interact")
            self.assertEqual(state == "C4.cost", accepted)
