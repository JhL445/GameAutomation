"""Daily page facts. Never start a game, enumerate windows or issue input."""

from importlib.util import find_spec
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
import asyncio

from dataset_paths import DATASET
from visual_processing.games.field_tasks import FieldTasks

ROOT = DATASET
CAPTURE = find_spec("cv2") and find_spec("numpy")


class Numbers:
    """Three independent preprocessing results per visible field."""

    def __init__(self, *texts):
        self.texts = iter(texts)

    async def read(self, roi, **options):
        return [SimpleNamespace(text=next(self.texts))]


class EventRecoveryTests(TestCase):
    def test_release_task_requires_complete_specific_task_and_claim(self):
        import numpy as np
        from apps.wuthering.menus import release_task_ready

        frame = SimpleNamespace(pixels=np.zeros((1080, 1920, 4), dtype=np.uint8))
        self.assertTrue(
            asyncio.run(
                release_task_ready(frame, Numbers("累计释放3次共鸣解放", "领取"), Numbers("3/3"))
            )
        )
        self.assertFalse(
            asyncio.run(
                release_task_ready(frame, Numbers("累计释放3次共鸣解放", "领取"), Numbers("2/3"))
            )
        )
        self.assertFalse(
            asyncio.run(
                release_task_ready(frame, Numbers("累计释放3次共鸣解放", "前往"), Numbers("3/3"))
            )
        )
        self.assertTrue(
            asyncio.run(
                release_task_ready(
                    frame,
                    Numbers("累计消耗180点结晶波片", "领取"),
                    Numbers("180/180"),
                    title="累计消耗180点结晶波片",
                    count_required="180/180",
                )
            )
        )
        self.assertFalse(
            asyncio.run(
                release_task_ready(
                    frame,
                    Numbers("累计消耗180点结晶波片", "领取"),
                    Numbers("160/180"),
                    title="累计消耗180点结晶波片",
                    count_required="180/180",
                )
            )
        )

    def test_events_navigation_requires_both_text_anchors(self):
        import numpy as np
        from apps.wuthering.menus import is_recommended_events

        frame = SimpleNamespace(pixels=np.zeros((1080, 1920, 4), dtype=np.uint8))
        self.assertTrue(asyncio.run(is_recommended_events(frame, Numbers("推荐活动", "奖励预览"))))
        self.assertFalse(asyncio.run(is_recommended_events(frame, Numbers("推荐活动", "其他"))))
        self.assertFalse(asyncio.run(is_recommended_events(frame, Numbers("其他", "奖励预览"))))


def fixture(*texts, wu=False, complete=False):
    model = Mock()
    model.game, model.version = ("wuthering", "3.8.0") if wu else ("genshin", "7.2.0")
    model.match.side_effect = lambda _, name, *rest: name == "PAGE"
    model.daily.return_value = {"complete": True if complete else None}
    if complete:
        if wu:
            model.daily.return_value.update(claimed_tiers=5)
        else:
            model.daily.return_value.update(commission_rewards=4, bonus_claimed=True)
    return FieldTasks(model, ocr_factory=lambda _: Numbers(*texts))
