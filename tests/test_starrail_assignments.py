"""Synthetic observations only. No game, input driver, Claude or private recordings."""

import asyncio
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from apps.starrail.agent import Step
from apps.starrail.assignments import Cycle, eligible, visit_phone
from apps.starrail.live import run_task
from apps.starrail.monitor import _remember
from apps.starrail.planning import reward_line
from apps.starrail.route import DailyRoute
from ext_intf import LaunchError
from tests.test_daily_route import STRATEGY, daily
from tests.test_local_agent import obs
from visual_processing.games.starrail_assignments import Board, read, same_work

PHONE = Board("phone")
FULL = Board("ready", None, 4)
RUNNING = Board("running", 0, 4)
ITEMS = Board("items")
UNKNOWN = Board("unknown")


def phone(i=1):
    reading = obs("PHONE", {}, "assignments", "nameless_honor", n=i)
    reading.elements[0].update(label="委托", red_badge=False)
    reading.elements[1].update(label="无名勋礼")
    return reading


def route():
    task = DailyRoute(STRATEGY)
    task.snapshot["daily"] = daily()
    task.phase = "phone"
    return task


def fingerprints():
    rng = np.random.default_rng(13)
    return tuple(rng.integers(0, 256, (91, 88, 3), dtype=np.uint8) for _ in range(4))


class CycleTests(TestCase):
    def setUp(self):
        reader = patch("apps.starrail.assignments.read", side_effect=lambda x: x)
        reader.start()
        self.addCleanup(reader.stop)
        crop = patch("apps.starrail.assignments.icons", return_value=fingerprints())
        self.crop = crop.start()
        self.addCleanup(crop.stop)
        self.cycle = Cycle()

    def step(self, *pages):
        return [self.cycle.advance(b, b) for b in pages]

    def test_single_claim_and_ack_despite_animation(self):
        self.assertEqual(
            self.step(PHONE, PHONE, FULL, FULL, UNKNOWN, ITEMS, ITEMS, RUNNING, PHONE),
            ["open", None, "collect", None, None, "ack", None, "back", "done"],
        )
        r = self.cycle.report()
        self.assertEqual(r["status"], "claimed_running")
        self.assertFalse(r["pending"])
        self.assertEqual(r["hours_after"], 0)
        task = route()
        task.snapshot["rewards"] = {"signin": "checked", "assignments": r}
        days = {}
        _remember(days, task.snapshot)
        self.assertTrue(days[task.snapshot["game_day"]]["assignments"]["receipt_seen"])
        self.assertIn("委托 已领并自动续派 4/4", reward_line(task.snapshot["rewards"]))

    def test_already_running_does_not_claim_or_edit(self):
        self.assertEqual(self.step(PHONE, RUNNING, PHONE), ["open", "back", "done"])
        self.assertEqual(self.cycle.status, "already_running")
        self.assertFalse(self.cycle.receipt_seen)

    def test_missing_popup_or_changed_work_is_not_success(self):
        for case in ("popup", "icons", "count"):
            with self.subTest(case=case):
                c = self.cycle = Cycle()
                self.step(PHONE, FULL)
                if case != "popup":
                    self.step(ITEMS)
                if case == "icons":
                    self.crop.return_value = self.crop.return_value[::-1]
                self.assertEqual(
                    self.step(Board("running", 0, 3 if case == "count" else 4), PHONE),
                    ["back", "done"],
                )
                self.assertTrue(c.pending)
                self.assertEqual(c.status, "running_unverified")

    def test_unknown_dialog_and_incomplete_board_never_authorize_click(self):
        self.step(PHONE)
        self.assertIsNone(self.cycle.advance(FULL, UNKNOWN))
        self.assertEqual(self.step(Board("ready"), Board("ready", 1, 0), ITEMS), [None] * 3)
        self.assertFalse(self.cycle.leave_if_board(UNKNOWN, UNKNOWN))
        self.assertFalse(self.cycle.leave_if_board(ITEMS, ITEMS))
        self.assertTrue(self.cycle.leave_if_board(Board("board"), Board("board")))
        self.assertEqual(self.step(FULL, PHONE), [None, "done"])
        self.assertEqual(self.cycle.status, "unverified")

    def test_failure_to_open_popup_is_not_a_retry(self):
        self.step(PHONE, FULL)
        self.assertEqual(self.step(FULL, FULL), [None, None])
        self.assertTrue(self.cycle.leave_if_board(FULL, FULL))
        self.assertTrue(self.cycle.pending)

    def test_mocked_delivery_uses_only_new_frames_and_records_all_steps(self):
        w = NS(
            hwnd=4,
            pid=5,
            process_started=6,
            display_key="primary",
            is_foreground=True,
            is_minimized=False,
            client_size=(1920, 1080),
            game="starrail",
        )

        def make(i, b):
            return NS(
                window=w,
                session_id="a",
                frame_id=i,
                captured_ns=i * 500_000_000,
                input_ready=True,
                origin="WGC",
                pixels=b,
                reference_size=None,
            )

        task = route()
        camera, ctrl, note = Mock(), Mock(), Mock()
        pages = [
            PHONE,
            PHONE,
            UNKNOWN,
            FULL,
            FULL,
            UNKNOWN,
            ITEMS,
            ITEMS,
            RUNNING,
            RUNNING,
            PHONE,
            PHONE,
        ]
        camera.capture.side_effect = [make(i, b) for i, b in enumerate(pages, 1)]

        def deliver(_, cmd, purpose):
            return NS(
                state="SENT",
                session_id=cmd.session_id,
                frame_id=cmd.frame_id,
                completed_ns=cmd.captured_ns,
            )

        with (
            patch("apps.daily_extras.Trace") as trace,
            patch("apps.starrail.assignments.atomic"),
        ):
            trace.return_value.send.side_effect = deliver
            visit_phone(task, camera, ctrl, None, note, make(0, PHONE))
        report = task.snapshot["rewards"]["assignments"]
        self.assertEqual(report["status"], "claimed_running")
        self.assertEqual([e.get("sent") for e in report["events"]], [2, 5, 8, 10, None])
        self.assertEqual(
            [c.args[1].operation for c in trace.return_value.send.call_args_list],
            ["click_element"] * 3 + ["escape"],
        )
        self.assertEqual(note.call_args.kwargs["assignment"]["phase"], "finished")
        self.assertFalse(eligible(task, phone()))
        ctrl.perform.assert_not_called()

    def test_lost_focus_aborts_before_input(self):
        frame = phone().frame
        camera, ctrl = Mock(), Mock()
        from dataclasses import replace

        camera.capture.return_value = replace(
            frame, window=replace(frame.window, is_foreground=False)
        )
        with patch("apps.starrail.assignments.atomic"), self.assertRaises(LaunchError):
            visit_phone(route(), camera, ctrl, None, Mock(), frame)
        ctrl.perform.assert_not_called()


