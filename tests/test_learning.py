"""Regression tests for learning from successful and skipped nodes without gameplay."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps import learning as learn
from apps.terra import allowed_review
from visual_processing.games.starrail import travel_log


CARDS = ["已领取", "已领取", "领取"] + ["待签到"] * 4


def frame(n=1, *, game="starrail", replay=True):
    return NS(
        window=NS(game=game, is_foreground=True, is_minimized=False),
        origin="REPLAY" if replay else "WGC",
        input_ready=not replay,
        session_id="s",
        frame_id=n,
        captured_ns=n * 500_000_000,
        pixels=np.zeros((90, 160, 4), np.uint8),
    )


def agent(choice="escalate", scene="EVENT_ALIAS"):
    return NS(
        mode="replay",
        bound_game="starrail",
        records=[
            dict(
                id="a",
                session_verified=True,
                transport="channels",
                frame_read=True,
                channel_ref="ref",
            )
        ],
        assess_discovery=Mock(
            return_value=dict(choice=choice, scene=scene, id="a", reason="可核对七日卡片")
        ),
    )


class Detect(TestCase):
    def test_rename_without_any_keyword(self):
        self.assertEqual(learn.event_gap(current="星空漫步", cards=CARDS).code, "event_candidate")
        self.assertEqual(
            learn.event_gap(current="星空漫步", expected="旧名称", cards=CARDS).code,
            "name_mismatch",
        )
        self.assertEqual(
            learn.event_gap(entries=["模拟签到"], outcome="absent").subject, "模拟签到"
        )
        self.assertEqual(
            learn.event_gap(
                current="巡星之礼", cards=CARDS, button=True, outcome="skipped", known=["巡星之礼"]
            ).code,
            "missed_reward",
        )
        self.assertEqual(
            learn.event_gap(current="旷野赠礼", outcome="claimed").code, "event_candidate"
        )

    def test_normal_changes_and_paid_items(self):
        for fields in (
            dict(button=True),
            dict(current="新剧情", entries=["普通活动"]),
            dict(current="七日付费礼包", button=True, cards=CARDS, outcome="skipped"),
            dict(current="巡星之礼", cards=CARDS, known=["巡星之礼"]),
            dict(entries=["签到"], outcome="loading"),
            dict(outcome="absent"),
            dict(current="活动", cards=["新道具"] * 7),
        ):
            self.assertIsNone(learn.event_gap(**fields))
        for raw in ("UID12345678", "uId 888888", "a/b", "123456", 123):
            self.assertFalse(learn.label(raw))

    def test_real_reader_with_faded_or_replaced_title(self):
        for title in ("", "星空漫步"):
            lines = Mock()
            lines.line.return_value = "旅情事记"
            lines.lines = {}
            lines.candidates.return_value = []
            lines.image = np.zeros((1080, 1920, 3), np.uint8)
            lines.image[587:611, 1329:1435] = 255

            def read(key, *args, **kwargs):
                if key == "travel.title":
                    return title
                if key.startswith("travel.day."):
                    return "第" + key[-1] + "天"
                if key.startswith("travel.status."):
                    return CARDS[int(key[-1]) - 1]
                return ""

            lines.read.side_effect = read
            result = NS(facts={}, elements=[], issues=[])
            with patch("visual_processing.games.starrail.menu_lines", return_value=lines):
                self.assertTrue(asyncio.run(travel_log(NS(result=result))))
            if title:
                self.assertEqual(learn.rail_event(result, {}).code, "event_candidate")
                self.assertEqual(result.facts["signin_day"], 3)
            else:
                self.assertEqual(result.elements, [])
                self.assertEqual(result.facts["signin"], "unverified")
                self.assertEqual(learn.rail_event(result, {}).code, "unreadable")
                self.assertEqual(learn.rail_event(result, {}, "skipped").code, "missed_reward")

    def test_gift_title_and_calendar(self):
        lines = Mock()
        lines.line.side_effect = ["新纪元", "签到领取奖励", "环期赠礼", "签到领取奖励"]
        self.assertEqual(learn.nte_gift(lines).code, "event_candidate")
        self.assertEqual(learn.nte_gift(lines).code, "unreadable")

    def test_discovery_not_recovery(self):
        req = dict(
            local="discovery",
            mode="replay",
            pending=False,
            control=dict(
                scope="learning", allowed=[*learn.ACTIONS, "abort", "retry", "learn_branch"]
            ),
        )
        self.assertTrue(allowed_review(req, "escalate", "TRANSITION"))
        for route in (
            ("abort", "VP"),
            ("observe", "EVENT_ALIAS"),
            ("retry", "VP"),
            ("learn_branch", "RULE"),
            ("escalate", "GET_ITEM"),
        ):
            self.assertFalse(allowed_review(req, *route))
        self.assertFalse(allowed_review(dict(req, pending=True), "observe", "EXPECTED"))
        self.assertFalse(allowed_review(dict(req, mode="live"), "observe", "EXPECTED"))


class Record(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.journal = self.fresh()
        self.finding = learn.Finding("event_candidate", "星空漫步")

    def fresh(self, replay=True):
        return learn.Journal("starrail", home=self.home, replay=replay)

    def record(self, journal=None, f=None):
        with learn.capture(journal or self.journal):
            learn.observe("events", f or frame(), "TRAVEL_LOG", self.finding)

    def test_live_replay_and_game_boundaries(self):
        live = self.fresh(False)
        wrong = frame(replay=False)
        wrong.window.is_foreground = False
        self.record(live, wrong)
        self.record(live)
        self.record(f=frame(game="nte"))
        self.record(f=frame(replay=False))
        self.assertFalse(live.rows or self.journal.rows)
        self.record(live, frame(replay=False))
        self.assertEqual(len(list(learn.pending(self.home))), 1)
        with self.assertRaises(ValueError):
            learn.Journal("starrail", replay=True)

    def test_issue_needs_a_second_consecutive_frame(self):
        issue = ["unhandled_modal"]
        with learn.capture(self.journal):

            def vp(index, issues):
                learn.observe_vp("guide", NS(frame=frame(index), scene="GUIDE", issues=issues))

            vp(1, issue)
            vp(1, issue)
            vp(2, [])
            vp(3, issue)
            vp(20, issue)
            self.assertFalse(self.journal.rows)
            vp(21, issue)
        self.assertEqual(len(self.journal.rows), 1)

    def test_verified_and_deduplicated(self):
        self.record()
        self.record(f=frame(2))
        a = agent()
        self.journal.review(a)
        self.journal.review(a)
        row = next(iter(self.journal.rows.values()))
        self.assertEqual(row["proposal"]["state"], "needs_replay")
        self.assertEqual(row["occurrences"], 2)
        self.assertFalse(list(learn.pending(self.home)))
        other = self.fresh()
        self.record(other, frame(4))
        other.review(a)
        a.assess_discovery.assert_called_once()
        self.assertEqual(len(list(self.home.rglob("*.png"))), 1)

    def test_unreviewed_can_be_picked_up_next_time_and_expected_archives(self):
        self.record()
        other = self.fresh()
        self.record(other, frame(2))
        other.review(agent("observe", "EXPECTED"))
        self.assertEqual(next(iter(other.rows.values()))["status"], "archived")

    def test_one_representative_and_no_automatic_repair(self):
        self.record()
        with learn.capture(self.journal):
            learn.observe("events", frame(2), "TRAVEL_LOG", learn.Finding("missed_reward", "领奖"))
        a = agent(scene="TRANSITION")
        self.journal.review(a)
        self.journal.review(a)
        a.assess_discovery.assert_called_once()
        self.assertEqual(a.assess_discovery.call_args.args[1]["signal"], "missed_reward")
        self.assertTrue(all(r["status"] == "pending" for r in self.journal.rows.values()))

    def test_no_proposal_without_verified_read(self):
        self.record()
        a = agent()
        a.records[0]["frame_read"] = False
        self.journal.review(a)
        row = next(iter(self.journal.rows.values()))
        self.assertEqual(row["decision"], "unavailable")
        self.assertNotIn("proposal", row)

    def test_integrity_and_binding(self):
        self.record()
        a = agent()
        a.bound_game = "zzz"
        with self.assertRaises(ValueError):
            self.journal.review(a)
        next(self.home.rglob("*.png")).write_bytes(b"changed")
        a.bound_game = "starrail"
        with self.assertRaises(ValueError):
            self.journal.review(a)
        a.assess_discovery.assert_not_called()

    def test_coverage_only_no_channel_and_no_click(self):
        with learn.capture(self.journal):
            learn.event_outcome("signin", frame(), "SIGNIN_UNCERTAIN", status="SIGNIN_UNCERTAIN")
        a = agent()
        self.journal.review(a)
        a.assess_discovery.assert_not_called()
        self.record()
        cancelled = Event()
        cancelled.set()
        with patch("apps.claude_control.Binding.load") as load:
            learn.review_queue([self.journal], cancelled)
            learn.after_close(self.journal, manager=NS(status=lambda: {"state": "RUNNING"}))
            load.assert_not_called()

    def test_unknown_gear_versus_deliberate_hold(self):
        journal = learn.Journal("nte", home=self.home, replay=True)
        with learn.capture(journal):
            for reason in ("外部暂留条件", "旧规则未明确异主双暴"):
                learn.skipped_item("drops", frame(game="nte"), "DETAIL", reason, "未知套装")
            self.assertFalse(journal.rows)
            learn.skipped_item("drops", frame(game="nte"), "DETAIL", "该套装缺规则", "未知套装")
        self.assertEqual(next(iter(journal.rows.values()))["signal"], "unknown_item")

    def test_ledger_conflicts_with_visible_card(self):
        with learn.capture(self.journal):
            learn.event_outcome(
                "signin", frame(), "EVENTS", status="claimed", cards=CARDS, current="新标题"
            )
        self.assertEqual(next(iter(self.journal.rows.values()))["signal"], "missed_reward")

    def test_evidence_failure_does_not_break_daily(self):
        with patch("apps.terra.preview", side_effect=OSError):
            self.record()
        self.assertEqual(self.journal.errors, {"OSError"})
        self.assertIsNone(learn.CURRENT.get())
