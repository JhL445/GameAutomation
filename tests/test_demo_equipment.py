"""Synthetic fresh frames and receipts only. No launch or OS input."""

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.starrail.monitor import daily_lines
from apps.starrail.planning import update_runs
from apps.starrail.route import DailyRoute, check_stage, completed_runs
from apps.zzz import patrol
from apps.zzz.build import SUNBRINGER
from ext_intf import LaunchError
from tests.test_daily_route import NOW, STRATEGY
from tests.test_local_agent import obs
from tests.test_visual_control import frame
from visual_processing.games.zzz_patrol import Disc


def route(runs=3):
    task = DailyRoute(STRATEGY, now=lambda: NOW, build_first=True, feedback_dir=None)
    task.phase, task.runs = "stage", runs
    task.snapshot.update(planned_runs=runs, run_limit=5)
    return task


def stage(n, *ids, **updates):
    facts = dict(
        STRATEGY,
        origin="侵蚀隧洞",
        power={"current": 251, "cap": 300, "reserve": 176},
        runs=n,
        cost=40 * n,
    )
    facts.update(updates)
    return obs("STAGE", facts, "challenge", *ids)


def result(runs=3, after=131):
    return obs(
        "BATTLE_RESULT",
        {
            "success": True,
            "runs": runs,
            "power": {"current": after, "cap": 300, "reserve": 176},
            "gold_drops": 6,
            "marks": ["none"] * 6,
        },
        "first_drop",
        "exit_stage",
    )


class BatchTest(TestCase):
    def test_count_then_charge_once_and_count_all_waves(self):
        task = route()
        for n in (1, 2):
            self.assertEqual(task.step(stage(n, "runs_more")).intent, "INCREASE_RUNS")
            self.assertNotIn("pending_battle", task.snapshot)
        self.assertEqual(task.step(stage(3)).intent, "OPEN_TEAM")
        self.assertEqual(task.snapshot["pending_battle"]["payment"], {"开拓力": 120})
        self.assertEqual(task.snapshot["decisions"][0]["runs"], 3)
        task.phase = "battle"
        self.assertEqual(task.step(result()).intent, "OPEN_DROPS")
        task.drops.phase = "verify"
        self.assertEqual(task.step(result()).intent, "EXIT_STAGE")
        self.assertEqual(completed_runs(task.snapshot["battles"]), 3)
        self.assertTrue(any("3 / 3" in line for line in daily_lines(task.snapshot)))
        days = {}
        update_runs(
            days,
            dict(task.snapshot, status="RUNNING", updated_at="test", run_id="demo"),
        )
        self.assertEqual(days[task.day.isoformat()]["runs"][0]["verified_runs"], 3)

    def test_previous_slider_position_decreases_and_never_exceeds_remaining_budget(
        self,
    ):
        task = route(5)
        task.snapshot["battles"].append({"runs": 3})
        self.assertEqual(task.step(stage(3, "runs_less")).intent, "DECREASE_RUNS")
        self.assertEqual(task.step(stage(2)).intent, "OPEN_TEAM")
        self.assertEqual(task.snapshot["pending_battle"]["cost"], 80)

    def test_unavailable_or_stale_counter_never_spends(self):
        self.assertEqual(route().step(stage(1)).intent, "REVIEW")
        for observation in (
            stage(1, "runs_more"),
            stage(3),
            stage(2, cost=40),
            stage(2, stage="其他"),
        ):
            task = route()
            task.step(stage(1, "runs_more"))
            self.assertEqual(task.step(observation).intent, "REVIEW")
            self.assertNotIn("pending_battle", task.snapshot)
        self.assertIsNone(check_stage(STRATEGY, stage(3), runs=True))
        self.assertIsNone(check_stage(STRATEGY, stage(3), runs=1))

    def test_batch_total_and_replenishment_are_verified(self):
        fields = {
            "power": {"current": 50, "cap": 300, "reserve": 90},
            "quick_refill": True,
            "reserve_cost": 70,
            "payment": {"开拓力": 50, "后备开拓力": 70},
        }
        self.assertEqual(check_stage(STRATEGY, stage(3, **fields), runs=3), fields["payment"])
        fields["payment"]["星琼"] = 1
        self.assertIsNone(check_stage(STRATEGY, stage(3, **fields), runs=3))
        for outcome in (result(1), result(3, 211), result(3, 130)):
            task = route()
            self.assertEqual(task.step(stage(3)).intent, "OPEN_TEAM")
            task.phase = "battle"
            self.assertEqual(task.step(outcome).intent, "REVIEW")
            self.assertFalse(task.snapshot["battles"])


