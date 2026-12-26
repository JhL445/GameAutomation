"""Post-update NTE checks. No windows, live inputs or model calls."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.claude_transport import ReadDeadline
from apps.nte.session import Session, authorized_page
from apps.recovery import Supervisor
from ext_intf.control import Receipt
from tests.test_observation import sample


class Navigation(TestCase):
    def test_restart_before_first_payment_keeps_city_receipts_only(self):
        from apps.nte.city import city_memory
        from ext_intf import LaunchError

        old = dict(
            game="nte",
            account="a",
            day="day",
            package="v",
            node="combat",
            gallery_step="arena",
            batch=1,
            spent=0,
            ledger=[],
            target=dict(book_verified=True),
            present_count=3,
            income_confirmed=True,
        )
        self.assertEqual(
            city_memory(old, "a", "day", "v"), dict(present_count=3, income_confirmed=True)
        )
        for block in (
            dict(pending="claim_80"),
            dict(claim_evidence={"frame": 1}),
            dict(spent=80),
            dict(ledger=[{}]),
            dict(package="other"),
            dict(active_hp="low"),
        ):
            with self.assertRaises(LaunchError):
                city_memory({**old, **block}, "a", "day", "v")

    def bind(self, reply, image=None):
        # The scene starts at the last settled gallery reward. Force the
        # pre-fix VP miss, even if the local model now recognizes this HUD.
        trigger = sample(235, game="nte", pixels=image)
        w = trigger.window
        s = Session(
            Mock(),
            Mock(),
            Mock(),
            (w.pid, w.hwnd, w.process_started, w.monitor, w.display_key),
            processor=Mock(),
            state={"node": "daily", "spent": 200, "boxes": 0},
        )
        s.guard = Mock()
        s.gate.locator.current = "pay.GALLERY_REWARD"
        s.gate.expected = frozenset(("WORLD", "DOOR"))
        s.supervisor = Supervisor("nte", Mock(), owned=True)
        s.supervisor.advisor.review.return_value = reply
        s.review = s.supervisor.window("pay.GALLERY_REWARD")
        s.review.enable(s.controller)
        self.assertTrue(
            s.review.ask(trigger, "timeout", scene="UNKNOWN", expected=("WORLD", "DOOR"))
        )
        s.vision.read.return_value = "UNKNOWN"
        s.controller.perform.side_effect = lambda f, cmd: Receipt(
            f.session_id, f.frame_id, cmd.operation, f.ready_ns + 1, False
        )
        return s

    def continue_daily(self, s, frames):
        from apps.nte.evidence import FailureWindow

        s.camera.read.side_effect = frames
        expected = ("WORLD", "DOOR")
        with patch.object(
            s.gate, "inspect", side_effect=AssertionError("VP vetoed external scene")
        ):
            self.assertEqual(
                s._observe(5, expected, None, False, FailureWindow(s, expected)), "WORLD"
            )
        self.assertEqual(s.gate.locator.current, "world.WORLD")
        self.assertEqual(s.gate.last.facts, {})
        self.assertEqual(s.review.gate.delegation.audit["local_scenes"], ["UNKNOWN", "UNKNOWN"])
        s.submit("recheck", "nte_guide")
        s.controller.perform.assert_called_once()
        self.assertEqual(s.controller.perform.call_args.args[1].operation, "nte_guide")
        self.assertIn("CITY_POINTS", s.gate.expected)
        self.assertEqual((s.state["spent"], s.state["boxes"]), (200, 0))
        s.supervisor.advisor.review.assert_called_once()

    def test_authority_is_bound_to_node_window_and_unsettled_actions(self):
        s = self.bind({"choice": "rejoin", "scene": "WORLD"})
        f = sample(236, game="nte")
        for frame, expected, pending in (
            (f, ("BOXES",), None),
            (f, ("WORLD",), "claim_80"),
            (replace(f, session_id="new"), ("WORLD",), None),
            (replace(f, window=replace(f.window, hwnd=99)), ("WORLD",), None),
            (replace(f, input_ready=False), ("WORLD",), None),
            (replace(f, captured_ns=1), ("WORLD",), None),
        ):
            self.assertIsNone(authorized_page(s.review, frame, expected, pending))
        self.continue_daily(s, [f, sample(237, game="nte")])

    def test_no_award_or_ledger_by_declaration(self):
        s = self.bind({"choice": "rejoin", "scene": "WORLD"})
        for page in ("DAILY_DONE", "PASS_DONE", "BOXES", "GALLERY_REWARD", "FIGHT", "PAY"):
            s.review.gate.result["scene"] = page
            s.review.gate.delegation.audit["expected"] = [page]
            self.assertIsNone(authorized_page(s.review, sample(236, game="nte"), (page,), None))


class PatchFlow(TestCase):
    def test_previous_gifts_survive_version_change(self):
        from apps.nte.city import city_memory

        before = dict(
            game="nte",
            day="2026-12-23",
            account="test",
            package="1.6.9",
            present_count=2,
            approved_present={"name": "妮夏", "item": "blue_bag"},
        )
        after = city_memory(before, "test", before["day"], "2.0.0")
        self.assertEqual(after, {"present_count": 2})

    def test_timers(self):
        record = {}
        clock = ReadDeadline(0, 65, record)
        clock.check(27.6, True)
        clock.check(45, False)
        with self.assertRaises(TimeoutError):
            clock.check(53, False)
        self.assertEqual(record["timeout_stage"], "decision")
        with self.assertRaises(TimeoutError):
            ReadDeadline(0, 65, record).check(40, False)
        self.assertEqual(record["timeout_stage"], "image")

    def test_official_update_only_once_then_launch(self):
        from ext_intf.nte_launch import advance

        inputs = Mock()
        camera = Mock()
        notify = Mock()
        camera.read.side_effect = [sample(i, game="nte_launcher") for i in range(8)]
        with (
            patch("ext_intf.nte_launch.launcher_profile"),
            patch(
                "ext_intf.nte_launch.button_label",
                side_effect=["开始更新"] * 3 + ["更新中", ""] + ["开始游戏"] * 2,
            ),
            patch("ext_intf.windows.find_pid", return_value=None),
            patch("ext_intf.windows.find_window", return_value=None),
            patch("visual_processing.WindowsOCR"),
            patch("ext_intf.frame_capture.FrameCapture") as capture,
            patch("ext_intf.control.InputController") as control,
        ):
            control.return_value.__enter__.return_value = inputs
            capture.return_value.__enter__.return_value = camera
            advance(Mock(), notify=notify)
        self.assertEqual([c.args[0].frame_id for c in inputs.click.call_args_list], [1, 6])
        notify.assert_called_once_with("UPDATING")

    def test_refill_resume_has_no_use_action(self):
        from apps.nte.refill import reconcile_gallery

        state = dict(
            refill_source="RESERVE",
            quantity=52,
            balance=148,
            stock_before=251,
            pending="refill",
            spent=0,
        )
        port = Mock()
        port.s.observe.return_value = "RESERVE"
        port.balance.return_value = 201
        with patch("apps.nte.refill.supply", return_value=(199, 160)):
            reconcile_gallery(port, state, state.update)
        self.assertIsNone(state["pending"])
        port.go.assert_called_once_with("cancel_supply", (324, 461), "GALLERY")
