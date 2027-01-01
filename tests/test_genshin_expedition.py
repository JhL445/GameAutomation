"""Synthetic expedition observations. No device or recorded game data required."""

import numpy as np
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.field_routine import Review
from apps.genshin.daily import Daily
from apps.genshin.expedition import Expedition, OUTCOMES
from apps.genshin.live_daily import Session
from ext_intf.control import Receipt
from tests.test_genshin_supervised import initial
from tests.test_observation import sample
from visual_processing.games.genshin_expedition import panel
from visual_processing.games.genshin_rewards import Cue


class Text:
    def __init__(self, **regions):
        self.regions = regions
        self.lines = {}

    def candidates(self, key, area, ink):
        if ink[0] == "dark":
            return
        for i, value in enumerate(self.regions.get(key.removesuffix("light"), ())):
            self.lines[key + str(i)] = (
                area[0] + i * 90,
                area[1],
                area[0] + 80 + i * 90,
                area[1] + 30,
            )
            yield value

    def box(self, name):
        return self.lines[name]


class Dispatch(TestCase):
    def test_label_variants_and_other_claim_pages(self):
        for text in ("全部领取", "一键领取", "领取全部"):
            lines = Text(map=["探索派遣"], EXPEDITION_CLAIM=[text])
            self.assertEqual(panel(lines, "map").kind, "EXPEDITION_CLAIM")
            self.assertIsNone(panel(Text(EXPEDITION_CLAIM=[text]), "map"))
            self.assertIsNone(panel(lines, "again_sent"))
        for text in ("重新派遣", "再次派遣", "一键再次派遣"):
            lines = Text(EXPEDITION_AGAIN=[text])
            self.assertEqual(panel(lines, "claim_sent").kind, "EXPEDITION_AGAIN")
            self.assertIsNone(panel(lines, "near"))
        for items in (
            ["派遣"],
            ["召回"],
            ["取消派遣"],
            ["领取"],
            ["确认"],
            ["再次派遣", "重新派遣"],
        ):
            self.assertIsNone(panel(Text(EXPEDITION_AGAIN=items), "claim_sent"))

    def test_scope_and_double_read(self):
        for r in (
            initial(),
            dict(daily=True, pending="commission"),
            dict(daily=True, closeout_only=True),
        ):
            with self.assertRaises(Review):
                Expedition(r)
        job = Expedition(dict(daily=True))
        pair = [SimpleNamespace(pixels=i, frame_id=i) for i in (1, 2)]
        q = Cue("RECEPTIONIST")
        with patch("apps.genshin.expedition.read", side_effect=[q, None]):
            self.assertEqual(job.decide(pair, True).kind, "WAIT")
        job.before_send(q, pair[1], "scene")
        with self.assertRaises(Review):
            job.before_send(q, pair[1], "scene")

    def test_only_after_daily_at_guild(self):
        for nearby in (False, True):
            r = dict(initial(), signin="NO_SIGNIN")

            def step(node, expected, detail):
                if node == "daily":
                    r["guild_visit"] = nearby
                if node == "expedition":
                    self.assertTrue(r["daily"])
                scene = dict(
                    daily="DAILY_DONE",
                    expedition="EXPEDITION_UNCERTAIN",
                    world="WORLD",
                    **{"pass": "PASS_ENDED"},
                )[node]
                self.assertIn(scene, expected)
                return dict(scene=scene, reason="test")

            Daily(r, lambda: None).run(step)
            self.assertEqual(
                [i["node"] for i in r["events"]],
                ["daily"] + (["expedition"] if nearby else []) + ["pass", "world"],
            )
            self.assertEqual(r["review"], ["expedition_unverified"] if nearby else [])
            self.assertTrue(r["daily"])
            self.assertEqual(r["spent"], 0)

    def run_flow(self, middle):
        r = dict(initial(), daily=True, node="expedition", guild_visit=True)
        rows = deque(["RECEPTIONIST", "GREETING", "EXPEDITION_OPTION", *middle, "WORLD"])
        with TemporaryDirectory() as tmp:
            s = Session.__new__(Session)
            s.r, s.calls, s.domain, s.after = r, 0, None, 0
            s.guard, s.save, s.model, s.probe, s.s = (
                Mock(),
                Mock(),
                Mock(),
                Mock(),
                Mock(),
            )
            s.s.window.side_effect = AssertionError("unexpected handover")
            s.folder = Path(tmp)
            s.index = iter(range(30))
            ctrl = Mock()
            ctrl.perform.side_effect = lambda f, c: Receipt(
                f.session_id, f.frame_id, c.operation, f.captured_ns + 1, False, "SENT"
            )
            n = iter(range(1, 80))

            def pair(cam):
                kind = rows.popleft()
                s.probe.match.return_value = kind in ("RECEPTIONIST", "WORLD")
                image.return_value = Cue(
                    kind,
                    (110, 877, 230, 913)
                    if kind.startswith("EXPEDITION_") or kind == "GREETING"
                    else None,
                )
                return [
                    sample(
                        next(n),
                        game="genshin",
                        pixels=np.zeros((1080, 1920, 3), np.uint8),
                    )
                    for _ in range(2)
                ]

            s.pair = pair
            with patch("apps.genshin.expedition.read") as image:
                answer = s.follow(None, ctrl, "expedition", OUTCOMES.split(), {})
            self.assertFalse(rows)
            self.assertIsNone(r["pending"])
            self.assertTrue(all(e["receipt"] == "SENT" for e in r["expedition"]["sent"]))
            return answer["scene"], [call.args[1].operation for call in ctrl.perform.call_args_list]

    def test_claim_then_redeploy_then_confirm(self):
        scene, ops = self.run_flow(
            [
                "EXPEDITION_CLAIM",
                "UNKNOWN",
                "EXPEDITION_AGAIN",
                "UNKNOWN",
                "EXPEDITION_RUNNING",
                "EXPEDITION_RUNNING",
            ]
        )
        self.assertEqual(scene, "EXPEDITION_DONE")
        self.assertEqual(ops, ["field_interact"] + ["click_element"] * 4 + ["escape"])

    def test_nothing_to_claim(self):
        scene, ops = self.run_flow(["EXPEDITION_RUNNING"] * 2)
        self.assertEqual(scene, "EXPEDITION_EMPTY")
        self.assertEqual(ops, ["field_interact", "click_element", "click_element", "escape"])

    def test_unreadable_map_is_not_proof_of_success(self):
        scene, ops = self.run_flow(["EXPEDITION_MAP"] * 4)
        self.assertEqual(scene, "EXPEDITION_UNCERTAIN")
        self.assertEqual(ops, ["field_interact", "click_element", "click_element", "escape"])