class DiscPatrolTest(TestCase):
    def simulate(self, fields, mark, *, different=False):
        item = Disc("star", 4, "new", "a0")
        post = Disc("star", 4, mark, "ff00" if different else "a0")
        model = Mock()
        model.cleared.return_value = True
        model.gold.side_effect = lambda im, i: i == 0
        model.detail.side_effect = [item] * 4 + [post] * 2
        model.attributes.return_value = fields
        camera, controller = Mock(), Mock()
        layout = (("DISPLAY2", False, frame().window.client_rect),)
        camera.read.side_effect = [
            frame(i, game="zzz", display_layout=layout) for i in range(1, 15)
        ]
        self.check = Mock()
        self.cleared, self.items, self.inputs = Mock(), [], []

        def send(ctrl, cmd, intent):
            self.inputs.append((intent, cmd.box_client))
            return object()

        with (
            patch.object(patrol, "installed", return_value="3.4.0"),
            patch.object(patrol, "Trace") as trace,
            patch.object(patrol, "validate_after"),
        ):
            trace.return_value.send.side_effect = send
            patrol.run_one(
                SimpleNamespace(game="zzz", monitor="secondary"),
                (42, 81, 12.345),
                model,
                SUNBRINGER,
                Path("stub"),
                battle=False,
                check=self.check,
                on_clear=self.cleared,
                on_item=self.items.append,
                capture=camera,
                controller=controller,
            )

    def test_perfect_is_locked_and_verified(self):
        self.simulate({"slot": 5, "main": "fire", "subs": ["cr", "cd", "def%", "pen"]}, "lock")
        self.assertEqual([i for i, _ in self.inputs], ["inspect_0", "lock", "back_to_rewards"])
        self.assertEqual(self.inputs[1][1], (722, 854, 730, 862))
        self.assertTrue(self.items[0]["verified"])
        self.cleared.assert_called_once()
        self.assertGreaterEqual(self.check.call_count, 10)

    def test_poor_roll_is_discarded_and_unknown_is_untouched(self):
        self.simulate({"slot": 4, "main": "def%", "subs": ["hp", "atk", "pen", "ap"]}, "discard")
        self.assertEqual(self.items[0]["choice"], "discard")
        self.simulate({"slot": 5, "main": "fire"}, "new")
        self.assertEqual([i for i, _ in self.inputs], ["inspect_0", "back_to_rewards"])
        self.assertFalse(self.items[0]["verified"])

    def test_marker_or_fingerprint_mismatch_cannot_be_retried(self):
        for mark, changed in (("lock", False), ("discard", True)):
            with self.assertRaises(LaunchError):
                self.simulate(
                    {"slot": 4, "main": "def%", "subs": ["hp", "atk", "pen", "ap"]},
                    mark,
                    different=changed,
                )
            self.assertEqual([i for i, _ in self.inputs], ["inspect_0", "discard"])
            self.assertFalse(self.items)


class DemoSelectionTest(TestCase):
    def test_trio_never_consults_dated_proposals(self):
        from threading import Event

        from scripts import daily_sweep as sweep

        demo = Mock()
        job = sweep.Live(Event(), demo)
        with (
            patch("apps.demo_plans.proposal") as proposal,
            patch.object(sweep, "inspect") as inspect_game,
            patch.object(sweep, "Manager") as manager,
            patch.object(sweep.windows, "launch_lock"),
            patch.object(job, "rail") as rail,
            patch.object(job, "zzz") as zzz,
            patch.object(job, "field") as field,
        ):
            manager.return_value.status.return_value = {"state": "NOT_RUNNING"}
            for game, runner in (
                ("starrail", rail),
                ("zzz", zzz),
                ("wuthering", field),
            ):
                # Even if a prior solo run left a proposal in memory, discard it.
                job.proposal = {"stage": "out-of-scope"}
                job.execute(game, Mock())
                self.assertIsNone(job.proposal)
                demo.record.assert_called_with("plan", source="local_default", proposal=None)
                inspect_game.assert_called_with(game, disc_demo=True, supervised=False)
                runner.assert_called_once()
            proposal.assert_not_called()


