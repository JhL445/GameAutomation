"""No game processes, display access or generated input."""

import asyncio
from types import SimpleNamespace as Obj
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

from tests.test_visual_control import cv2, np


class Lines:
    model = True

    def __init__(self, entries):
        self.entries = entries

    def line(self, key, *_args, **_kwargs):
        return self.entries.get(key, "")

    def box(self, key):
        return (100, 200, 300, 400)


@skipIf(cv2 is None, "needs capture dependencies")
class MenuOCR(TestCase):
    def test_normalized_line_excludes_fill_and_border(self):
        from visual_processing.games.menu_ocr import locate

        pixels = np.full((1080, 1920, 3), 230, np.uint8)
        pixels[203:205, 200:500] = 0
        pixels[211:232, 300:312] = 0
        pixels[211:232, 329:350] = 0
        box = (200, 200, 500, 240)
        self.assertEqual(locate(pixels, box, ("dark", 100)), (300, 211, 350, 232))
        self.assertIsNone(locate(pixels[::2], box, ("dark", 100)))

    def test_rail_title_recovery_does_not_change_numeric_target(self):
        from visual_processing.games.starrail_daily import complete_title

        candidate = Lines({"title0": "累计消耗120点开拓", "title1": "力"})
        candidate.lines = {"title0": {"score": 1}, "title1": {"score": 1}}
        for title, expected in [
            ("累计消耗120点开拓", "累计消耗120点开拓力"),
            ("累计消耗180点开拓力", "累计消耗180点开拓力"),
        ]:
            self.assertEqual(complete_title(candidate, "", 420, title), expected)

    def test_rail_detail_with_only_one_receipt_anchor_cannot_dismiss(self):
        from visual_processing.games.starrail_guide import additional_panel

        for data in ({"reward.title": "获得物品"}, {"reward.hint": "点击空白处关闭"}):
            obs = Obj(scene="UNKNOWN", elements=[])
            reader = Obj(result=obs, guide=None, text=AsyncMock(return_value=""))
            with patch("visual_processing.games.starrail_guide.menu", return_value=Lines(data)):
                self.assertFalse(asyncio.run(additional_panel(reader, False)))
            self.assertEqual(obs.elements, [])

    def test_wu_waveplate_title_and_ratio_must_be_on_same_row(self):
        from visual_processing.games.wuthering_menu import WAVE, wave_remaining

        for bad in ("180/240", "181/180", "-1/180", "1/1", "18O/180", ""):
            rows = [
                {"title": "登录游戏", "ratio": "180/180"},
                {"title": WAVE, "ratio": bad},
            ]
            self.assertIsNone(wave_remaining(rows))
        self.assertEqual(wave_remaining([{"title": WAVE, "ratio": "0/180"}]), 180)
        self.assertEqual(wave_remaining([{"title": WAVE, "ratio": "180/180"}]), 0)

    def test_wu_full_bar_does_not_certify_max(self):
        from visual_processing.games.wuthering_menu import radio

        data = {"radio.tab": "电台任务", "radio.xp": "1000/1000", "radio.level": "70"}
        self.assertNotIn("pass_max", radio(Lines(data)))
        self.assertTrue(radio(Lines({**data, "radio.cap": "已满级"}))["pass_max"])
        self.assertIsNone(radio(Lines({**data, "radio.tab": "活动"})))

    def test_wu_retry_requires_all_three_labels(self):
        from visual_processing.games.wuthering_menu import defeat

        data = {
            "failure.title": "挑战失败",
            "failure.leave": "退出副本",
            "failure.retry": "重新挑战",
        }
        for k in data:
            self.assertIsNone(defeat(Lines({**data, k: ""})))
        self.assertEqual(defeat(Lines(data))[-1]["text"], "重新挑战")

    def test_unverified_network_and_update_hints_need_title_and_message(self):
        from visual_processing.games.wuthering_menu import exception_hint

        lines = Mock()
        for title, body, hint in (
            ("提示", "网络连接超时", "network_notice"),
            ("系统提示", "客户端版本过低，请更新客户端", "update_notice"),
            ("提示", "已领取", None),
            ("获得", "网络连接超时", None),
        ):
            lines.centered.side_effect = lambda key, *args, t=title, b=body: [
                t if "title" in key else b
            ]
            self.assertEqual(exception_hint(lines), hint)
