"""Post-action evidence, no game or OS inputs. Clocks and captures are local fixtures."""

import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

from apps.action_retry import RULES, ActionRetry, same_control
from apps.field_route import traverse
from apps.starrail.agent import Step
from apps.starrail.live import run_task
from ext_intf.control import Receipt
from tests.test_daily_automation import route
from tests.test_local_agent import obs
from tests.test_visual_control import frame, np


def exposure(i, game="starrail", image=None):
    ts = i * 500_000_000
    return replace(frame(i, game=game), captured_ns=ts, ready_ns=ts, received_ns=ts, pixels=image)


def sent(f, cmd):
    return Receipt(f.session_id, f.frame_id, "reviewed_click", f.ready_ns + 1, False)


class RetryTests(TestCase):
    def test_all_games_have_bounded_non_transferable_budgets(self):
        self.assertEqual(set(RULES), {"starrail", "wuthering", "genshin", "nte", "zzz"})
        for game, rules in RULES.items():
            for action, rule in rules.items():
                with self.subTest(game=game, action=action):
                    retry = ActionRetry(game, action, 0)
                    decisions = []
                    for i in range(1, 50):
                        f = exposure(i, game)
                        outcome = retry.sample(f, same=True)
                        if outcome != "wait":
                            decisions.append(outcome)
                        if outcome == "retry":
                            self.assertEqual(retry.sample(f, same=True), "wait")
                            retry.sent(f.captured_ns + 1)
                            with self.assertRaises(ValueError):
                                retry.sent(f.captured_ns + 2)
                    self.assertEqual(decisions.count("retry"), rule.retries)
                    self.assertEqual(decisions[-1], "exhausted")
                    self.assertEqual(retry.failures, 3)

    def test_wait_duplicate_missing_frame_session_and_same_page_success(self):
        retry = ActionRetry("starrail", "OPEN_BUILD", 0, session="session")
        self.assertEqual(retry.sample(exposure(4), same=True, waiting=True), "wait")
        self.assertEqual(retry.sample(exposure(5), same=True), "wait")
        self.assertEqual(retry.sample(exposure(5), same=True), "stale")
        self.assertEqual(retry.sample(exposure(7), same=True), "wait")
        with self.assertRaises(ValueError):
            retry.sample(replace(exposure(8), session_id="other"), same=True)
        self.assertEqual(retry.sample(exposure(8), same=True, reached=True), "done")
        self.assertEqual(retry.sample(exposure(9), same=True), "wait")
        self.assertEqual(retry.failures, 0)

    def test_unknown_claim_toggle_and_pending_cannot_repeat(self):
        for game, rules in RULES.items():
            for action in (
                "claim",
                "pay",
                "mark",
                "toggle",
                "open_box",
                "unknown",
                next(iter(rules)),
            ):
                retry = ActionRetry(game, action, 0)
                for i in range(1, 28):
                    result = retry.sample(exposure(i, game), same=True, pending=action in rules)
                    self.assertNotEqual(result, "retry")
                self.assertEqual(retry.status, "exhausted")

    def test_starrail_rebinds_identical_tab_but_does_not_step_twice(self):
        task = route()
        task.phase = "daily"
        task.preview_review = Mock(return_value=None)
        task.step = Mock(
            side_effect=lambda o: (
                task.click(o, "OPEN_BUILD", "build_tab")
                if o.scene == "GUIDE_CATEGORIES"
                else Step("COMPLETE")
            )
        )
        camera, processor, ctrl = Mock(), Mock(), Mock()
        frames = [exposure(i) for i in range(1, 10)]
        camera.capture.side_effect = frames
        ctrl.perform.side_effect = sent

        async def recognize(f, **kwargs):
            o = obs("GUIDE_CATEGORIES" if f.frame_id <= 7 else "BUILD_PLAN", {}, "build_tab")
            o.frame = f
            return o

        processor.process = recognize
        result = asyncio.run(run_task(task, camera, processor, ctrl))
        self.assertEqual(result.intent, "COMPLETE")
        self.assertEqual(task.step.call_count, 2)
        self.assertEqual([a.args[0].frame_id for a in ctrl.perform.call_args_list], [2, 7])
        for a in ctrl.perform.call_args_list:
            self.assertEqual(a.args[0].frame_id, a.args[1].frame_id)