class LedgerTest(TestCase):
    def test_disc_settlements_must_reconcile_with_budget(self):
        from threading import Event

        from apps.zzz import daily, disc_sweep
        from scripts.daily_sweep import Live

        job = Live(Event(), Mock())
        status = {"spent": 180}

        def run(*args, remaining, update, before_start, settled):
            self.assertEqual(remaining, 120)
            for i in range(2):
                before_start()
                self.assertTrue(status["farm_pending"])
                settled(
                    {
                        "stage": SUNBRINGER.stage,
                        "index": i + 1,
                        "verified_cost": 60,
                        "power_before": 223 - 60 * i,
                        "power_after": 163 - 60 * i,
                        "items": [{"index": 1, "choice": "lock", "verified": True}],
                    }
                )
            return {
                "runs": 2,
                "spent": 120,
                "power_after": 103,
                "returned": True,
                "reason": "budget",
            }

        with (
            patch.object(daily, "save"),
            patch.object(disc_sweep, "run", side_effect=run) as simulated,
        ):
            result, note = job.discs(None, None, None, None, Mock(), Mock(), status)
            self.assertEqual(status["spent"], 300)
            self.assertTrue(status["farm_finished"])
            self.assertFalse(status["farm_pending"])
            self.assertEqual(result, "done")
            self.assertIn("锁定 2", note)
            job.discs(None, None, None, None, Mock(), Mock(), status)
            simulated.assert_called_once()

    def test_unverified_debit_is_not_counted_or_retried(self):
        from threading import Event

        from apps.zzz import daily, disc_sweep
        from scripts.daily_sweep import Live

        status = {"spent": 0}

        def failed(*args, before_start, settled, **kwargs):
            before_start()
            settled(
                {
                    "stage": SUNBRINGER.stage,
                    "index": 1,
                    "verified_cost": 60,
                    "power_before": 223,
                    "power_after": 223,
                    "items": [{"index": 1, "choice": "discard", "verified": True}],
                }
            )

        with (
            patch.object(daily, "save"),
            patch.object(disc_sweep, "run", side_effect=failed) as simulated,
        ):
            with self.assertRaises(LaunchError):
                Live(Event(), Mock()).discs(None, None, None, None, Mock(), Mock(), status)
            self.assertTrue(status["farm_pending"])
            self.assertEqual(status["spent"], 0)
            self.assertNotIn("farm_finished", status)
            simulated.assert_called_once()


class PublisherTest(TestCase):
    def test_only_a_proven_block_before_press_allows_new_button_checks(self):
        from ext_intf import load_profile, zzz_launch

        for first, expected in (
            ("POINT_BLOCKED", 2),
            ("FOCUS_LOST_AFTER_SEND", 1),
            ("INPUT_UNCERTAIN", 1),
        ):
            with (
                patch("ext_intf.control.InputController") as control,
                patch("ext_intf.frame_capture.FrameCapture") as camera,
                patch("ext_intf.windows.find_pid", return_value=None),
                patch("visual_processing.WindowsOCR"),
                patch.object(zzz_launch, "start_button", return_value=True),
            ):
                reader = camera.return_value.__enter__.return_value.read
                reader.side_effect = [
                    frame(i, game="zzz_launcher", client_size=(1280, 720)) for i in range(1, 7)
                ]
                click = control.return_value.__enter__.return_value.click
                click.side_effect = [LaunchError(first, "test"), None]
                if first == "INPUT_UNCERTAIN":
                    with self.assertRaises(LaunchError):
                        zzz_launch.start_hyp(load_profile("zzz"))
                else:
                    zzz_launch.start_hyp(load_profile("zzz"))
                self.assertEqual(click.call_count, expected)
                self.assertEqual(reader.call_count, 2 * expected)
