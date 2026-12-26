"""Read-only fixtures for post-run verification, independent of local game files."""

import asyncio
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

from apps.starrail.live import run_task
from apps.starrail.signin import lookup

from tests.test_daily_automation import route
from tests.test_local_agent import obs
from visual_processing.games.relic_model import Classifier
from visual_processing.games.relic_ocr import reconcile
from visual_processing.games.starrail import travel_log


class TravelDialog(TestCase):
    def setUp(self):
        self.task = route()
        self.task.phase, self.task.closing_build = "to_guide", True
        self.report = {
            "signin": "unverified",
            "pending": None,
            "review": ["needs_calibration_open_signin"],
        }
        self.task.snapshot.update(core_verified=True, rewards=self.report)
        self.menu = obs("PHONE", {}, "events", "guide")
        self.menu.elements[0]["label"] = "旅情事记"

    def page(self, names, detail=False):
        result = obs("UNKNOWN", {})
        lines = Mock()
        lines.read.return_value = ""
        lines.line.return_value = "旅情事记"
        lines.candidates.side_effect = [names, ["巡星之礼"] if detail else []]
        lines.lines = {
            f"travel.entry.{i}": {
                "text": text,
                "accepted": True,
                "box": (20, 30, 60, 80),
            }
            for i, text in enumerate(names)
        }
        with (
            patch("visual_processing.games.starrail.menu_lines", return_value=lines),
            patch("visual_processing.games.starrail._event_actions"),
        ):
            self.assertTrue(asyncio.run(travel_log(SimpleNamespace(result=result))))
        return result

    def test_same_entry_only_once_skip_unverified_slot(self):
        self.assertEqual(self.task.step(self.menu).intent, "OPEN_EVENTS")
        self.assertEqual(self.task.step(self.page(["巡星之礼"])).intent, "OPEN_GIFT_EVENT")
        self.assertEqual(self.task.step(self.page(["巡星之礼"], True)).intent, "CLOSE_EVENTS")
        self.assertEqual(self.task.step(self.menu).intent, "OPEN_GUIDE")
        self.assertEqual(self.report["signin"], "unverified")
        self.assertEqual(self.task.snapshot["incidents"][0]["kind"], "signin")

    def test_duplicate_or_missing_names_are_not_proof_of_absence(self):
        for names in ([], ["其他活动"], ["巡星之礼"] * 2):
            page = self.page(names)
            self.assertFalse(page.elements)
            self.assertEqual(page.facts["signin"], "unverified")

    def test_menu_does_not_interrupt_an_open_receipt(self):
        self.report["pending"] = "claim_signin"
        self.assertIsNone(self.task.step(self.menu).command)
        self.assertNotIn("signin_evidence", self.report)

    def test_lookup_once_discard_initial_pair_match_new_name_and_verify(self):
        self.task.phase = "events"
        advisor, camera, processor, control = Mock(), Mock(), Mock(), Mock()
        advisor.review.return_value = dict(
            choice="observe", scene="TRAVEL_LOG", reason="当期签到「星海相约」见 hsr.hoyoverse.com"
        )
        pairs = [obs("TRAVEL_LOG", {"activity": "其他"}, "travel_entry", n=i) for i in range(1, 5)]
        for item in pairs:
            item.elements[0]["label"] = "星海相约"
        camera.capture.side_effect = [item.frame for item in pairs]
        processor.process = AsyncMock(side_effect=pairs)
        asyncio.run(run_task(self.task, camera, processor, control, advisor=advisor, max_steps=1))
        advisor.review.assert_called_once()
        self.assertEqual(advisor.review.call_args.kwargs["issues"], ["check_signin_name"])
        self.assertEqual(control.perform.call_args.args[0].frame_id, 4)
        self.assertEqual(self.task.phase, "event_detail")
        self.task.finished = False  # max_steps ends this isolated dispatch
        self.assertFalse(lookup(self.task, pairs[-1], advisor))
        page = obs("TRAVEL_LOG", dict(activity="星海相约", signin="claimable"), "signin_today")
        self.assertEqual(self.task.step(page).intent, "CLAIM_SIGNIN")
        self.assertEqual(self.report["pending"], "claim_signin")
        self.assertEqual(self.task.step(obs("REWARDS", {}, "dismiss")).intent, "DISMISS_SIGNIN")
        self.assertEqual(
            self.task.step(obs("TRAVEL_LOG", dict(activity="星海相约"))).intent, "CLOSE_EVENTS"
        )
        self.assertEqual(self.report["signin"], "claimed")
        self.assertIsNone(self.report["pending"])
        self.assertEqual(self.report["claims"], ["claim_signin"])

    def test_unrelated_claim_and_confirm_are_not_a_signin(self):
        self.task.phase = "events"
        page = obs("TRAVEL_LOG", dict(activity="消费返利", signin="claimable"), "signin_today")
        self.assertEqual(self.task.step(page).intent, "CLOSE_EVENTS")
        self.assertEqual(self.report["signin"], "unverified")
        self.task.phase = "signin_result"
        self.report.update(pending="claim_signin", signin_activity="巡星之礼")
        self.assertEqual(self.task.step(obs("UNKNOWN", {}, "confirm")).intent, "REVIEW")
        self.assertEqual(self.report["pending"], "claim_signin")

    def test_receipt_must_match_event_and_day_no_repeat(self):
        for after, expected in (
            (dict(activity="巡星之礼", signin="claimable", signin_day=3), "REVIEW"),
            (dict(activity="巡星之礼", signin="claimed", signin_day=2), "REVIEW"),
            (dict(activity="其他", signin="claimed", signin_day=3), "REVIEW"),
            (dict(activity="巡星之礼", signin="claimed", signin_day=3), "CLOSE_EVENTS"),
        ):
            task = route()
            task.phase = "events"
            task.snapshot.update(core_verified=True, rewards=dict(signin="unverified"))
            page = obs(
                "TRAVEL_LOG",
                dict(activity="巡星之礼", signin="claimable", signin_day=3),
                "signin_today",
            )
            self.assertEqual(task.step(page).intent, "CLAIM_SIGNIN")
            self.assertEqual(task.step(obs("TRAVEL_LOG", after)).intent, expected)
            self.assertEqual(
                task.snapshot["rewards"]["signin"] == "claimed", expected == "CLOSE_EVENTS"
            )


