"""Cross-entry safeguards with temporary journals and mocked drivers only."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.zzz import daily, live_v2
from apps.zzz.monitor import Monitor, check_entries
from ext_intf import LaunchError
from scripts.daily_sweep import ACCOUNT, OFFSET, Live, game_day
from visual_processing.levels.zzz import VERSION


class EntryTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(daily, "STATE", self.root))
        self.enterContext(patch.object(live_v2, "STATE", self.root))
        self.enterContext(patch.object(live_v2, "LEDGER", self.root / "live-v2.json"))
        self.installed = self.enterContext(
            patch.object(daily, "installed", side_effect=AssertionError)
        )
        self.experiment = self.enterContext(patch.object(live_v2, "experiment", return_value=0))
        self.provider = self.enterContext(patch("apps.terra.Terra.configured"))
        self.monitor = Monitor(self.root, ACCOUNT, VERSION)
        self.day = game_day(OFFSET)
        self.run_row = {
            "id": "test",
            "day": self.day,
            "node": "A7",
            "daily": True,
            "activity": 400,
            "rounds": 0,
            "spent": 0,
            "farming": "meter_unknown",
        }

    def queue(self, *, terra=False):
        return Live(Event(), terra=terra).zzz(None, Mock())

    def test_all_journals_block_before_skip_or_before_planning(self):
        self.monitor.update(self.run_row)
        for name in ("live-v2.json", "latest.json", "sweep.json"):
            path = self.root / name
            for raw in (
                '{"state":"running"}',
                '{"state":"ACTIVE"}',
                '{"pending":{"intent":"claim"}}',
                '{"farm_pending":true}',
                '{"restore_random":true}',
                '{"rewards":{"pending":"claim"}}',
                '{"rewards":null}',
                '{"state":',
            ):
                with self.subTest(file=name, row=raw):
                    path.write_text(raw, encoding="utf8")
                    self.assertEqual(self.queue()[0], "review")
                    self.assertEqual(self.queue(terra=True)[0], "review")
                    with self.assertRaises(LaunchError):
                        live_v2.check_pending()
                    self.assertEqual(path.read_text(encoding="utf8"), raw)
            path.write_text("{}", encoding="utf8")
        self.provider.assert_not_called()
        self.experiment.assert_not_called()
        self.installed.assert_not_called()

    def test_recording_never_discards_a_claim_or_a_sent_event_click(self):
        from apps.zzz.resume import entry_only

        login = dict(scene="READY", intent="enter_world")
        proposal = dict(decision=dict(choice="control", scene="SIGN_IN"), operation="scene_changed")
        record = dict(
            runs={"daily": {"actions": [login]}},
            pending=login,
            rewards={},
            incidents=[{"delegation": proposal}],
        )
        entry_only(record)
        with self.assertRaises(LaunchError):
            entry_only(dict(record, rewards={"claims": ["daily"]}))
        with self.assertRaises(LaunchError):
            entry_only(dict(record, pending={"intent": "claim_all"}))
        proposal.update(operation="click_element", completed_ns=500)
        with self.assertRaises(LaunchError):
            entry_only(record)

    def test_only_previous_day_free_fund_receipt_is_archived(self):
        from apps.zzz.monitor import archive_prior_free_levels, game_day, read
        from datetime import timedelta

        claim = dict(
            intent="claim_levels",
            scene="FUND_LEVELS_READY",
            frame=3,
            command=dict(operation="click_element", frame_id=3, session_id="z", captured_ns=1),
            receipt=dict(
                state="SENT", action="reviewed_click", frame_id=3, session_id="z", completed_ns=2
            ),
        )
        row = dict(
            run_id="f" * 32,
            game="zzz",
            mode="production",
            state="review",
            free_fund=True,
            daily_verified=True,
            farm_pending=False,
            rewards={"pending": claim},
            fund_steps=[claim],
            campaign={"day": self.day},
        )
        self.assertFalse(archive_prior_free_levels(self.root, row))
        row["campaign"]["day"] = str(game_day() - timedelta(days=1))
        for altered in (dict(farm_pending=True), dict(free_fund=False), dict(pending=claim)):
            self.assertFalse(archive_prior_free_levels(self.root, dict(row, **altered)))
        self.assertTrue(archive_prior_free_levels(self.root, row))
        self.assertEqual(read(self.root / "unverified" / ("f" * 32 + ".json")), row)

    def test_free_daily_does_not_overwrite_a_v2_claim(self):
        live_v2.LEDGER.write_text('{"pending":{"intent":"claim"}}', encoding="utf8")
        with (
            patch("sys.argv", ["test", "--execute"]),
            patch.object(daily.windows, "launch_lock"),
            patch.object(daily, "Manager") as manager,
            patch("builtins.print"),
        ):
            self.assertEqual(daily.main(), 1)
            manager.assert_not_called()
        self.assertFalse((self.root / "latest.json").exists())

    def test_no_cross_entry_reset_of_partial_debits(self):
        self.monitor.update(dict(self.run_row, node="D6", observed={"rounds": 1}))
        self.assertEqual(self.queue()[0], "review")
        self.monitor.update({})
        old = {"sweep_day": self.day, "spent": 60, "daily_verified": True}
        daily.save(old)
        self.assertEqual(check_entries(self.root), old)
        self.assertEqual(self.queue(terra=True)[0], "review")
        self.provider.assert_not_called()

    def test_no_battle_and_deferred_marks_have_distinct_explanations(self):
        for fields, expected in (
            ({}, "电量未核实，未进本"),
            ({"farming": "budget_low"}, "预算不足"),
            ({"farming": "power_low"}, "电量或预算不足"),
            (
                {"farming": "settled", "rounds": 2, "spent": 200},
                "2 场扣电，共 200 电量",
            ),
            (
                {"farming": "disc_review", "spent": 60, "observed": {"rounds": 1}},
                "新盘保留",
            ),
        ):
            with self.subTest(fields=fields):
                self.monitor.update(self.run_row | fields)
                status, detail = self.queue()
                self.assertEqual(status, "skipped")
                self.assertIn(expected, detail)
                self.assertNotIn("清电已核实", detail)
        self.monitor.update(dict(self.run_row, daily=False))
        self.assertEqual(self.queue()[0], "review")
        self.monitor.update(dict(self.run_row, farming="settled"))
        self.assertEqual(self.queue()[0], "review")
        self.installed.assert_not_called()

    def test_new_result_must_be_fresh_and_confirm_the_daily(self):
        self.assertEqual(self.queue(terra=True)[0], "review")
        self.monitor.update(dict(self.run_row, node="D6"))
        self.assertEqual(self.queue(terra=True)[0], "review")

        def complete(**options):
            self.assertTrue(options["full"])
            self.monitor.update(
                dict(self.run_row, id="new", activity_reward_source="already_claimed")
            )
            return 0

        self.experiment.side_effect = complete
        status, detail = self.queue(terra=True)
        self.assertEqual(status, "done")
        self.assertIn("进入时每日已领", detail)
        self.assertIn("电量未核实", detail)
        self.assertEqual(self.queue(), ("skipped", detail))

    def test_free_only_checkpoint_does_not_skip_battery_and_fund(self):
        self.monitor.update(self.run_row | {"farming": "budget_low", "budget": 0})
        self.queue()
        self.experiment.assert_called_once()
        args = self.experiment.call_args.kwargs
        self.assertTrue(args["full"] and args["free_fund"])
        self.assertEqual(args["budget"], 300)
        self.assertIsNone(args["provider"])
        self.provider.assert_not_called()

    def test_legacy_skip_keeps_claim_origin_and_follow_up(self):
        daily.save(
            dict(
                self.run_row,
                state="REVIEW",
                sweep_day=self.day,
                daily_verified=True,
                activity_reward_source="claimed_this_run",
                farm_finished=True,
                disc_summary={"reason": "low_power"},
            )
        )
        status, detail = self.queue()
        self.assertEqual(status, "skipped")
        self.assertIn("此前已领每日", detail)
        self.assertIn("跳过清电", detail)
        self.assertIn("待复核", detail)
