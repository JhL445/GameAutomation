"""Offline coverage for navigation, independent seasonal memory and serial review."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps import learning as learn, learning_queue as queue
from apps.growth import read, atomic
from apps.learning_repairs import calendar_proof, recognizes
from apps.tracking import TrackingController, MOTION
from tests.test_learning import frame
from visual_processing.games.genshin_rewards import Cue


class Tracking(TestCase):
    def test_rates_stop_and_handoff(self):
        from apps.node_control import profile

        for game in ("genshin", "wuthering", "nte"):
            t = TrackingController(game)
            self.assertEqual(t.fast, profile(game).policy.SEEK)
            self.assertGreaterEqual(t.fast.fps, 15)
            self.assertLessEqual(t.fast.fps, 20)
            self.assertEqual(t.select(False).level, "L3")
            self.assertEqual(t.request.fps, 2)
            self.assertEqual(t.select(True).level, "L1")
            self.assertTrue(all(0 < t.settle(op) < 0.36 for op in MOTION))
            self.assertGreaterEqual(t.settle("field_interact"), 0.65)

    def test_two_frames_then_brake_for_any_panel(self):
        pair = (frame(1), frame(2))
        t = TrackingController("genshin")
        cue = Cue("TRUNK", value="field_walk")
        with (
            patch("visual_processing.games.genshin_domain.fast_tree", return_value=cue) as fast,
            patch(
                "visual_processing.games.genshin_domain.tree_panel",
                side_effect=[None, Cue("DOUBLE")],
            ),
        ):
            self.assertEqual(t.genshin(None, pair, 0), (None, cue))
            self.assertEqual(t.genshin(None, pair, 0, force=True), (None, None))
            self.assertEqual(t.level, "L3")
            self.assertEqual(fast.call_count, 2)

    def test_nonmovement_never_uses_fast_path(self):
        t = TrackingController("wuthering")

        def detail(image, index):
            return ("IN_RANGE", None)

        detail.quick = lambda im, i: ("CHEST", "field_interact")
        self.assertEqual(t.wuthering(detail, None, 0), ("IN_RANGE", None))
        self.assertEqual(t.level, "L3")


class Memory(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.run = uuid4().hex
        self.home = self.base / self.run

    def test_held_over_day_boundary_then_filtered_without_hiding_claim(self):
        game, node, name = "wuthering", "B1.events", "七日赠礼"

        def record(day, claimed=True):
            j = learn.Journal(game, home=self.home, replay=True)
            f = frame(day, game=game)
            f.session_id = f"new-{day}"
            f.pixels[0, 0] = day
            taken = ["已领取"] * day
            cards = taken + ([] if claimed else ["可领取"])
            with learn.capture(j):
                learn.event_outcome(
                    node,
                    f,
                    "EVENTS",
                    current=name,
                    status="claimed" if claimed else "skipped",
                    cards=cards + ["待签到"] * (7 - len(cards)),
                )
            j.save()
            return j

        (first,) = record(2).rows.values()
        folder = self.home / game / first["key"]
        decision = dict(
            first,
            decision="EVENT_ALIAS",
            attempted=True,
            reason="日历|别名|" + name,
            review=dict(frame_read=True, ref="fixture"),
            status="need_sample",
            proposal={},
            repair={"state": "needs_sample"},
        )
        atomic(folder / "decision.json", decision)
        with patch("time.time", return_value=first["until"] + 4000):
            second = record(3)
            snap = queue.snapshot(second, self.home / "test")
            self.assertIsNone(snap["selected"])
            self.assertEqual(snap["rows"][0]["repair"]["state"], "verified")
            self.assertEqual(record(4).filtered, 1)
            self.assertEqual(record(3).filtered, 0)
            self.assertEqual(record(1).filtered, 0)
            (missed,) = record(5, False).rows.values()
            self.assertEqual((missed["signal"], missed["calendar_day"]), ("missed_reward", 6))
        with patch("time.time", return_value=first["until"] + 8 * 86400):
            self.assertFalse(
                recognizes(self.home, game, node, name, calendar_proof(frame(), ["已领取"] * 7))
            )

    def test_completed_outcome_cannot_mask_active_slot(self):
        for outcome in ("claimed", "today_claimed", "seven_claimed", "SIGNIN_DONE"):
            with self.subTest(outcome=outcome):
                cue = learn.event_gap(
                    current="新活动",
                    outcome=outcome,
                    button=True,
                    cards=("已领取",) * 5 + ("可领取", "未解锁"),
                )
                self.assertEqual(cue.code, "missed_reward")

    def test_normal_popup_is_filtered_only_for_same_screen_and_game(self):
        def add(game, new_pixel=0):
            j = learn.Journal(game, home=self.home, replay=True)
            f = frame(2, game=game)
            f.pixels[12:112, 12:112] = new_pixel
            j.add(
                "fund.levels",
                f,
                "DAILY_REWARD",
                learn.fund_variant("DAILY_REWARD"),
                trusted=True,
                handled=None,
            )
            return j

        (row,) = add("zzz").rows.values()
        atomic(
            self.home / "zzz" / row["key"] / "decision.json",
            dict(
                row,
                decision="EXPECTED",
                review=dict(frame_read=True),
                status="archived",
                attempted=True,
            ),
        )
        self.assertEqual(add("zzz").filtered, 1)
        self.assertEqual(add("starrail").filtered, 0)
        (changed,) = add("zzz", 200).rows.values()
        self.assertNotEqual(changed["image"], row["image"])
        self.assertFalse(changed.get("repeated"))

    def test_done_recheck_closes_only_its_own_issue(self):
        key = uuid4().hex[:24]
        path = self.home / "zzz" / key / "decision.json"
        row = dict(
            game="zzz",
            node="signin",
            mode="live",
            key=key,
            at="today",
            decision="RECHECK",
            plan={"initiated_by": "ext_agent"},
            review={"ref": "r"},
            status="pending",
        )
        t = dict(
            game="zzz",
            node="signin",
            action="recheck_only",
            evidence=key,
            observed_at="today",
            request="r",
        )
        atomic(path, row)
        for wrong in (
            dict(t, request="old"),
            dict(t, observed_at="old"),
            dict(t, action="replay_only"),
        ):
            self.assertFalse(queue.close_case(self.home, wrong, "verified", {"after": [7, 8]}))
        self.assertFalse(queue.close_case(self.home, t, "needs_review", {}))
        self.assertEqual(read(path), row)
        self.assertTrue(queue.close_case(self.home, t, "already_claimed", {"after": [7, 8]}))
        self.assertEqual(read(path)["status"], "archived")

    def test_every_game_serial_batch_includes_low_priority_and_retains_ticket(self):
        for game in learn.GAMES:
            with self.subTest(game=game):
                j = learn.Journal(game, home=self.home, replay=True)
                job = self.home / ("queue-" + game)
                for n, kind in enumerate(("coverage", "unknown_item", "missed_reward"), 1):
                    j.add(
                        "signin",
                        frame(n, game=game),
                        "EVENTS",
                        learn.Finding(kind, "测试签到"),
                        trusted=True,
                        handled=None,
                    )
                atomic(job / "job.json", queue.snapshot(j, job))
                calls = []

                class Reviewer:
                    mode = "replay"
                    bound_game = game
                    records = []

                    def assess_discovery(self, g, row, image):
                        calls.append(row["signal"])
                        ref = uuid4().hex
                        self.records.append(
                            dict(
                                id=ref,
                                session_verified=True,
                                transport="channels",
                                channel_ref=ref,
                                frame_read=True,
                                cli_ms=50,
                            )
                        )
                        choice, scene = {
                            "missed_reward": ("escalate", "RECHECK"),
                            "coverage": ("hold", "NEED_SAMPLE"),
                            "unknown_item": ("observe", "EXPECTED"),
                        }[row["signal"]]
                        return dict(id=ref, choice=choice, scene=scene, reason="fixture")

                cfg = NS(scope_game=game, transport="channels", resume=game)
                with (
                    patch("apps.claude_control.Binding.load", return_value=cfg),
                    patch("apps.claude_transport.resident", return_value=True),
                    patch("apps.claude_control.ClaudeControl", return_value=Reviewer()),
                ):
                    queue.process(job, game, True)
                result = read(job / "result.json")
                self.assertFalse(result["errors"])
                self.assertEqual(calls, ["missed_reward", "unknown_item", "coverage"])
                self.assertEqual(
                    queue.collect(self.home)["games"][game]["outcomes"],
                    {"NEED_SAMPLE": 1, "IGNORE": 1, "RECHECK": 1},
                )
                self.assertEqual(
                    [r["plan"]["state"] for r in result["rows"] if r.get("plan")],
                    ["historical_only"],
                )