class RelicEvidence(TestCase):
    def test_rescue_requires_independent_class_and_margin(self):
        for text_score, guess, margin, accepted in (
            (0.99, "A", 0.15, True),
            (0.92, "A", 0.15, False),
            (0.99, "B", 0.15, False),
            (0.99, "A", 0.01, False),
        ):
            with self.subTest(text_score=text_score, guess=guess, margin=margin):
                facts = {
                    "slot": "手部",
                    "level": 0,
                    "main": "攻击力6",
                    "substats": [],
                    "set": None,
                }
                model = Mock(spec=Classifier)
                model.predict.return_value = (
                    dict(facts, set=guess),
                    {"set": (0.87, margin)},
                )
                words = {
                    "slot_level": "手部+0",
                    "stats": ["攻击力6"],
                    "set": "A",
                    "scores": {"set": text_score},
                }
                self.assertFalse(reconcile(facts, words, model, None, 0))
                self.assertEqual(facts["set"], "A" if accepted else None)

    def test_conflicting_slot_reads_must_not_complete_details(self):
        model = Mock(spec=Classifier)
        facts = {
            "slot": None,
            "level": None,
            "main": "攻击力6",
            "substats": [],
            "set": None,
        }
        words = {
            "slot_level": "脚部+0",
            "slot_check": "手部+0",
            "stats": ["攻击力6"],
            "set": "A",
            "scores": {"set": 0.99, "slot_level": 0.96, "slot_check": 0.99},
        }
        self.assertIn("slot_level", reconcile(facts, words, model, None, 0))
        model.predict.assert_not_called()
        self.assertIsNone(facts["slot"])
