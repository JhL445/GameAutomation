"""Metadata, visual evidence and read-only decisions. No real input or game."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

from ext_intf import Frame, LaunchError, WindowInfo
from visual_processing import Observation, TextLine, observe
from ext_intf.__main__ import observe_frames
from ext_intf.control import Receipt
from ext_intf.feedback import wait_for_scene
from visual_processing.games import starrail as rail
from visual_processing.games.starrail_daily import (
    ACTIVITY,
    REFRESH,
    REFRESH_TEXT,
    TRACK_END,
    card_spans,
    parse_progress,
)
from scripts.review_daily import review
from scripts import probe_starrail

try:
    import cv2
    import numpy as np
except ImportError:
    np = None

BOUNDS = (-1920, 180, 0, 1260)
WIN = WindowInfo(
    pid=23,
    hwnd=42,
    thread_id=1,
    process_started=1.2,
    window_class="UnityWndClass",
    title="game",
    window_rect=BOUNDS,
    client_rect=BOUNDS,
    dpi=96,
    is_foreground=True,
    is_minimized=False,
    is_maximized=False,
    has_frame=False,
    game="starrail",
    monitor="DISPLAY2",
    client_size=(1920, 1080),
    dpi_scale=1.0,
    window_mode="fullscreen_like",
    mode_reason="test",
)


def sample(n=1, pixels=None, **window):
    now = time.perf_counter_ns()
    if pixels is None:
        pixels = SimpleNamespace(shape=(1080, 1920, 4))
    return Frame("run", n, replace(WIN, **window), now, now, now, pixels)


class FakeOCR:
    def __init__(self, values):
        self.values = values
        self.calls = []

    async def read(self, region, **options):
        self.calls.append(region.rect)
        return [
            value if isinstance(value, TextLine) else TextLine(value, region.rect)
            for value in self.values.get(region.rect, [])
        ]


class ObservationTest(TestCase):
    def test_cli_pairs_each_result_with_its_frame(self):
        ocr = FakeOCR({rail.HUD: ["状态效果 U"], rail.AREA: ["朝露公馆"]})
        args = SimpleNamespace(
            fps=2, count=2, brief=True, evidence=False, verbose=False, stream=False
        )
        with (
            patch("ext_intf.visual_interface.WindowsOCR", return_value=ocr),
            patch("ext_intf.visual_interface.FrameCapture") as capture,
        ):
            capture.return_value.read.side_effect = [sample(1), sample(2)]
            result = asyncio.run(observe_frames(SimpleNamespace(game="starrail"), args))
        self.assertEqual(result["state"], "OBSERVED")
        self.assertEqual([o["source"]["frame_id"] for o in result["observations"]], [1, 2])
        self.assertTrue(all(o["detail"] == "brief" for o in result["observations"]))

    def test_world_source_and_evidence_opt_in(self):
        frame = sample(is_foreground=False)
        ocr = FakeOCR(
            {
                rail.HUD: ["状态 效果 U"],
                rail.AREA: ["朝 露 公 馆"],
                (1810, 73, 1908, 115): ["•1 234ms"],
                (1825, 70, 1908, 119): ["234ms"],
            }
        )
        result = asyncio.run(observe(frame, ocr))
        data = result.as_dict()
        self.assertIs(frame, result.frame)
        self.assertEqual(data["facts"], dict(area="朝露公馆", latency_ms=234))
        self.assertEqual(data["source"]["client_rect"], BOUNDS)
        self.assertFalse(data["source"]["is_foreground"])
        self.assertNotIn("evidence", data)
        self.assertNotIn("pixels", json.dumps(data))
        trace = result.as_dict(evidence=True)["evidence"]
        self.assertEqual(trace["area"]["roi_client"], rail.AREA)

    def test_no_unverified_entry_or_conflicting_state(self):
        words = {rail.ENTRY: ["点击进入"], rail.HUD: ["状态效果"], rail.AREA: ["地点"]}
        conflict = asyncio.run(observe(sample(), FakeOCR(words)))
        self.assertEqual(conflict.scene, "UNKNOWN")
        self.assertEqual(conflict.elements, [])
        words = {rail.ENTRY: ["点击进入"], (1780, 265, 1880, 317): ["设置"]}
        entry = asyncio.run(observe(sample(), FakeOCR(words)))
        self.assertEqual(entry.scene, "ENTRY")
        self.assertEqual(entry.elements[0]["label"], "点击进入")

    def test_update_check_is_passive_loading(self):
        result = asyncio.run(observe(sample(), FakeOCR({rail.UPDATE_CHECK: ["正在检查数据更新"]})))
        self.assertEqual(result.facts["loading_text"], "正在检查数据更新")
        self.assertEqual(review(result.as_dict())["decision"], "WAIT")
        self.assertEqual(result.elements, [])

    def test_ocr_retries_use_pixel_evidence_and_optional_english(self):
        class Alternate(FakeOCR):
            available = True

            async def read(self, region, **options):
                if region.rect == rail.AREA and options.get("scale") == 4:
                    return [TextLine("朝露公馆", region.rect)]
                if options.get("language") == "en-US":
                    if not self.available:
                        raise LaunchError("OCR_UNAVAILABLE", "test")
                    return [TextLine("245ms", region.rect)]
                return await super().read(region, **options)

        ocr = Alternate(
            {rail.HUD: ["状态效果"], rail.AREA: ["朝露馆／"], (1825, 70, 1908, 119): ["2厶5ms"]}
        )
        result = asyncio.run(observe(sample(), ocr))
        self.assertEqual(result.facts, {"area": "朝露公馆", "latency_ms": 245})
        self.assertEqual(result.evidence["latency_en"]["options"]["language"], "en-US")
        ocr.available = False
        result = asyncio.run(observe(sample(), ocr))
        self.assertIsNone(result.facts["latency_ms"])
        self.assertEqual(result.status, "partial")

    def test_reject_unverified_layout_and_game_before_ocr(self):
        ocr = FakeOCR({})
        for changes in (
            dict(game="other"),
            dict(client_size=(1280, 720)),
            dict(window_mode="windowed"),
        ):
            with self.assertRaises(LaunchError):
                asyncio.run(observe(sample(**changes), ocr))
        self.assertEqual(ocr.calls, [])

    def test_progress_validation(self):
        self.assertEqual(parse_progress("进度0/120"), {"current": 0, "target": 120})
        for text in ("", "进度1/", "进度2/1", "进度0/0", "0/1", "进度O/1"):
            self.assertIsNone(parse_progress(text))

    def test_example_has_no_frames_and_can_be_consumed_without_ocr(self):
        path = Path(__file__).resolve().parents[1] / "docs/examples/starrail-observations.json"
        examples = json.loads(path.read_text(encoding="utf8"))
        results = [review(item) for item in examples]
        self.assertEqual(results[-1]["complete_with_claim_label"], ["登录游戏"])
        self.assertEqual(results[-1]["activity"]["current"], 0)
        self.assertTrue(results[-1]["clipped_card_visible"])
        self.assertIn("WAIT", [result["decision"] for result in results])
        examples[-1]["facts"]["tasks"][0]["progress"]["current"] = 0
        self.assertEqual(review(examples[-1])["decision"], "REVIEW")


@skipIf(np is None, "Optional visual dependencies")
class DailyTest(TestCase):
    def setUp(self):
        self.a = np.zeros((1080, 1920, 4), np.uint8)
        self.words = {
            rail.GUIDE: ["星际和平指南"],
            rail.DAILY: ["每日实训"],
            TRACK_END: ["500"],
            REFRESH: ["刷新时间 19 小时 40 分钟"],
        }
        self.f = sample(pixels=self.a)

    def add_cards(self):
        self.a[300:890, 230:1660] = 228
        # Shift the layout and leave a partial card on the right edge.
        self.a[403:774, 310:600] = 252
        self.a[774:880, 310:600] = 54
        self.a[403:774, 1618:1656] = 250
        self.a[774:880, 1618:1656] = 60
        self.words.update(
            {
                (315, 413, 472, 455): ["进 度 １／１"],
                (325, 467, 587, 575): ["登录", "游戏"],
                (423, 668, 525, 727): ["+ 100"],
                (399, 785, 550, 865): ["领取", "装饰文字"],
            }
        )

    def test_header_first_and_clipped_card(self):
        loading = asyncio.run(observe(self.f, FakeOCR(self.words)))
        self.assertEqual(loading.scene, "LOADING")
        self.assertNotIn("tasks", loading.facts)
        self.add_cards()
        self.assertEqual(card_spans(self.f), ([(310, 600)], True))
        detailed = asyncio.run(observe(self.f, FakeOCR(self.words)))
        (task,) = detailed.facts["tasks"]
        self.assertEqual(task["progress"], dict(current=1, target=1))
        self.assertEqual(task["title"], "登录游戏")
        self.assertEqual(task["button"], "领取")
        self.assertEqual(task["reward_activity"], 100)
        self.assertEqual(detailed.facts["refresh_in_minutes"], 1180)
        self.assertTrue(detailed.facts["clipped_card_visible"])
        self.assertIsNone(detailed.facts["activity"]["current"])
        self.assertEqual(detailed.status, "partial")

    def test_zero_requires_evidence_and_multiple_glyphs_are_not_zero(self):
        self.add_cards()
        cv2.ellipse(self.a, (341, 357), (5, 10), 0, 0, 360, (0, 0, 0, 255), 3)
        result = asyncio.run(observe(self.f, FakeOCR(self.words)))
        self.assertEqual(result.facts["activity"]["current"], 0)
        self.assertIn("activity.zero", result.evidence)
        self.a[349:365, 322:325] = 0
        multiple = asyncio.run(observe(self.f, FakeOCR(self.words)))
        self.assertIsNone(multiple.facts["activity"]["current"])

    def test_conflicting_actions_and_invalid_numbers_are_not_guessed(self):
        self.add_cards()
        self.words[(399, 785, 550, 865)] = ["领取", "前往"]
        self.words[ACTIVITY] = ["800"]
        self.words[REFRESH] = ["刷新时间21小时62分钟"]
        result = asyncio.run(observe(self.f, FakeOCR(self.words)))
        self.assertIsNone(result.facts["tasks"][0]["button"])
        self.assertIsNone(result.facts["activity"]["current"])
        self.assertIsNone(result.facts["refresh_in_minutes"])
        self.assertEqual(review(result.as_dict())["decision"], "REVIEW")

    def test_brief_mode_skips_card_ocr(self):
        self.add_cards()
        ocr = FakeOCR(self.words)
        summary = asyncio.run(observe(self.f, ocr, brief=True))
        self.assertEqual(summary.scene, "DAILY_TRAINING")
        self.assertNotIn("tasks", summary.facts)
        self.assertNotIn(ACTIVITY, ocr.calls)
        self.assertEqual(review(summary.as_dict())["decision"], "NEED_DAILY_VIEW")

    def test_spinner_under_dimmed_guide_requires_title_and_does_not_expose_cards(self):
        class DimOCR(FakeOCR):
            async def read(self, region, **options):
                if options.get("threshold") != 40:
                    return []
                return await super().read(region, **options)

        self.a[:] = 60
        for x, y in [(960, 468), (1032, 540), (960, 612), (888, 540)]:
            cv2.circle(self.a, (x, y), 9, (233, 233, 233, 255), -1)
        dim = asyncio.run(observe(self.f, DimOCR(self.words)))
        self.assertEqual(dim.scene, "LOADING")
        self.assertEqual(review(dim.as_dict())["decision"], "WAIT")
        self.assertNotIn("tasks", dim.facts)
        self.assertIn("overlay", dim.evidence)
        self.assertEqual(asyncio.run(observe(self.f, DimOCR({}))).scene, "UNKNOWN")
        self.a[:] = 60
        self.assertEqual(asyncio.run(observe(self.f, DimOCR(self.words))).scene, "UNKNOWN")

    def test_refresh_rechecks_clock_edge_without_losing_initial_ocr(self):
        self.add_cards()
        self.words[REFRESH] = ["》 刷 新 时 间 19 小 时 10 分 钟"]
        self.words[REFRESH_TEXT] = ["刷新时间19小时10分钟"]
        result = asyncio.run(observe(self.f, FakeOCR(self.words)))
        self.assertEqual(result.facts["refresh_in_minutes"], 1150)
        self.assertEqual(result.evidence["refresh"]["roi_client"], REFRESH)
        self.assertEqual(result.evidence["refresh_retry"]["roi_client"], REFRESH_TEXT)

    def test_phone_reports_visible_markers_and_no_unseen_labels(self):
        self.words = {
            rail.ROW: ["编队背包任务游戏工具"],
            rail.ASSIGNMENTS: ["委托"],
            rail.LEVEL: ["开拓等级 70"],
            (1270, 386, 1795, 430): [TextLine("委托", (1712, 398, 1749, 417))],
        }
        cv2.circle(self.a, (1784, 318), 12, (28, 27, 200, 255), -1)
        cv2.line(self.a, (1784, 312), (1784, 324), (255, 255, 255, 255), 2)
        result = asyncio.run(observe(self.f, FakeOCR(self.words)))
        self.assertEqual(result.facts["level"], 70)
        (marker,) = result.elements
        self.assertEqual(marker["id"], "assignments")
        self.assertTrue(marker["red_badge"])
        self.assertIn("menu_labels_incomplete", result.issues)


class WaitTest(TestCase):
    def setUp(self):
        self.before = sample()
        self.receipt = Receipt("run", 1, "click", time.perf_counter_ns(), True)
        self.capture = Mock()

    def wait(self, **opts):
        return asyncio.run(
            wait_for_scene(self.capture, Mock(), self.before, self.receipt, "WORLD", **opts)
        )

    def test_no_retry_during_loading_and_two_consecutive_matches(self):
        scenes = ["ENTRY", "LOADING", "WORLD", "UNKNOWN", "WORLD", "WORLD"]
        frames = [sample(i) for i in range(2, 8)]
        self.capture.read.side_effect = frames
        observations = [Observation(f, scene=s) for f, s in zip(frames, scenes)]
        with patch("ext_intf.feedback.observe", AsyncMock(side_effect=observations)):
            last = self.wait()
        self.assertEqual(last.frame.frame_id, 7)
        self.assertEqual(len(self.capture.mock_calls), 6)

    def test_foreground_required_unless_passive(self):
        frames = [sample(i, is_foreground=False) for i in (2, 3)]
        self.capture.read.return_value = frames[0]
        with self.assertRaises(LaunchError) as error:
            self.wait()
        self.assertEqual(error.exception.code, "NOT_FOREGROUND")
        self.capture.read.side_effect = frames
        with patch(
            "ext_intf.feedback.observe",
            AsyncMock(side_effect=[Observation(f, scene="WORLD") for f in frames]),
        ):
            self.assertFalse(self.wait(require_foreground=False).frame.window.is_foreground)

    def test_expired_receipt_is_unverified(self):
        self.receipt = replace(self.receipt, completed_ns=time.perf_counter_ns() - 2000000000)
        with self.assertRaises(LaunchError) as error:
            self.wait(timeout=1)
        self.assertEqual(error.exception.code, "UNVERIFIED")
        self.capture.read.assert_not_called()

    def test_unverified_guide_never_gets_a_second_key(self):
        controller = Mock()
        with (
            patch.object(probe_starrail, "stable", AsyncMock(return_value=self.before)),
            patch.object(
                probe_starrail,
                "wait_for_scene",
                AsyncMock(side_effect=LaunchError("UNVERIFIED", "timeout")),
            ),
        ):
            with self.assertRaises(LaunchError):
                asyncio.run(
                    probe_starrail.probe_daily(self.capture, Mock(), controller, "朝露公馆")
                )
        controller.f4.assert_called_once_with(self.before)
        controller.escape.assert_not_called()
        controller.click.assert_not_called()
