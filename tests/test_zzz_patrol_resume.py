"""Retained patrols: evidence integrity, no duplicate actions, bounded meter retries."""

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from apps.recovery import Supervisor
from apps.zzz.retained_patrol import restore, supervised
from apps.zzz.submachines import LocalAgent, Patrol
from apps.zzz.supervision import RouteWatch
from ext_intf import LaunchError
from tests.test_zzz_ia import obs
from visual_processing.games.zzz_disc import PatrolMenus, power


class PatrolResumeTest(TestCase):
    def test_white_counter_rereads_missing_slash_but_never_guesses(self):
        im = np.zeros((1080, 1920, 4), np.uint8)
        im[1014:1043, 1110:1188, :3] = 255

        class Reader:
            async def read(self, area, *, scale, threshold, invert):
                calls.append((scale, threshold))
                value = readings.get((scale, threshold), "231160")
                return [SimpleNamespace(text=value * 2)]

        calls = []
        readings = {(3, 135): "231/60", (4, 115): "231/60"}
        self.assertEqual(power(im, "RESULT", Reader()), 231)
        self.assertEqual(calls, [(3, 160), (4, 155), (3, 135), (4, 135), (4, 115)])
        readings.clear()
        calls.clear()
        self.assertIsNone(power(im, "RESULT", Reader()))
        self.assertEqual(len(calls), 6)
        readings.update({(3, 160): "231/60", (4, 155): "291/60"})
        calls.clear()
        self.assertIsNone(power(im, "RESULT", Reader()))
        self.assertEqual(len(calls), 2)

    def test_only_a_live_bound_claude_can_resume_the_frozen_zzz_plan(self):
        from apps.claude_control import ClaudeControl

        provider = ClaudeControl.__new__(ClaudeControl)
        provider.mode = "live"
        provider.bound_game = "zzz"
        provider.thread = "test-session"
        provider.cfg = SimpleNamespace(resume=provider.thread)
        self.assertTrue(supervised(provider))
        provider.bound_game = "starrail"
        self.assertFalse(supervised(provider))
        provider.bound_game = "zzz"
        provider.cfg.resume = "another-session"
        self.assertFalse(supervised(provider))
        provider.cfg.resume = provider.thread
        provider.mode = "replay"
        self.assertFalse(supervised(provider))
        provider.mode = "live"
        provider.thread = provider.cfg.resume = None
        self.assertFalse(supervised(provider))

    def test_short_white_stage_counter_is_a_receipt_only(self):
        im = np.zeros((1080, 1920, 4), np.uint8)
        im[1014:1044, 1448:1458, 0] = 220
        im[1014:1044, 1470:1534, :3] = 255

        class Reader:
            async def read(self, area, **kwargs):
                return [SimpleNamespace(text="80/60" * 2)]

        meter = {}
        self.assertIsNone(power(im, "STAGE", Reader()))
        self.assertEqual(power(im, "STAGE", Reader(), readback=meter), 80)
        self.assertTrue(meter["power_readback_only"])
        stage = obs("DISC_STAGE", power=80, cost=60, **meter)
        c = Patrol(240)
        c.phase = "STAGE"
        self.assertIsNone(c.propose(stage))
        self.assertFalse(c.done)
        c.power, c.runs, c.rounds = 80, 1, [(140, 80)]
        c.slots = [0]
        self.assertIsNone(c.propose(stage))
        self.assertFalse(c.done)
        c.index = 1
        c.mark = "lock"
        self.assertIsNone(c.propose(stage))
        self.assertFalse(c.done)
        c.mark = None
        self.assertIsNone(c.propose(stage))
        self.assertTrue(c.done)

    def test_card_never_opens_event_or_acknowledges_twice(self):
        c = Patrol(60)
        card = obs("DISC_CARD")
        self.assertIsNone(c.propose(card))
        c.phase = "RESULT"
        c.power = 89
        result = obs("DISC_RESULT", power=29, cost=60, drops=[0])
        self.assertEqual(c.propose(result).intent, "inspect_0")
        c.index = 1
        self.assertIsNone(c.propose(card))
        finish = c.propose(result)
        self.assertEqual(finish.intent, "DISC_FINISH")
        c.sent(result, finish, 1)
        self.assertIsNone(c.propose(obs("CARD")))
        ack = c.propose(card)
        self.assertEqual(ack.point, (1125, 730))
        c.sent(card, ack, 2)
        self.assertIsNone(c.propose(card))
        self.assertIsNone(c.propose(obs("DISC_STAGE", power=30, cost=60)))
        self.assertTrue(c.done)
        self.assertEqual(c.rounds, [(89, 29)])

    def test_red_result_only_trusted_below_price(self):
        im = np.zeros((1080, 1920, 4), np.uint8)
        im[1020:1040, 1110:1130, 2] = 222
        im[1020:1040, 1140:1180, :3] = 255

        class Reader:
            async def read(self, area, *, scale, threshold, invert):
                return [SimpleNamespace(text=self.reply[threshold] * 2)]

        r = Reader()
        r.reply = {160: "29160", 155: "29/60", 130: "29/60", 140: "29/60"}
        self.assertEqual(power(im, "RESULT", r), 29)
        r.reply[140] = "28/60"
        self.assertIsNone(power(im, "RESULT", r))
        r.reply = {160: "89/60", 155: "89/60"}
        self.assertIsNone(power(im, "RESULT", r))

    def test_nameplates_must_move_together(self):
        rng = np.random.default_rng(7)
        im = np.zeros((100, 170, 3), np.uint8)
        cues = []
        for i in range(4):
            x = 4 + 20 * i
            ref = rng.integers(0, 255, (18, 30, 3), dtype=np.uint8)
            cues.append(((x, 5, x + 15, 14), ref))
            y = 10 if i == 3 else 9
            im[y : y + 18, x * 2 : x * 2 + 30] = ref
        menu = PatrolMenus.__new__(PatrolMenus)
        menu.pages = SimpleNamespace(templates={"TEAM": cues}, accepted_score=lambda *a: 0.81)
        self.assertGreater(menu.score(im, "TEAM"), 0.94)
        im[:, 48:78] = np.roll(im[:, 48:78], 2, axis=0)
        self.assertLess(menu.score(im, "TEAM"), 0.90)

    def test_terminal_meter_does_not_wait_a_full_minute(self):
        a = LocalAgent(Path("."), "disc", budget=60)
        w = RouteWatch(Supervisor("zzz", None, owned=True), a)
        loc = SimpleNamespace(status="partial", node="disc.result")
        for n in range(1, 7):
            o = obs("DISC_RESULT", n, drops=[0, 1], power=None, cost=60)
            o.issues = ["power_unreadable"]
            result = w.inspect(o, loc, n)
            self.assertEqual(result, "exhausted" if n == 6 else None)
            a.previous = o
        self.assertFalse(a.controller.rounds)

    def test_restore_only_the_expected_successor(self):
        cmd = {
            "origin": "WGC",
            "session_id": "s",
            "frame_id": 2,
            "captured_ns": 20,
            "operation": "click_element",
            "box_client": [1162, 174, 1170, 182],
        }
        receipt = {
            "state": "SENT",
            "session_id": "s",
            "frame_id": 2,
            "completed_ns": 21,
            "action": "reviewed_click",
        }
        row = {
            "command": cmd,
            "receipt": receipt,
            "frame": 2,
            "pair": 1,
            "scene": "DONE",
            "intent": "DISC_DAILY",
        }
        record = {
            "scene": "DONE",
            "facts": {"rewards_claimed": True, "engagement": 400},
            "source": {"captured_ns": 20},
            "handling": {
                "receipt": receipt,
                "command": cmd,
                "basis": 1,
                "node": "daily.DONE",
                "proposal": {
                    "intent": "DISC_DAILY",
                    "operation": "click_element",
                    "point": [1166, 178],
                },
            },
        }
        a = LocalAgent(Path("."), "disc", budget=60)
        with patch(
            "apps.zzz.retained_patrol.events",
            return_value={("s", 1): {}, ("s", 2): record},
        ):
            self.assertEqual(restore(a, [row], Path("."), "segment"), 21)
            self.assertEqual(a.controller.phase, "TRAINING")
            self.assertIsNone(a.offer)
            self.assertIsNone(
                a.controller.propose(obs("DONE", rewards_claimed=True, engagement=400))
            )
            with self.assertRaises(LaunchError):
                restore(
                    LocalAgent(Path("."), "disc", budget=60),
                    [dict(row, intent="DISC_TEAM")],
                    Path("."),
                    "segment",
                )