@skipIf(np is None, "visual dependencies")
class MenuIntegration(TestCase):
    def setUp(self):
        self.image = np.zeros((1080, 1920, 4), np.uint8)
        self.image[:, ::4, :3] = 255
        self.image.flags.writeable = False

    def test_changed_or_empty_control_refused(self):
        flat = np.zeros_like(self.image)
        self.assertFalse(same_control(flat, flat, (36, 96)))
        self.assertFalse(same_control(self.image, flat, (36, 96)))
        self.assertTrue(same_control(self.image, self.image, (36, 96)))

    def test_field_tab_rebinds_new_frame_and_separate_trace(self):
        for game, page, point in (
            ("wuthering", "GUIDE", (36, 96)),
            ("genshin", "BOOK", (145, 170)),
        ):
            with (
                self.subTest(game=game),
                TemporaryDirectory() as td,
                patch("apps.field_route.FrameCapture") as capture,
                patch("apps.field_route.InputController") as control,
                patch("apps.field_route.target_matches", return_value=True),
                patch("apps.field_route.model_view", return_value=True),
            ):
                frames = iter(exposure(i, game, self.image) for i in range(1, 16))
                current = []

                def read(current=current, frames=frames):
                    current.append(next(frames))
                    return current[-1]

                capture.return_value.__enter__.return_value.read.side_effect = read
                controller = control.return_value.__enter__.return_value
                controller.perform.side_effect = sent
                model = Mock(game=game, version="fixture")
                model.match.side_effect = lambda im, name, *a, page=page, current=current: (
                    name == (page if len(current) <= 7 else "PAGE")
                )
                model.daily.return_value = {"verified": True}
                root = Path(td) / "navigation"
                f = traverse(
                    Obj(game=game, monitor="demo"),
                    (42, 81, 12.345),
                    model,
                    [(page, point), ("DAILY", None)],
                    root,
                )
                self.assertEqual(f.frame_id, 11)
                self.assertEqual(
                    [c.args[0].frame_id for c in controller.perform.call_args_list], [2, 7]
                )
                self.assertTrue((root / "01-retry-1/events.jsonl").is_file())

    def test_nte_event_requires_new_gate_pair_then_rechecks_destination(self):
        from apps.nte.session import Session

        ctrl, camera, vision = Mock(), Mock(), Mock()
        ctrl.perform.side_effect = sent
        camera.read.side_effect = [exposure(i, "nte", self.image) for i in range(3, 11)]
        vision.read.side_effect = ["PHONE"] * 6 + ["EVENT_UNKNOWN"] * 2
        first, second = [exposure(i, "nte", self.image) for i in (1, 2)]
        w = first.window
        s = Session(
            camera, ctrl, vision, (w.pid, w.hwnd, w.process_started, w.monitor, w.display_key)
        )
        s.pair = first, second
        gate = Mock()
        gate.locator.current = "world.PHONE"
        gate.locator.config.views = {"world.PHONE": Obj(edges=["world.EVENT_UNKNOWN"])}
        gate.locator.request.fps = 10000
        gate.last = Obj(scene="PHONE")

        def inspect(*a, **kw):
            gate.last.scene = "PHONE" if ctrl.perform.call_count == 1 else "EVENT_UNKNOWN"
            return "verified"

        gate.inspect = AsyncMock(side_effect=inspect)
        s.gate = gate
        s.submit("event", (774, 233))
        self.assertEqual(s.observe(5, expected=("EVENT_UNKNOWN",)), "EVENT_UNKNOWN")
        self.assertEqual([a.args[0].frame_id for a in ctrl.perform.call_args_list], [2, 8])
        self.assertEqual(gate.sent.call_count, 2)
        self.assertIsNone(s.receipt)
