"""Offline invariants for the cross-game planner. Never open a game or a real profile."""

from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase

from apps.field_routine import Review, Routine
from apps.growth import PlanningJob, ProfileMonitor, atomic, read, request
from apps.starrail.daily import prepare
from apps.starrail.growth import mirror
from apps.starrail.monitor import publish
from apps.wuthering import strategy
from apps.wuthering.growth import WavePlanning, training_snapshot
from scripts.field_daily import Offline, scenario


class GrowthTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.day = "2026-12-14"
        self.rail = ProfileMonitor(self.root, "starrail", "starrail", "1")
        self.rail.refresh_snapshot({"target": "目标甲", "equipped": [{"slot": "手部"}]})

    def test_nonblocking_provider_cannot_mutate_input_or_replace_fallback(self):
        started, finish = Event(), Event()
        self.addCleanup(finish.set)

        def slow(req):
            req["snapshot"].clear()
            started.set()
            finish.wait(5)
            return req

        req = request(self.rail, self.day, self.rail.view()["snapshot"])
        job = PlanningJob(self.rail.folder, req, slow)
        self.assertTrue(started.wait(2))
        self.assertIsNone(job.freeze())
        self.assertEqual(job.status, "timeout")
        finish.set()
        job.future.result(2)
        self.assertIsNone(job.freeze())
        self.assertEqual(job.request["snapshot"]["target"], "目标甲")

    def test_startup_frame_is_not_part_of_saved_identity(self):
        frame = object()
        seen = []

        def provider(payload, **evidence):
            seen.append(evidence)
            return payload

        req = request(self.rail, self.day, self.rail.view()["snapshot"])
        for trigger in (None, frame):
            job = PlanningJob(self.rail.folder, req, provider, frame=trigger)
            job.future.result(timeout=2)
            self.assertEqual(job.request, req)
            self.assertEqual(job.freeze(), req)
        self.assertEqual(seen, [{}, {"frame": frame}])

    def test_file_protocol_ignores_stale_ids_and_rejects_bad_current_reply(self):
        folder = self.rail.folder
        req = request(self.rail, self.day, {"target": "目标甲"})
        for key in ("game", "version", "day", "target", "schema", "request_id"):
            with self.subTest(field=key):
                job = PlanningJob(folder, req)
                atomic(folder / "answer.json", {**req, key: "other"})
                if key == "request_id":
                    self.assertIsNone(job.freeze())
                else:
                    with self.assertRaises(ValueError):
                        job.freeze()
        job = PlanningJob(folder, req)
        atomic(folder / "answer.json", req)
        self.assertEqual(job.freeze(), req)
        atomic(folder / "answer.json", {**req, "day": "changed"})
        self.assertEqual(job.freeze(), req)

    def test_monitor_isolation_and_day_upsert(self):
        for n in range(1, 11):
            self.rail.update({"day": date(2026, 12, n).isoformat()}, finalize=True)
        self.rail.update({"day": "2026-12-10", "daily": True}, finalize=True)
        state = self.rail.view()
        self.assertEqual(len(state["days"]), 8)
        self.assertEqual(state["days"][-1]["day"], "2026-12-03")
        self.assertTrue(state["days"][0]["daily"])
        for account, version in (("starrail", "2"), ("private user", "1")):
            other = ProfileMonitor(self.root, "starrail", account, version)
            self.assertFalse(other.view()["days"])
            self.assertFalse(other.view()["snapshot"])
            self.assertNotIn("private user", str(other.path))

    def rail_task(self, provider=None, **changes):
        args = SimpleNamespace(
            account="starrail",
            strategy=None,
            local_only=False,
            max_runs=3,
            refresh_build=False,
            trial=False,
            resume_battle=False,
        )
        for k, v in changes.items():
            setattr(args, k, v)
        return prepare(
            args,
            self.root,
            lambda: datetime(2026, 12, 14, 7, tzinfo=UTC),
            provider,
            version="1",
        )

    def test_monday_power_requires_explicit_plan_and_respects_manual_cap(self):
        def plan(req):
            return {
                **req,
                "strategy": {
                    "target": "目标甲",
                    "stage": "测试侵蚀隧洞",
                    "difficulty": "VI",
                    "revision": "version",
                    "relic_rules": {"name": "a"},
                    "needs_echo": False,
                },
                "allocation": "weekly_then_cavern",
            }

        for implicit, expected in ((True, 8), (False, 5)):
            task = self.rail_task(plan, implicit_budget=implicit, max_runs=5, terra_session="test")
            self.assertEqual(task.limit, 5)
            task.planning.job.future.result(2)
            task.planning.freeze(task)
            self.assertEqual(task.limit, expected)
            self.assertEqual(task.snapshot["allocation"], "weekly_then_cavern")
        task = self.rail_task(
            lambda req: None, implicit_budget=True, max_runs=5, terra_session="test"
        )
        task.planning.job.future.result(2)
        task.planning.freeze(task)
        self.assertEqual(task.limit, 5)
        self.assertNotIn("allocation", task.snapshot)

    def test_rail_plan_is_once_and_next_snapshot_drops_unverified_gear(self):
        calls = []

        def plan(req):
            calls.append(req)
            return {
                **req,
                "strategy": {
                    "target": "目标甲",
                    "stage": "测试侵蚀隧洞",
                    "difficulty": "VI",
                    "revision": "version",
                    "relic_rules": {"name": "a"},
                },
            }

        task = self.rail_task(plan)
        task.planning.job.future.result(2)
        self.assertFalse(task.inspect_build)
        task.planning.freeze(task)
        task.planning.freeze(task)
        self.assertEqual(len(calls), 1)
        self.assertEqual(task.snapshot["selection"]["source"], "external_plan")
        mirror(
            self.root,
            {
                **task.snapshot,
                "status": "STOPPED",
                "message": "read failed",
                "build": {"target": "目标乙"},
                "equipped": [{"slot": "body"}],
            },
        )
        state = self.rail.view()
        self.assertEqual(state["snapshot"], {"target": "目标乙"})
        self.assertEqual(state["current"]["target"], "目标甲")
        self.assertEqual(state["current"]["refresh"], "unverified")
        self.assertEqual(self.rail_task().planning.job.request["target"], "目标乙")

    def test_ambiguous_alias_does_not_replace_verified_monitor_snapshot(self):
        original = {"target": "星神★阿哈", "checked_at": "已核实", "equipped": [{"slot": "头部"}]}
        self.rail.refresh_snapshot(original)
        task = self.rail_task(local_only=True)
        mirror(
            self.root,
            {
                **task.snapshot,
                "status": "REVIEW",
                "message": "读数不完整",
                "build": {"target": "星神女阿哈"},
            },
        )
        self.assertEqual(self.rail.view()["snapshot"], original)

    def test_rail_history_matches_version_and_target(self):
        row = {
            "result": "COMPLETE",
            "verified_runs": 1,
            "stage_verified": True,
            "account": "starrail",
            "strategy": {
                "stage": "旧日侵蚀隧洞",
                "difficulty": "VI",
                "revision": "1",
                "relic_rules": {"preset": True},
                "target": "目标甲",
            },
        }
        for version, expected in (("2", "local_default"), ("1", "history")):
            atomic(
                self.root / "history.json",
                {self.day: {"runs": [{**row, "game_version": version}]}},
            )
            task = self.rail_task(local_only=True)
            task.planning.freeze(task)
            self.assertEqual(task.snapshot["selection"]["source"], expected)

    def test_explicit_manual_refresh_only_changes_next_snapshot(self):
        self.rail.update({"day": self.day, "daily": True}, finalize=True)
        task = self.rail_task(refresh_build=True)
        self.assertIsNone(task.planning)
        publish(
            {
                **task.snapshot,
                "version": {"installed_version": "1"},
                "build_verified_at": "now",
                "build": {"target": "目标乙"},
                "character": {},
                "equipped": [],
            },
            "COMPLETE",
            "ok",
            self.root,
        )
        self.assertTrue(self.rail.view()["current"]["daily"])
        self.assertEqual(self.rail_task().planning.prior["target"], "目标乙")

    def test_rail_local_and_bad_reply(self):
        task = self.rail_task(local_only=True)
        self.assertIsNone(task.planning.job)
        task.planning.freeze(task)
        self.assertEqual(task.snapshot["selection"]["source"], "local_default")
        self.assertIsNone(self.rail_task(demo_default=True).planning)
        bad = self.rail_task()
        path = bad.planning.store.folder
        raw = read(path / "request.json")
        self.assertNotIn("account", raw)
        atomic(path / "answer.json", {**raw, "strategy": {"target": "错误"}})
        with self.assertRaises(ValueError):
            bad.planning.freeze(bad)

    def wave(self, name="normal", **kw):
        ctx, rows = scenario("wuthering", name)
        planner = WavePlanning(self.root / "wave", ctx["account"], ctx["day"], ctx["budget"], **kw)
        return ctx, rows, planner

    def test_wave_refresh_failure_does_not_erase_evidence_or_repeat_payment(self):
        before = training_snapshot({"name": strategy.TARGET, "source": strategy.SOURCE})
        self.wave()[2].store.refresh_snapshot(before)
        ctx, rows, plan = self.wave(local_only=True)

        class Broken(Offline):
            def training_target(self, last):
                raise Review("missing_target_pair")

        result = Routine(ctx, "simulation", planning=plan).run(Broken("wuthering", rows))
        state = plan.store.view()
        self.assertEqual(result["stop"], "missing_target_pair")
        self.assertTrue(result["daily"])
        self.assertEqual(state["snapshot"], before)
        self.assertEqual(state["current"]["refresh"], "unverified")
        self.assertEqual(state["current"]["spent"], result["spent"])
        self.assertGreater(result["spent"], 0)
        self.assertEqual(state["current"]["source"], "daily_only")

    def test_wave_rebinds_before_first_payment_and_not_between_repeats(self):
        source = strategy.SOURCE
        old = dict(name="旧目标", source=source, echo=dict(set="旧合鸣", domain=strategy.FARM))
        new = dict(name="新目标", source=source)
        self.wave(local_only=True)[2].store.refresh_snapshot(training_snapshot(old))
        calls = []

        def propose(data):
            calls.append(data["target"])
            return {**data, "stage": strategy.DEFAULT, "cost": 40, "rules": "field-v1"}

        propose.mode = "live"  # Exercise persistence only. No external service.
        ctx, _, first = self.wave(provider=propose)
        first.job.future.result(2)
        ctx, rows, resumed = self.wave(provider=propose)
        resumed.job.future.result(2)
        self.assertTrue(resumed.cache_hit)
        self.assertNotEqual(first.job.request["request_id"], resumed.job.request["request_id"])

        class Observed(Offline):
            reads = 0

            def inspect_farm(self):
                self.reads += 1
                return self.balance(), new

            def training_target(self, last):
                return new

        port = Observed("wuthering", rows)
        result = Routine(ctx, "simulation", planning=resumed).run(port)
        self.assertEqual(result["stop"], "finish")
        self.assertEqual(port.reads, 1)
        self.assertEqual(calls, ["旧目标", "新目标"])
        self.assertEqual(result["selection"]["target"], new["name"])
        self.assertEqual(result["selection"]["purpose"], "daily_only")
        self.assertEqual(resumed.store.view()["current"]["target_check"]["status"], "changed")
        self.assertIsNone(resumed.job.request["snapshot"]["training"]["echo"])
        self.assertFalse(resumed.cache_hit)
        with self.assertRaises(Review):
            resumed.check_target(old, ctx, result)

    def test_unreadable_goal_cannot_use_prior_plan_or_erase_snapshot(self):
        old = training_snapshot(dict(name="旧目标", source=strategy.SOURCE))
        self.wave(local_only=True)[2].store.refresh_snapshot(old)
        ctx, _, planner = self.wave(provider=lambda data: data)
        planner.attach(ctx)
        planner.check_target(None, ctx, {})
        self.assertEqual(ctx["target"], {})
        self.assertIsNone(planner.freeze())
        self.assertEqual(planner.store.view()["snapshot"], old)

    def test_wave_distinguishes_researched_route_from_daily_fallback(self):
        _, _, planner = self.wave(local_only=True)
        planner.candidates = [
            dict(stage="另一无音区", source="https://example.org/route", executable=False)
        ]
        selection = dict(target="新目标", stage=strategy.FARM, kind="echo")
        planner.describe_route(selection)
        self.assertEqual(selection["preferred_stage"], "另一无音区")
        self.assertEqual(selection["purpose"], "daily_only")
        self.assertEqual(selection["fallback"], "needs_calibration")
        planner.candidates[0].update(stage=strategy.FARM, executable=True)
        fresh = dict(target="新目标", stage=strategy.FARM, kind="echo")
        planner.describe_route(fresh)
        self.assertEqual(fresh["purpose"], "training")

    def test_tacet_advice_binds_only_to_current_list(self):
        from apps.field_policy import select
        from dataclasses import asdict

        ctx, _, planner = self.wave(local_only=True)
        ctx.update(available={strategy.DEFAULT: 40, strategy.FARM: 60}, prefer_echo=True)
        planner.attach(ctx)
        name = "其他无音区"
        rows = [
            dict(stage=name, action="前往", goal_badge=True, point=(99, 80)),
            dict(stage=strategy.FARM, action="直接挑战"),
        ]
        target = dict(source=strategy.SOURCE, name="当前角色", guide_rows=rows)
        planner.check_target(target, ctx, {})
        self.assertNotIn("point", ctx["target"]["guide_rows"][0])
        initial = select(ctx)
        result = asdict(initial)
        self.assertEqual(planner.bind_route(initial, result).stage, strategy.FARM)
        self.assertEqual(
            (result["preferred_stage"], result["route_status"], result["purpose"]),
            (name, "travel", "daily_only"),
        )
        self.assertFalse(planner.candidates[0]["executable"])
        planner.visible[0]["action"] = "直接挑战"
        fresh = asdict(initial)
        self.assertEqual(planner.bind_route(initial, fresh).stage, name)
        self.assertEqual(fresh["preference_source"], "guide_badge")
        self.assertEqual(fresh["purpose"], "training")
        self.assertTrue(planner.candidates[0]["executable"])
        self.assertEqual(planner.candidates[0]["stage"], name)
        planner.candidates = [dict(stage=name, source="https://example.org/tacet")]
        planner.visible[0]["goal_badge"] = False
        self.assertEqual(planner.bind_route(initial, asdict(initial)).stage, name)
        planner.visible = planner.visible[1:]
        fresh = asdict(initial)
        self.assertEqual(planner.bind_route(initial, fresh).stage, strategy.FARM)
        self.assertEqual(fresh["route_status"], "not_visible")

    def test_wave_no_spending_skips_bad_plan_but_refreshes_next_goal(self):
        ctx, rows, planner = self.wave("already_done", provider=lambda req: {"bad": True})
        planner.job.future.result(2)

        class Completed(Offline):
            def training_target(self, last):
                return {"name": "下一位", "source": strategy.SOURCE}

        result = Routine(ctx, "simulation", planning=planner).run(Completed("wuthering", rows))
        self.assertEqual(result["stop"], "finish")
        self.assertEqual(result["spent"], 0)
        self.assertIsNone(result["selection"])
        state = planner.store.view()
        self.assertEqual(state["current"]["planner"], "unused")
        self.assertEqual(state["snapshot"]["target"], "下一位")

    def test_wave_unapproved_route_stops_before_challenge(self):
        ctx, rows, plan = self.wave(
            provider=lambda data: {**data, "stage": strategy.FARM, "cost": 60}
        )
        plan.job.future.result(2)
        result = Routine(ctx, "simulation", planning=plan).run(Offline("wuthering", rows))
        self.assertEqual(result["stop"], "incompatible_waveplate_plan")
        self.assertEqual(result["spent"], 0)
        self.assertFalse(result["pending"])
        self.assertEqual(plan.store.view()["current"]["planner"], "invalid")

    def test_wave_early_failure_is_visible_and_unsafe_refresh_is_blocked(self):
        plan = self.wave()[2]
        with self.assertRaises(Review), plan.starting():
            raise Review("not_ready")
        self.assertEqual(plan.store.view()["current"]["error"], "not_ready")
        with self.assertRaises(Review):
            plan.refresh(None, {"daily": True, "pending": "claim"})
