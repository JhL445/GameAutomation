"""Offline guards for story detours and NTE's independent inbox reader."""

from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.nte.city import settled_income
from apps.wuthering.trial_exit import loss_warning, local_step
from ext_intf import LaunchError
from scripts.nte_daily import TRACES, stale_mail_return, game_day
from visual_processing.games.nte_growth import selected_vial


class ResumeTests(TestCase):
    def test_no_world_click_or_repeat_escape(self):
        self.assertIsNone(local_step(0, "WORLD", "进入无法地带 漂泊者"))
        self.assertIsNone(local_step(1, "TEAM", ""))
        self.assertIsNone(local_step(0, "UNKNOWN", "终端 商城"))
        self.assertEqual(local_step(0, "UNKNOWN", "终端索拉指南编队商城"), "escape")
        self.assertEqual(local_step(0, "TEAM", ""), "escape")

    def test_progress_warning(self):
        for word in (
            "进度将会丢失",
            "任务进度将重置",
            "重 新 开 始",
            "无法保留剧情进度",
            "放弃任务",
        ):
            self.assertTrue(loss_warning(word))
        self.assertFalse(loss_warning("暂离后当前进度不会丢失"))

    def test_income_reobserve_before_action(self):
        port = Mock()
        port.consensus.side_effect = [LaunchError("CONFLICTING_FRAMES", ""), 35997, "提取收益"]
        port.s.observe.return_value = "CAFE"
        with patch("time.sleep"):
            self.assertEqual(settled_income(port), 35997)
        port.s.observe.assert_called_once()
        port.s.submit.assert_not_called()
        port.consensus.side_effect = LaunchError("CONFLICTING_FRAMES", "")
        with patch("time.sleep"), self.assertRaises(LaunchError):
            settled_income(port)
        self.assertEqual(port.s.observe.call_count, 4)
        port.s.submit.assert_not_called()

    def test_vial_unique_with_description(self):
        im = np.zeros((1080, 1920, 3), dtype=np.uint8)

        def fill(x):
            im[364:520, 2 * x - 78 : 2 * x + 78] = (180, 40, 210)

        fill(485)
        with (
            patch("visual_processing.games.nte_city.for_image"),
            patch(
                "visual_processing.games.nte_city.field",
                side_effect=[
                    "请选择补充方式",
                    "使用后可恢复60点「本性像素」。",
                    "使用",
                    "请选择补充方式",
                    "使用后可恢复120点「本性像素」。",
                ],
            ),
        ):
            self.assertTrue(selected_vial(im))
            self.assertFalse(selected_vial(im))
            fill(573)
            self.assertFalse(selected_vial(im))

    def test_stale_mail_only_before_delivery(self):
        point = dict(
            event="decision", intent="phone", trace="003-phone", session_id="s", frame_id=88
        )
        prev = dict(
            node="world",
            scene="WORLD",
            mode="production",
            reason="STALE_FRAME",
            day=game_day(),
            trace=str(TRACES / "daily" / "sample"),
            trace_point=point,
            extras=dict(
                day=game_day(), mail="empty", events=[dict(step="returned", frames=[122, 123])]
            ),
        )
        rows = [dict(event=k) for k in ("begin", "frame", "frame", "decision", "error")]
        rows[-2]["command"] = dict(operation="escape", session_id="s", frame_id=88)
        rows[-1]["code"] = "STALE_FRAME"
        with patch("visual_processing.demonstration.events", return_value=rows):
            self.assertTrue(stale_mail_return(prev))
            self.assertFalse(stale_mail_return(dict(prev, pending="refill")))
            self.assertFalse(stale_mail_return(dict(prev, spent=40)))
            rows.insert(-1, dict(event="receipt"))
            self.assertFalse(stale_mail_return(prev))
