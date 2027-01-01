"""The sweep never waits for model calls, operator input or branch validation."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from apps import learning as learn, learning_queue as queue, learning_repairs as fixes
from apps.claude_sessions import profile_lock
from apps.claude_transport import release_files
from apps.growth import atomic, read
from apps.sweep import run_queue
from ext_intf import LaunchError
from tests.test_learning import frame, CARDS


class Background(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.run = uuid4().hex
        self.home = self.base / self.run
        self.j = learn.Journal("starrail", home=self.home, replay=True)
        self.job = self.home / "queue-starrail"

    def insert(self, finding="missed_reward"):
        with learn.capture(self.j):
            learn.observe("events", frame(), "TRAVEL_LOG", learn.Finding(finding, "名称"))

    def test_release_order_and_retained_window(self):
        log = []
        adapter = NS(
            execute=lambda g, update: log.append("start-" + g) or ("done", "ok"),
            released=lambda g: g == "starrail",
            on_release=lambda g, run: log.append("submit-" + g),
        )
        rows = run_queue(
            adapter,
            Event(),
            lambda raw: None,
            folder=self.base,
            games=("starrail", "zzz", "genshin"),
            on_release=adapter.on_release,
        )
        self.assertEqual(log, ["start-starrail", "submit-starrail", "start-zzz"])
        self.assertEqual(rows["zzz"]["status"], "blocked")
        self.assertEqual(rows["genshin"]["status"], "cancelled")

    def test_failed_and_cancelled_dont_send(self):
        for status in ("failed", "cancelled", "skipped"):
            event = Event()

            def execute(g, update):
                if status == "cancelled":
                    event.set()
                    return "done", "ok"
                return status, "ok"

            adapter = NS(execute=execute, released=lambda g: True, on_release=Mock())
            run_queue(
                adapter,
                event,
                lambda raw: None,
                folder=self.base,
                games=("starrail",),
                on_release=adapter.on_release,
            )
            adapter.on_release.assert_not_called()

    def test_snapshot_and_return_without_join(self):
        self.insert("event_candidate")
        self.insert()
        with (
            patch.object(queue, "REPORT", self.base),
            patch.object(queue.subprocess, "Popen") as spawn,
        ):
            process = queue.enqueue(self.j, self.run)
            process.wait.assert_not_called()
            self.assertIn("--replay", spawn.call_args.args[0])
            job = read(self.job / "job.json")
            self.assertFalse(job["input_enabled"])
            (chosen,) = [r for r in job["rows"] if r["key"] == job["selected"]]
            self.assertEqual(chosen["signal"], "missed_reward")
            self.assertEqual(len(list(self.job.rglob("*.png"))), 2)
            self.assertEqual(len(job["review_order"]), 2)
            with self.assertRaises(FileExistsError):
                queue.enqueue(self.j, self.run)
            spawn.assert_called_once()

    def test_busy_or_unbound_is_local_only_and_idempotent(self):
        self.insert()
        atomic(self.job / "job.json", queue.snapshot(self.j, self.job))
        with (
            patch("apps.claude_control.Binding.load", return_value=NS(scope_game="zzz")),
            patch("apps.claude_control.ClaudeControl") as control,
            patch("traceback.print_exc"),
        ):
            queue.process(self.job, "starrail", True)
            with self.assertRaises(ValueError):
                queue.process(self.job, "starrail", True)
            control.assert_not_called()
        self.assertEqual(read(self.job / "result.json")["errors"], ["ConnectionError"])
        self.assertEqual(queue.collect(self.home)["games"]["starrail"]["deferred"], 1)

    def test_coverage_is_not_dispatched(self):
        self.insert("coverage")
        with (
            patch.object(queue, "REPORT", self.base),
            patch.object(queue.subprocess, "Popen") as spawn,
        ):
            self.assertIsNone(queue.enqueue(self.j, self.run))
            spawn.assert_not_called()
        self.assertEqual(read(self.home / "design.json")["games"]["starrail"]["deferred"], 1)

    def test_backlog_only_while_fresh(self):
        self.j = learn.Journal("starrail", home=self.home)
        with learn.capture(self.j):
            learn.observe(
                "events", frame(replay=False), "TRAVEL_LOG", learn.Finding("name_mismatch")
            )
        other = learn.Journal("starrail", home=self.home)
        snap = queue.snapshot(other, self.job)
        self.assertIsNotNone(snap["selected"])
        self.assertTrue(snap["rows"][0]["backlog"])
        with patch("apps.learning_queue.time.time", return_value=10**12):
            self.assertIsNone(queue.snapshot(other, self.job)["selected"])

    def test_aggregate_no_authority(self):
        self.insert()
        job = queue.snapshot(self.j, self.job)
        row = job["rows"][0]
        row.update(decision="RECHECK", review=dict(ref="fixture", ms=10), reason="未核实")
        queue.disposition(row)
        queue.finish(self.job, job)
        result = read(self.home / "design.json")
        self.assertEqual(len(result["design"]), 1)
        (plan,) = result["plans"]
        self.assertFalse(plan["auto_start"])
        self.assertEqual((plan["budget"], plan["state"]), (0, "historical_only"))
        row.update(signal="page_gap", decision="BRANCH", repair={"state": "rejected"})
        row.pop("plan")
        queue.disposition(row)
        self.assertNotIn("plan", row)
        self.assertEqual(row["owner"], "design")

    def test_verdict_never_crosses_generations(self):
        self.insert()
        row = next(iter(self.j.rows.values()))
        atomic(
            self.home / self.j.game / row["key"] / "decision.json",
            dict(row, decision="EXPECTED", status="archived"),
        )
        self.assertEqual(queue.verdict(self.home, row)["decision"], "EXPECTED")
        changed = dict(row, at="new")
        self.assertEqual(queue.verdict(self.home, changed)["decision"], "unreviewed")

    def test_shared_design_inbox_not_replay_data(self):
        for game in ("starrail", "nte"):
            j = learn.Journal(game, home=self.home)
            with learn.capture(j):
                learn.observe(
                    "signin",
                    frame(game=game, replay=False),
                    "EVENTS",
                    learn.Finding("missed_reward", "签到"),
                )
            (row,) = j.rows.values()
            row.update(review=dict(ref="example", frame_read=True), decision="RECHECK")
            queue.disposition(row)
            atomic(self.home / game / row["key"] / "decision.json", row)
        self.insert()
        view = queue.design_inbox(self.home)
        self.assertEqual({p["game"] for p in view["plans"]}, {"starrail", "nte"})
        self.assertFalse(view["input_enabled"])
        self.assertTrue(all(not p["auto_start"] for p in view["plans"]))

    def test_alias_guard_and_expiry(self):
        first = frame()
        other = frame(2)
        other.session_id = "other"
        other.pixels[0, 0] = 1
        cards = ["已领取"] * 5 + ["待签到"] * 2
        votes = [fixes.calendar_proof(f, cards) for f in (first, other)]
        row = dict(
            game="starrail",
            node="events",
            signal="event_candidate",
            reason="活动|别名|其他标题",
            subject="七日星光",
            review={"ref": "fixture", "frame_read": True},
            until=10**12,
            calendars=votes,
            first=dict(session_id="s", frame_id=1),
        )
        self.assertEqual(fixes.alias(row, self.home)["state"], "rejected")
        row["reason"] = "活动|别名|七日星光"
        same = dict(row, calendars=[votes[0], votes[0]])
        self.assertEqual(fixes.alias(same, self.home)["state"], "needs_sample")
        self.assertEqual(fixes.alias(row, self.home)["state"], "verified")
        args = (self.home, "starrail", "events", "七日星光")
        self.assertTrue(fixes.recognizes(*args, votes[0]))
        self.assertFalse(fixes.recognizes(*args, fixes.calendar_proof(first, CARDS)))
        with patch("apps.learning_repairs.time.time", return_value=10**12):
            self.assertFalse(fixes.recognizes(*args, votes[0]))

    def test_routing_locks_are_per_game(self):
        with profile_lock("nte"), profile_lock("starrail"):
            with self.assertRaises(LaunchError), profile_lock():
                pass
            with self.assertRaises(LaunchError), profile_lock("nte"):
                pass
        with profile_lock():
            with self.assertRaises(LaunchError), profile_lock("wuthering"):
                pass

    def test_busy_temporary_file_does_not_erase_a_reply(self):
        pending = self.home / "pending.json"
        atomic(pending, {"ref": "known"})
        with patch.object(Path, "unlink", side_effect=[PermissionError(), None, None]) as unlink:
            release_files(self.home, "known")
            self.assertEqual(unlink.call_count, 3)
        release_files(self.home, "other")
        self.assertTrue(pending.is_file())
