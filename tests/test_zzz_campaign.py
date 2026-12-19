"""Synthetic tests for the full-task boundary. No desktop, game, account or model needed."""

from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from apps.zzz import live_v2
from apps.zzz.build import SUNBRINGER
from apps.zzz.campaign import Campaign
from apps.zzz.closing import step
from apps.zzz.monitor import Monitor, atomic
from apps.zzz.strategy import EXPERIENCE
from ext_intf import LaunchError
from visual_processing.games.zzz_energy import parse
from visual_processing.levels.zzz import VERSION


class CampaignTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.m = Monitor(self.root, "test", VERSION)
        self.day = date(2026, 12, 16)
        self.training = {"target": SUNBRINGER.target, "stage": SUNBRINGER.stage, "completed": True}
        self.m.update({"day": self.day.isoformat()}, training=self.training)

    def test_same_day_pass_proof_survives_farming_but_is_not_input(self):
        prior = {
            "day": self.day.isoformat(),
            "id": "first",
            "daily": True,
            "activity": 400,
            "rewards": {"battle_pass": "claimed", "pass_rewards": "claimed"},
            "fund": {"after": [32, 400, 6800]},
        }
        self.m.update(prior, finalize=True)
        c = self.begin()
        self.assertFalse(c.run["daily"])
        self.assertNotIn("rewards", c.run)
        c.run.update(
            daily=True,
            activity=400,
            rewards={"battle_pass": "unchecked"},
            reward_review=["needs_calibration_open_pass", "signin_not_observed"],
        )
        self.m.update(c.run, finalize=True)
        day = self.m.view()["days"][0]
        self.assertEqual(day["rewards"], prior["rewards"])
        self.assertEqual(day["daily_checkpoint"], "first")
        self.assertEqual(day["reward_review"], ["signin_not_observed"])
        self.assertEqual(day["fund"], prior["fund"])
        self.m.update({"day": (self.day + timedelta(days=1)).isoformat()})
        self.assertNotIn("rewards", self.m.view()["current"])

    def begin(self, provider=None, **kwargs):
        c = Campaign(self.m, clock=lambda: self.day, **kwargs)
        c.start(provider)
        return c

    def answer(self, c, **changed):
        data = dict(**c.request, stage=SUNBRINGER.stage, rules="perfect-v1", analysis="优化驱动盘")
        atomic(self.m.folder / "answer.json", data | changed)

    def authorize(self, c, power=245):
        c.authorize(daily=True, pending=False, power=power)

    def test_one_request_overlap_binding_and_separate_next_target(self):
        started, release = Event(), Event()
        seen = []

        def provider(request):
            seen.append(request["snapshot"]["target"])
            started.set()
            release.wait(3)
            return request | {
                "stage": SUNBRINGER.stage,
                "rules": "perfect-v1",
                "analysis": "已核实主套和伴生套",
            }

        c = self.begin(provider, budget=120, production=True)
        self.assertTrue(started.wait(2))
        self.assertEqual(c.workflow.current, "routine")
        with self.assertRaises(ValueError):
            c.start()
        release.set()
        c.future.result(2)
        self.authorize(c, 157)
        self.assertEqual((c.workflow.current, c.limit), ("patrol", 2))
        self.assertEqual(c.run["rules"], "perfect-v1")
        c.settle([(158, 98), (98, 38)], rewards=True, marks=["lock", "discard"])
        c.finish(self.training | {"target": "新目标"})
        self.assertEqual(seen, [SUNBRINGER.target])
        self.assertEqual(self.m.view()["snapshot"]["target"], "新目标")
        self.assertEqual(self.m.view()["current"]["target"], SUNBRINGER.target)
        c2 = self.begin()
        self.authorize(c2)
        self.assertEqual(c2.run["source"], "default_material")

    def test_same_account_history_and_no_cross_profile(self):
        c = self.begin(production=True)
        self.answer(c)
        self.authorize(c, 61)
        c.settle([(61, 1)], rewards=True, marks=["lock"])
        c.finish(self.training)
        next_run = self.begin()
        self.authorize(next_run)
        self.assertEqual(next_run.run["source"], "history")
        other = Monitor(self.root, "another", VERSION)
        self.assertFalse(other.view()["snapshot"])
        self.assertRaises(ValueError, Monitor, self.root, "../", VERSION)
        self.day += timedelta(days=8)
        later = self.begin()
        self.authorize(later)
        self.assertEqual(later.run["source"], "default_material")
        later.stop("test")
        self.assertEqual(len(self.m.view()["days"]), 1)

    def test_late_plan_cannot_change_material_loop(self):
        gate = Event()

        def late(r):
            gate.wait(3)
            return r | {"stage": SUNBRINGER.stage, "rules": "perfect-v1", "analysis": "late"}

        c = self.begin(late)
        self.authorize(c)
        gate.set()
        c.future.result(2)
        self.assertEqual(c.run["planner"], "timeout")
        self.assertEqual(c.selection.plan, EXPERIENCE)
        c.settle([(245, 145)], rewards=[2])
        self.assertEqual(c.workflow.current, "hia")
        c.settle([(145, 46)], rewards=[2])
        self.assertEqual(c.workflow.current, "refresh")
        c.finish(self.training)
        self.assertEqual(self.m.view()["current"]["spent"], 200)
        self.assertFalse(self.m.history.exists())

    def test_insufficient_or_zero_never_spends(self):
        for power, cap in [(59, 300), (240, 0)]:
            c = self.begin(budget=cap)
            self.answer(c)
            self.authorize(c, power)
            self.assertEqual(c.workflow.current, "refresh")
            c.finish(self.training)
            self.assertEqual(c.run["rounds"], 0)

    def test_bad_plan_and_unverified_data_are_not_fallbacks(self):
        for field, value in (
            ("day", "stale"),
            ("target", "wrong"),
            ("version", "wrong"),
            ("stage", "not-calibrated"),
            ("rules", "discard-all"),
        ):
            c = self.begin()
            self.answer(c, **{field: value})
            with self.assertRaises(ValueError):
                self.authorize(c)
        for daily, pending, power in [
            (False, False, 155),
            (True, True, 155),
            (True, False, None),
            (True, False, True),
        ]:
            c = self.begin()
            with self.assertRaises(ValueError):
                c.authorize(daily=daily, pending=pending, power=power)

    def test_no_credited_run_on_conflict_or_rollover(self):
        for args in ({"rewards": []}, {"rewards": [1], "review": True}):
            c = self.begin()
            self.authorize(c)
            with self.assertRaises(ValueError):
                c.settle([(245, 145)], **args)
        with self.assertRaises(LaunchError):
            c.settle([(245, 165)], rewards=[1])
        self.assertEqual(c.run["spent"], 0)
        self.day += timedelta(days=1)
        with self.assertRaises(ValueError):
            c.settle([(245, 145)], rewards=[1])

    def test_protected_panel_and_partial_refresh(self):
        current = self.m.view()
        current["snapshot"].update(attributes={"level": 60}, attributes_at="prior")
        atomic(self.m.path, current)
        c = self.begin()
        self.authorize(c, 1)
        c.finish(self.training)
        self.assertEqual(self.m.view()["snapshot"]["attributes_at"], "prior")
        c = self.begin()
        self.authorize(c, 0)
        c.finish(self.training | {"target": "changed"})
        self.assertNotIn("attributes", self.m.view()["snapshot"])

    def test_full_adapter_dispatches_two_verified_material_runs(self):
        from unittest.mock import Mock

        c = self.begin()
        live = Mock(status={"daily_verified": True})
        live.run.side_effect = [
            {"power_after": 206},
            {"materials": [1], "power_before": 206, "power_after": 106},
            {"materials": [2], "power_before": 106, "power_after": 6},
        ]
        with (
            patch("apps.sweep_routes.training") as enter,
            patch("apps.zzz.closing.close_tasks", return_value=self.training),
        ):
            live_v2.full_task(live, None, None, c)
        self.assertEqual(enter.call_count, 1)
        self.assertEqual(
            [x.args[1] for x in live.run.call_args_list], ["daily", "material", "material"]
        )
        self.assertEqual((c.workflow.current, c.run["spent"]), ("A7", 200))

    def test_full_adapter_never_enters_farming_if_rewards_pending(self):
        c = self.begin()
        live = SimpleNamespace(
            status={"daily_verified": True, "rewards": {"pending": "claim"}},
            run=lambda *x: {"power_after": 180},
        )
        with self.assertRaises(ValueError):
            live_v2.full_task(live, None, None, c)

    def test_pending_patrol_is_visible_without_settling(self):
        c = self.begin(production=True)
        self.answer(c)
        self.authorize(c, 157)
        c.observe_patrol([(158, 98), (98, 38)], ["discard"])
        c.stop("partial")
        last = self.m.view()["current"]
        self.assertEqual(last["observed"]["power"], 38)
        self.assertEqual(last["rounds"], 0)
        self.assertEqual(c.workflow.current, "D6")
        self.assertFalse(self.m.history.exists())

    def test_terminal_energy_retries_only_new_pairs(self):
        from unittest.mock import Mock

        from tests.test_zzz_live_v2 import live

        first = live("DONE", 1)
        host = live_v2.Live(None, first.frame.window, self.root, {})
        frames = [
            SimpleNamespace(observation=live("DONE", i), decision=SimpleNamespace(kind="accept"))
            for i in range(2, 6)
        ]
        stream, stats = Mock(), {}
        stream.take.side_effect = frames
        with patch("visual_processing.games.zzz_energy.pair_energy", side_effect=[None, 125]):
            self.assertEqual(host.terminal_power(stream, first, stats), 125)
        self.assertEqual(stats["meter_frames"], [4, 5])
        self.assertEqual(stream.take.call_count, 4)

    def test_exit_refresh_from_training_pair_and_return_to_daily(self):
        from contextlib import nullcontext
        from unittest.mock import Mock

        from apps.zzz.closing import close_tasks
        from tests.test_zzz_live_v2 import live

        c = self.begin()
        self.authorize(c, 0)
        stream, ctrl, menu = Mock(), Mock(), Mock()
        menu.steps.routes = {("open_pass", "daily"): {}}
        menu.report = {"pending": None}
        samples = []
        for scene, fields in (
            ("DISC_STAGE", {}),
            ("WORLD", {}),
            ("DONE", {"engagement": 400, "rewards_claimed": True}),
            ("DISC_TRAINING", {"training": self.training}),
            ("DISC_TRAINING", {"training": self.training}),
            ("DONE", {"engagement": 400, "rewards_claimed": True}),
        ):
            for _ in range(2):
                o = live(scene, len(samples) + 1, **fields)
                samples.append(
                    SimpleNamespace(observation=o, decision=SimpleNamespace(kind="accept"))
                )
        stream.take.side_effect = samples
        host = Mock(status={}, owner=samples[0].observation.frame.window)
        ctrl.perform.side_effect = lambda f, cmd: SimpleNamespace(completed_ns=f.captured_ns + 1)
        with (
            patch("apps.zzz.closing.ObservationStream", return_value=nullcontext(stream)),
            patch("apps.zzz.closing.MenuRewards", return_value=menu),
            patch("apps.zzz.closing.validate_after"),
        ):
            data = close_tasks(host, None, ctrl, c, live_v2.check_window)
        self.assertEqual(data, self.training)
        self.assertEqual(
            [x.args[1].operation for x in ctrl.perform.call_args_list],
            ["escape", "f2", "click_element", "click_element"],
        )
        menu.city_fund.assert_called_once()
        self.assertNotIn("pending", host.status)
        self.assertEqual(c.monitor.view()["snapshot"]["source"], "F2")

    def test_meter_and_exit_guards(self):
        self.assertEqual(parse("157/240157/240", 240), 157)
        for bad in ["157/240", "157/240158/240", "7/1007/100", "157240157240", "x"]:
            self.assertIsNone(parse(bad, 240))
        self.assertIsNone(step("DISC_TRAINING", {}))
        self.assertIsNone(step("DONE", {"engagement": 400}))
        self.assertEqual(
            step("DISC_TRAINING", {"training": self.training}), ("save", self.training)
        )
        self.assertEqual(step("DISC_STAGE", {}), ("escape", None))
        self.assertIsNone(step("DISC_RESULT", {}))

    def test_f2_slash_recovery_cannot_override_a_conflict(self):
        import numpy as np

        from visual_processing.games.zzz_energy import energy

        frame = np.zeros((1080, 1920, 4), dtype=np.uint8)
        frame[58:79, 1300:1395, 2] = 255

        class Reader:
            async def read(self, area, *, scale, threshold, invert):
                return [SimpleNamespace(text=self.values[threshold] * 2)]

        reader = Reader()
        reader.values = {145: "269/240", 115: "269240", 165: "269/240"}
        self.assertEqual(energy(frame, "DONE", reader), 269)
        reader.values[115] = "209/240"
        self.assertIsNone(energy(frame, "DONE", reader))
        reader.values[115] = "269240"
        reader.values[165] = "269240"
        self.assertIsNone(energy(frame, "DONE", reader))
