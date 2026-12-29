"""V2 observations use in-memory frames only. No capture, OS input or private fixtures."""

import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import AsyncMock, Mock, patch

from ext_intf import LaunchError
from tests.test_visual_control import cv2, frame, np
from visual_processing import VisualProcessor
from visual_processing.levels import History, Perception, plan
from visual_processing.trace import load_sample, replay


class Requests(TestCase):
    def test_level_selection(self):
        fields = {"scene": 1, "mark": 1, "relic": 3}
        self.assertEqual(plan(fields, None, None), (3, ()))
        self.assertEqual(plan(fields, None, ["mark", "mark"]), (1, ("mark",)))
        self.assertEqual(plan(fields, None, ["mark", "relic"])[0], 3)
        self.assertEqual(plan(fields, "L1", None), (1, ()))
        for level, names in [
            ("L0", None),
            ("L1", ["relic"]),
            ("L3", ["waveplate"]),
            (None, "scene"),
        ]:
            with self.assertRaises(ValueError):
                plan(fields, level, names)


@skipIf(cv2 is None, "needs visual dependencies")
class VisualLevels(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.frame = replace(frame(), pixels=np.zeros((1080, 1920, 4), dtype=np.uint8))
        self.p = VisualProcessor(assets=self.root)

    def test_one_failed_anchor_rejects_only_its_page(self):
        from visual_processing.games.field import Templates

        t = Templates.__new__(Templates)
        t.game = "zzz"
        t.templates = {"row": [((0, 0, 3, 3), None), ((4, 4, 8, 8), None)]}
        with patch(
            "cv2.matchTemplate", side_effect=[np.array([[v]]) for v in (0.60, 0.93, 0.94)]
        ) as call:
            self.assertFalse(t.match(self.frame.pixels, "row", 0.90))
            self.assertEqual(call.call_count, 1)
            self.assertEqual(t.accepted_score(self.frame.pixels, "row", 0.90), 0.93)
            self.assertEqual(call.call_count, 3)

    def test_reuse_only_on_a_deeper_pass_of_one_immutable_acquisition(self):
        from visual_processing.visual import TextLine

        ocr = Mock()
        ocr.read = AsyncMock(return_value=[TextLine("12", (1, 2, 3, 4))])
        vp = VisualProcessor(ocr=ocr, assets=self.root)
        probe = Mock(return_value="stable")

        async def extract(reader, depth, fields):
            reader.once("check", probe)
            await reader.lines("test", (0, 0, 12, 12))

        image = self.frame.pixels
        image.flags.writeable = False
        with patch("visual_processing.levels.starrail.Adapter.extract", side_effect=extract):
            a = asyncio.run(vp.process(self.frame, level="L2"))
            b = asyncio.run(vp.process(self.frame, level="L3", evidence=True))
            self.assertIsNot(a, b)
            self.assertIn("test", b.evidence)
            self.assertEqual(ocr.read.await_count, 1)
            asyncio.run(vp.process(self.frame, level="L2"))
            asyncio.run(vp.process(replace(self.frame, frame_id=9), level="L3"))
            self.assertEqual(ocr.read.await_count, 3)
            image.flags.writeable = True
            asyncio.run(vp.process(self.frame, level="L2"))
            asyncio.run(vp.process(self.frame, level="L3"))
            self.assertEqual(ocr.read.await_count, 5)
            self.assertEqual(probe.call_count, 5)

    def test_l1_no_ocr_unknown_and_strict_projection(self):
        with patch("visual_processing.processor.WindowsOCR", side_effect=AssertionError):
            m = asyncio.run(self.p.metadata(self.frame, requested=["mark"]))
        self.assertEqual(m["schema"], "gameautomation.observation.v2")
        self.assertEqual(m["level"], "L1")
        self.assertEqual(m["facts"], {"mark": None})
        self.assertIn("unknown:mark", m["quality"]["issues"])
        self.assertNotIn("temporal", m)
        self.assertNotIn("evidence", m)

    def test_history_resets_and_keeps_no_image(self):
        h = History()

        def sample(number, n, session="session"):
            f = replace(
                self.frame,
                frame_id=number,
                captured_ns=number * 1000000,
                session_id=session,
            )
            return h.update(Perception(f, scene="DAILY", facts={"activity": n}))

        self.assertIsNone(sample(1, 30)["scene_changed"])
        second = sample(2, 50)
        self.assertEqual(second["changed_fields"], ["activity"])
        self.assertEqual(second["stable_scene_frames"], 2)
        self.assertEqual(second["scene_duration_ms"], 1)
        self.assertIsNone(sample(4, 50)["scene_changed"])
        self.assertIsNone(sample(5, 50, "other")["scene_changed"])
        self.assertLess(h.last["starrail"][5].size, 20000)

    def test_genshin_public_banks_without_capture_archive(self):
        frame = replace(
            self.frame,
            window=replace(self.frame.window, game="genshin"),
            origin="REPLAY",
            input_ready=False,
        )
        # Exercise the packaged models without requiring a Windows OCR language pack.
        vp = VisualProcessor(assets=self.root, ocr=Mock(read=AsyncMock(return_value=[])))
        result = asyncio.run(vp.process(frame, level="L2"))
        self.assertEqual(result.as_dict()["game_schema"], "genshin.observation.v2")
        self.assertEqual(result.scene, "UNKNOWN")
        self.assertIn("unrecognized_layout", result.confidence.reasons)

    def test_nte_requires_site_calibration(self):
        with self.assertRaisesRegex(ValueError, "unverified NTE reference"):
            self.p.prepare("nte")

    def test_other_games_stay_on_existing_paths(self):
        other = replace(self.frame, window=replace(self.frame.window, game="no_visual_adapter"))
        with self.assertRaises(LaunchError) as ctx:
            asyncio.run(self.p.process(other, level="L1"))
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_GAME")

    def test_relic_types_and_inactive_line(self):
        from visual_processing.levels.starrail import relic

        attrs = relic(dict(main="攻击力56", active_lines=1, substats=["生命值38", "生命值4.3%"]))
        self.assertEqual(attrs["main_stat"]["type"], "atk_flat")
        self.assertEqual(attrs["substats"][0]["type"], "hp_flat")
        self.assertEqual(attrs["substats"][1], dict(type="hp_pct", value=4.3, active=False))

    def test_trace_roundtrip_replay_cannot_become_live(self):
        with patch("visual_processing.levels.starrail.SceneIndex.load", return_value=None):
            # A fixed unknown scene independent of any user model bundle.
            with patch("visual_processing.levels.starrail.Adapter.extract", new=AsyncMock()):
                saved = asyncio.run(
                    self.p.metadata(self.frame, level="L1", trace_root=self.root, temporal=True)
                )
                path = Path(saved["trace_path"])
                self.assertEqual(load_sample(path)[1].origin, "REPLAY")
                self.assertFalse(load_sample(path)[1].input_ready)
                self.assertTrue(asyncio.run(replay(path))["matched"])
                with self.assertRaises(LaunchError):
                    asyncio.run(
                        self.p.metadata(load_sample(path)[1], level="L1", trace_root=self.root)
                    )

    def test_wuthering_observation_keeps_geometry_without_commands(self):
        w = replace(self.frame, window=replace(self.frame.window, game="wuthering"))
        model = Mock()
        model.read.return_value = ("CLEAR", None)
        model.match.return_value = False
        with (
            patch("visual_processing.levels.wuthering.Wuthering", return_value=model),
            patch("visual_processing.levels.wuthering.FieldTasks"),
            patch("visual_processing.levels.wuthering.Steps"),
            patch(
                "visual_processing.levels.wuthering.marker_position",
                return_value=(425, 420),
            ),
        ):
            result = asyncio.run(self.p.metadata(w, requested=["objects", "battle_state"]))
        self.assertEqual(result["facts"], {"battle_state": "clear"})
        self.assertEqual(result["objects"][0]["center_client"], [850, 840])
        self.assertNotIn("command", result)
        self.assertNotIn("intent", result)
        self.assertFalse(result["elements"])

    def test_v1_default_preserved(self):
        proc = VisualProcessor(ocr=Mock())
        with patch("visual_processing.processor.observe", new=AsyncMock()) as legacy:
            asyncio.run(proc.process(self.frame, brief=True))
            legacy.assert_awaited_once()
            self.assertTrue(legacy.await_args.kwargs["brief"])
