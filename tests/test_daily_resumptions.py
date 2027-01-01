"""Regression tests for retained UI checkpoints. No live clients or personal traces."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from apps.starrail.route import DailyRoute
from apps.zzz.monitor import final_meter_review
from apps.zzz.resume import benefits_link
from tests.test_local_agent import obs
from visual_processing.games.field_steps import Steps
from visual_processing.games.zzz_disc import power


class Patrol(TestCase):
    def test_short_red_two_digit_result(self):
        image = np.zeros((1080, 1920, 4), dtype=np.uint8)
        image[1020:1040, 1088:1097, 0] = 240
        image[1020:1037, 1114:1121, 2] = 230
        image[1020:1037, 1125:1132, 2] = 230
        image[1020:1037, 1140:1178, :3] = 255

        class Reader:
            async def read(self, area, *, scale, threshold, invert):
                return [SimpleNamespace(text="20/6020/60")]

        self.assertEqual(power(image, "RESULT", Reader()), 20)
        image[1020:1037, 1125:1132, 2] = 0
        self.assertIsNone(power(image, "RESULT", Reader()))

    def test_escalation_allows_only_last_meter_reconciliation(self):
        row = dict(
            disposition="escalate",
            state="review",
            active="disc",
            retained=True,
            farm_pending=True,
            daily_verified=True,
            pending=dict(intent="opening_attack", receipt=dict(state="SENT")),
            failure=dict(
                last_observation=dict(scene="DISC_RESULT", reason="inspect_verified_drops_only")
            ),
            external_reviews=[dict(choice="escalate", scene="DISC_RESULT")],
            campaign=dict(cost=60, planned=5, observed=dict(power=80, rounds=4)),
        )
        self.assertTrue(final_meter_review(row))
        for key, value in (
            ("retained", False),
            ("pending", None),
            ("daily_verified", False),
            ("external_reviews", []),
            ("active", "material"),
        ):
            self.assertFalse(final_meter_review(dict(row, **{key: value})))
        for key, value in (("power", 120), ("power", 59), ("rounds", 3)):
            copy = deepcopy(row)
            copy["campaign"]["observed"][key] = value
            self.assertFalse(final_meter_review(copy))

    def test_only_completed_benefits_and_mail_can_bridge_world(self):
        before = dict(result="WORLD", result_frame=10)
        current = dict(scene="WORLD", intent="open_daily", command={"operation": "f2"}, pair=19)
        extras = dict(
            signin="claimed",
            mail="empty",
            events=[
                dict(step="zzz_benefits", task="signin", frames=[11, 12]),
                dict(step="returned", task="signin", frames=[13, 14]),
                dict(step="escape", task="mail", frames=[15, 16]),
                dict(step="returned", task="mail", frames=[17, 18]),
            ],
        )
        self.assertTrue(benefits_link(before, current, extras))
        self.assertFalse(benefits_link(before, current, dict(extras, mail="submitted_unverified")))
        self.assertFalse(benefits_link(before, dict(current, pair=20), extras))
        extras["events"][2]["frames"] = [15, 17]
        self.assertFalse(benefits_link(before, current, extras))


class Cavern(TestCase):
    def setUp(self):
        self.task = t = DailyRoute(dict(stage="示例", difficulty="VI", target="目标"))
        t.phase, t.origin, t.expected_count, t.runs = "stage", "侵蚀隧洞", 4, 5
        self.o = obs(
            "STAGE",
            dict(
                stage="示例",
                difficulty="VI",
                origin=t.origin,
                runs=5,
                cost=200,
                power=dict(current=211, cap=300, reserve=0),
            ),
            "challenge",
            n=5,
        )
        self.d = dict(
            intent="INCREASE_RUNS",
            phase="stage",
            delivery="sent_unverified",
            operation="click_element",
            decision=dict(choice="control"),
            trigger_frame=dict(session_id=self.o.frame.session_id),
            completed_ns=self.o.frame.captured_ns - 1,
        )
        t.snapshot.update(
            run_selector=dict(current=3, expected=4, target=5), incidents=[dict(delegation=self.d)]
        )

    def test_external_final_increment_no_repeat(self):
        self.assertTrue(self.task.reconcile_selector(self.o))
        self.assertEqual(self.task.step(self.o).intent, "OPEN_TEAM")
        self.assertEqual(self.task.snapshot["pending_battle"]["cost"], 200)

    def test_no_admission_without_receipt_or_matching_amount(self):
        self.d["completed_ns"] = self.o.frame.captured_ns
        self.assertFalse(self.task.reconcile_selector(self.o))
        self.d["completed_ns"] -= 1
        self.o.facts["cost"] = 160
        self.assertFalse(self.task.reconcile_selector(self.o))
        self.o.facts["cost"] = 200
        self.d["trigger_frame"]["session_id"] = "different"
        self.assertFalse(self.task.reconcile_selector(self.o))

    def test_resume_cannot_refill_or_increment(self):
        self.assertTrue(self.task.reconcile_selector(self.o))
        self.task.snapshot["selector_resume"] = True
        self.o.facts["power"]["current"] = 199
        self.assertEqual(self.task.step(self.o).intent, "REVIEW")


class Radio(TestCase):
    def test_translucent_terminal_only(self):
        from visual_processing.games.field_steps import patch

        steps = Steps.__new__(Steps)
        steps.game = "wuthering"
        image = np.zeros((1080, 1920, 3), np.uint8)
        image[:120, :300] = np.random.default_rng(4).integers(
            12, 200, (120, 300, 3), dtype=np.uint8
        )
        rect = (45, 19, 104, 39)
        reference = patch(image, rect).copy()
        image[:120, :300] += 10
        steps.pages = {"wu_terminal": ("menu", {}, {rect: reference})}
        self.assertEqual(steps.identify(image), "wu_terminal")
        steps.pages = {"wu_max": ("pass", {}, {rect: reference})}
        self.assertIsNone(steps.identify(image))
        steps.pages = {"wu_terminal": ("menu", {}, {rect: reference})}
        image[:120, :300] = 0
        self.assertIsNone(steps.identify(image))
