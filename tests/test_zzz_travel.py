"""ZZZ resumption and free-reward regressions, no private model or game required."""

from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import patch

from apps.zzz import fund
from apps.zzz.live_v2 import experiment
from apps.zzz.resume import restore_agent
from apps.zzz.submachines import Daily, LocalAgent
from apps.zzz.supervision import pending
from apps.zzz.vision_policy import decide
from ext_intf import LaunchError


def observation(scene, at=1, **facts):
    return Obj(scene=scene, facts=facts, frame=Obj(frame_id=2, captured_ns=at))


class Travel(TestCase):
    def setUp(self):
        rules = {}
        for scene, op, intent, successor in [
            ("WORLD", "f2", "open_daily", "DAILY_300"),
            ("STORE_COUNTER", "interact", "talk_store", "STORE_DIALOG"),
            ("OPENED", "click_element", "ack_store", "WORLD"),
        ]:
            rules[scene] = {
                "intent": intent,
                "operation": op,
                "point": None,
                "next": [successor],
            }
        self.patch = patch("apps.zzz.submachines.policy", return_value={"rules": rules})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.daily = Daily(None)

    def test_loading_never_releases_payment_or_claim(self):
        self.assertEqual(decide(observation("LOADING")).kind, "wait")
        row = {"scene": "DAILY_300", "intent": "go_store"}
        self.assertTrue(pending({"pending": row}))
        row["receipt"] = {"state": "SENT"}
        self.assertFalse(pending({"pending": row}))
        row["intent"] = "claim_all"
        self.assertTrue(pending({"pending": row}))
        self.assertTrue(pending({"rewards": {"pending": row}}))
        self.assertTrue(pending({"farm_pending": True}))

    def test_counter_fade_then_one_retry(self):
        d = self.daily
        d.agent.last = "DAILY_300"
        d.agent.expected = {"STORE_COUNTER"}

        def counter(t, ready=True):
            return observation("STORE_COUNTER", t, counter_ready=ready)

        self.assertIsNone(d.propose(counter(1, False)))
        first = d.propose(counter(2))
        self.assertEqual(first.operation, "interact")
        d.sent(counter(2), first, 5)
        self.assertIsNone(d.propose(counter(3_000_000_004)))
        self.assertIsNone(d.propose(counter(3_000_000_005, False)))
        second = counter(3_000_000_006)
        retry = d.propose(second)
        self.assertEqual(retry, first)
        self.assertIsNone(d.propose(second))
        d.sent(second, retry, second.frame.captured_ns + 1)
        self.assertIsNone(d.propose(counter(10_000_000_000)))

    def test_hud_after_store_and_targets_once(self):
        d = self.daily
        d.agent.last = "OPENED"
        d.agent.expected = {"WORLD"}
        o = observation("STORE_COUNTER", counter_ready=True)
        f2 = d.propose(o)
        self.assertEqual(f2.operation, "f2")
        t = observation("F2_TARGETS")
        self.assertIsNone(d.propose(t))
        d.sent(o, f2, 1)
        click = d.propose(t)
        self.assertEqual(click.intent, "select_daily_tab")
        d.sent(t, click, 2)
        self.assertIsNone(d.propose(t))

    def test_resume_rejects_edited_command_and_wrong_session(self):
        row = {
            "scene": "WORLD",
            "intent": "open_daily",
            "frame": 2,
            "pair": 1,
            "command": {
                "frame_id": 2,
                "session_id": "a",
                "origin": "WGC",
                "captured_ns": 10,
                "operation": "f2",
                "box_client": None,
            },
            "receipt": {
                "action": "f2",
                "state": "SENT",
                "session_id": "a",
                "frame_id": 2,
                "completed_ns": 15,
            },
        }
        agent = LocalAgent(None)
        self.assertEqual(restore_agent(agent, [row]), 15)
        self.assertTrue(agent.controller.awaiting_tab)
        self.assertIsNone(agent.offer)
        for bad in [
            dict(row, command=dict(row["command"], box_client=[1, 2, 3, 4])),
            dict(row, receipt=dict(row["receipt"], session_id="b")),
            dict(row, pair=0),
            dict(row, result="F2_TARGETS"),
        ]:
            with self.assertRaises(LaunchError):
                restore_agent(LocalAgent(None), [bad])


class CityFund(TestCase):
    def test_xp_readback(self):
        for bad in [
            None,
            [30, 800, 5200],
            [32, 200, 6800],
            [32, 400, 6100],
            [31, 1400, 6800],
        ]:
            self.assertFalse(fund.earned([30, 800, 5200], bad))
        self.assertTrue(fund.earned([30, 800, 5200], [32, 400, 6800]))

    def test_no_double_claim_while_animating(self):
        row = {
            "intent": "claim_task_xp",
            "meter": [30, 800, 5200],
            "receipt": {"state": "SENT", "completed_ns": 4},
        }
        report = {"pending": row}
        scene = observation("FUND_TASKS", 10, fund_claimable=False)
        self.assertFalse(fund.reconcile(scene, [row], report, [31, 0, 6800], "segment"))
        self.assertIsNone(fund.action(scene, [row]))
        self.assertTrue(fund.reconcile(scene, [row], report, [32, 400, 6800], "segment"))
        self.assertIsNone(report["pending"])
        self.assertEqual(fund.action(scene, [row])[0], "levels")
        self.assertFalse(fund.reconcile(scene, [row], report, [32, 400, 6800], "segment"))

    def test_level_overlay_requires_the_sent_claim_and_two_confirmation_labels(self):
        row = {
            "intent": "claim_levels",
            "receipt": {
                "state": "SENT",
                "session_id": "s",
                "action": "reviewed_click",
                "completed_ns": 3,
            },
        }
        a, b = [observation("DAILY_REWARD", n, reward_prompt="确认") for n in (5, 6)]
        a.frame.session_id = b.frame.session_id = "s"
        b.frame.frame_id = 3
        report = {"pending": row}
        self.assertTrue(fund.level_receipt(a, b, [row], report))
        self.assertFalse(fund.level_receipt(a, b, [row], {}))
        b.frame.session_id = "new"
        self.assertFalse(fund.level_receipt(a, b, [row], report))
        b.frame.session_id = "s"
        b.facts.clear()
        self.assertFalse(fund.level_receipt(a, b, [row], report))

    def test_only_matching_prize_after_receipt(self):
        row = {
            "intent": "claim_levels",
            "receipt": {"state": "SENT", "completed_ns": 4},
        }
        report = {"pending": row}
        self.assertFalse(fund.reconcile(observation("BOX_REWARD", 10), [row], report, None, "seg"))
        prize = observation("FUND_PRIZE", 10)
        self.assertIsNone(fund.action(prize, [row]))
        with self.assertRaises(LaunchError):
            fund.reconcile(observation("FUND_PRIZE", 3), [row], report, None, "seg")
        self.assertTrue(fund.reconcile(prize, [row], report, None, "seg"))
        self.assertEqual(fund.action(prize, [row])[0], "ack_levels")
        self.assertIsNone(fund.action(prize, [row, {"intent": "ack_levels"}]))

    def test_full_only_and_daily_receipt_first(self):
        with self.assertRaises(ValueError):
            experiment(free_fund=True)
        done = observation("DONE", engagement=400, rewards_claimed=False)
        self.assertIsNone(fund.next_step(done, None, [], object()))
        done.facts["rewards_claimed"] = True
        self.assertEqual(fund.next_step(done, None, [], object()), ("close_daily", None))
        self.assertIsNone(
            fund.next_step(observation("FUND_TASKS", fund_claimable=True), None, [], object())
        )