class PhoneTests(TestCase):
    def test_gate_and_unreadable_pixels(self):
        task = route()
        menu = phone()
        self.assertTrue(eligible(task, menu))
        for field in ("pending", "trial", "refresh_only"):
            setattr(task, field, True)
            self.assertFalse(eligible(task, menu))
            setattr(task, field, False)
        task.snapshot["daily"] = daily(400)
        self.assertFalse(eligible(task, menu))
        task.snapshot["daily"] = daily()
        task.snapshot["rewards"] = {"pending": "claim_battle_pass"}
        self.assertFalse(eligible(task, menu))
        self.assertEqual(read(np.zeros((720, 1280, 3), np.uint8)), UNKNOWN)
        self.assertEqual(read(np.zeros((1080, 1920, 3), np.uint8)), UNKNOWN)

    def test_entire_row_may_move_but_not_individual_items(self):
        before = fingerprints()
        after = tuple(np.roll(x, 3, axis=0) for x in before)
        self.assertTrue(same_work(before, after))
        self.assertFalse(same_work(before, (before[0], *after[1:])))
        self.assertFalse(same_work(before, after[::-1]))

    def test_fresh_pair_required_before_next_parent_step(self):
        task = route()
        task.step = Mock(return_value=Step("COMPLETE"))
        menus = [phone(n) for n in range(1, 5)]
        processor, camera, control = Mock(), Mock(), Mock()
        camera.capture.side_effect = [m.frame for m in menus]
        processor.process = AsyncMock(side_effect=menus)

        def visit(task, *args):
            task.snapshot["rewards"] = {"assignments": {"status": "already_running"}}

        with patch("apps.starrail.assignments.visit_phone", side_effect=visit) as stub:
            asyncio.run(run_task(task, camera, processor, control, owned=True, max_steps=1))
        stub.assert_called_once()
        self.assertIs(stub.call_args.args[-1], menus[1].frame)
        task.step.assert_called_once_with(menus[3])
        control.perform.assert_not_called()
