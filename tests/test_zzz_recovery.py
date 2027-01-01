"""Injected failures for ZZZ. No installed game, traces, input driver or Terra needed."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.launcher.monitor import profile_html
from apps.recovery import Supervisor
from apps.zzz import live_v2, vision_policy
from apps.zzz.build import SUNBRINGER
from apps.zzz.campaign import Campaign
from apps.zzz.closing import close_tasks
from apps.zzz.controller import reward_source
from apps.zzz.monitor import Monitor, atomic
from apps.zzz.submachines import LocalAgent
from apps.zzz.supervision import RouteWatch
from ext_intf import LaunchError
from tests.test_zzz_ia import obs, propose, receipt
from tests.test_zzz_live_v2 import live
from visual_processing.levels.zzz import VERSION


def daily():
    rules = {
        "WORLD": ("open_daily", "f2", None, ["DAILY_FULL"]),
        "MONTHLY": ("ack_monthly", "click_element", (960, 922), ["WORLD"]),
        "DAILY_FULL": ("claim_all", "click_element", (1570, 300), ["DAILY_REWARD"]),
        "DONE": ("finish", "finish", None, []),
    }
    data = {
        key: {"intent": intent, "operation": op, "point": p, "next": dest}
        for key, (intent, op, p, dest) in rules.items()
    }
    with patch("apps.zzz.submachines.policy", return_value={"rules": data}):
        return LocalAgent(Path())


def item(o):
    return SimpleNamespace(observation=o, decision=vision_policy.decide(o))


def detail(n, fingerprint="0000", mark="new"):
    o = obs(
        "DISC_DETAIL",
        n,
        disc={"series": "wing", "lines": 4, "mark": mark, "fingerprint": fingerprint},
    )
    o.issues.append("disc_attributes_unreadable")
    return o


def patrol():
    a = LocalAgent(Path(), "disc", budget=120)
    c = a.controller
    c.phase, c.power = "RESULT", 168
    for i in (1, 2):
        o = obs("DISC_RESULT", i, power=108, cost=60, drops=[0])
        propose(a, o)
    a.confirm(receipt(o))
    return a


class RoutineTests(TestCase):
    def test_login_overlay_deadline_does_not_require_three_action_retries(self):
        w = RouteWatch(Supervisor("zzz", Mock()), daily())
        w.sent("READY", "enter_world")
        loc = SimpleNamespace(status="wait", attempts=0, node=None)
        self.assertIsNone(w.inspect(obs("UNKNOWN", 1), loc, 100))
        self.assertEqual(w.inspect(obs("UNKNOWN", 2), loc, 106), "timeout")

    def test_missing_animation_needs_fresh_four_tiers_and_never_reclaims(self):
        a = daily()
        for n in (1, 2):
            o = obs("DAILY_FULL", n, engagement=400, rewards_claimed=False)
            p = propose(a, o)
        self.assertEqual(p.intent, "claim_all")
        a.confirm(receipt(o))
        for n in (3, 4):
            self.assertIsNone(
                propose(a, obs("DAILY_FULL", n, engagement=400, rewards_claimed=False))
            )
        self.assertIsNone(propose(a, obs("DONE", 5, engagement=400, rewards_claimed=False)))
        self.assertIsNone(propose(a, obs("DONE", 6, engagement=400, rewards_claimed=True)))
        self.assertEqual(a.workflow.current, "daily")
        self.assertEqual(
            propose(a, obs("DONE", 7, engagement=400, rewards_claimed=True)).operation,
            "finish",
        )
        self.assertEqual(
            reward_source([{"scene": "DAILY_FULL", "result": "DONE"}]),
            "claimed_this_run",
        )

    def test_monthly_after_first_f2_is_locally_recoverable_once(self):
        a = daily()
        w = RouteWatch(Supervisor("zzz", Mock()), a)
        for n, scene in enumerate(["WORLD"] * 2 + ["MONTHLY"] * 3 + ["WORLD"] * 2, 1):
            o = obs(scene, n)
            loc = a.workflow.locator.observe(o, vision_policy.decide(o))
            self.assertIsNone(w.inspect(o, loc, n))
            p = a.observe(o, loc)
            if n in (2, 4, 7):
                self.assertEqual(p.intent, "ack_monthly" if n == 4 else "open_daily")
                a.confirm(receipt(o, "reviewed_click" if n == 4 else "f2"))
                w.sent(scene, p.intent)
            else:
                self.assertIsNone(p)
        self.assertFalse(a.controller.late_monthly())
        w.owner.advisor.review.assert_not_called()

    def test_three_missing_pairs_leave_disc_untouched_and_allow_verified_next_run(self):
        a = patrol()
        for n in range(3, 8):
            self.assertIsNone(propose(a, detail(n)))
        self.assertEqual(len(a.controller.unreadable), 2)
        self.assertEqual(propose(a, detail(8)).operation, "escape")
        a.confirm(receipt(detail(8), "escape"))
        self.assertEqual(a.controller.history, ["review"])
        for n in (9, 10):
            p = propose(a, obs("DISC_RESULT", n, power=108, cost=60, drops=[0]))
        self.assertEqual(p.intent, "DISC_AGAIN")
        self.assertTrue(a.controller.needs_review)
        self.assertEqual(a.controller.history, ["review"])

    def test_inconsistent_identity_blocks_even_a_skip(self):
        a = patrol()
        for n in range(3, 9):
            self.assertIsNone(propose(a, detail(n, "0000" if n < 5 else "ffff")))
        self.assertIn("identity", a.reason)
        self.assertFalse(a.controller.history)

    def test_never_defer_a_sent_mark(self):
        a = patrol()
        a.controller.mark = "discard"
        for n in range(3, 12):
            self.assertIsNone(propose(a, detail(n)))
        self.assertFalse(a.controller.needs_review)

    def test_delayed_mark_waits_then_accepts_same_disc_without_resending(self):
        a = patrol()
        d = {"series": "wing", "lines": 3, "mark": "new", "fingerprint": "0000"}
        for n in (3, 4, 5, 6):
            o = obs(
                "DISC_DETAIL",
                n,
                disc=d,
                attributes=dict(slot=1, main="hp", subs=["hp%", "ap", "def"]),
            )
            p = propose(a, o)
        self.assertEqual(p.intent, "discard")
        a.confirm(receipt(o))
        for n in range(7, 11):
            self.assertIsNone(
                propose(
                    a,
                    obs(
                        "DISC_DETAIL",
                        n,
                        disc=d,
                        attributes=dict(slot=1, main="hp", subs=["hp%", "ap", "def"]),
                    ),
                )
            )
        self.assertIsNone(a.reason)
        for n in (11, 12):
            p = propose(a, obs("DISC_DETAIL", n, disc=d | {"mark": "discard"}))
        self.assertEqual(p.intent, "back_to_rewards")
        self.assertFalse(a.controller.history)

    def test_no_mark_confirmation_holds_instead_of_leaving(self):
        a = patrol()
        for n in range(3, 13):
            o = obs(
                "DISC_DETAIL",
                n,
                attributes=dict(slot=1, main="hp", subs=["hp%", "ap", "def"]),
                disc={
                    "series": "wing",
                    "lines": 3,
                    "mark": "new",
                    "fingerprint": "0000",
                },
            )
            p = propose(a, o)
            if n == 6:
                a.confirm(receipt(o))
            else:
                self.assertIsNone(p)
        self.assertIn("mismatch", a.reason)
        self.assertTrue(a.controller.item)
        self.assertFalse(a.controller.history)

    def test_early_rotation_keeps_the_same_step_until_cooldown(self):
        with patch("apps.zzz.submachines.policy", return_value={"rules": {}, "team": True}):
            a = LocalAgent(Path(), "material")
        c = a.controller
        c.agent.phase = "YIXUAN"
        c.agent.attacks = 4
        c.agent.combo = SimpleNamespace(steps=[None] * 4 + [("FUFU", "zzz_special", 0.45)])
        c.first, c.gate = 1, 2_450_000_000
        for n in (40, 41, 47, 48):
            self.assertIsNone(propose(a, obs("FUFU", n, active_slot=2)))
        self.assertEqual(c.agent.attacks, 4)
        self.assertEqual(propose(a, obs("FUFU", 49, active_slot=2)).operation, "zzz_special")


class CampaignRecoveryTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(live_v2, "LEDGER", self.root / "ledger.json"))
        self.m = Monitor(self.root, "offline", VERSION)
        self.training = {
            "target": SUNBRINGER.target,
            "completed": True,
            "stage": SUNBRINGER.stage,
        }
        self.m.update({}, training=self.training)

    def begin(self, **kw):
        c = Campaign(self.m, **kw)
        c.start()
        return c

    def test_budget_low_never_calls_planner_or_needs_meter(self):
        c = Campaign(self.m, budget=59)
        provider = Mock()
        c.start(provider)
        c.authorize(daily=True, pending=False, power=None)
        provider.assert_not_called()
        self.assertEqual(c.workflow.current, "refresh")
        self.assertEqual(c.run["farming"], "budget_low")
        self.assertIsNone(c.selection)

    def test_daily_committed_before_meter_then_optional_failure_no_terra(self):
        c = self.begin()
        stream, ctrl = Mock(), Mock()
        rows = [live("DONE", i, engagement=400, rewards_claimed=True) for i in range(1, 7)]
        stream.take.side_effect = [item(o) for o in rows]
        host = live_v2.Live(None, rows[0].frame.window, self.root, {})
        host.campaign = c
        host.supervisor.advisor = Mock(cancel=None)
        stats = {"actions": []}

        def unreadable(*pair):
            self.assertTrue(self.m.view()["current"]["daily"])
            self.assertEqual(self.m.view()["current"]["activity"], 400)

        with (
            patch("apps.zzz.live_v2.MenuRewards") as menus,
            patch("apps.zzz.live_v2.LEDGER", self.root / "ledger.json"),
            patch("visual_processing.games.zzz_energy.pair_energy", side_effect=unreadable),
        ):
            menus.return_value.signin.return_value = False
            host.drive(daily(), stats, stream, ctrl, Mock())
        self.assertEqual(stats["meter_rechecks"], [[3, 4], [5, 6]])
        c.authorize(
            daily=host.status["daily_verified"],
            pending=False,
            power=stats["power_after"],
            meter_exhausted=stats["meter_exhausted"],
        )
        self.assertEqual(c.workflow.current, "refresh")
        self.assertIn("未进本", profile_html("zzz", self.m.view()))
        host.supervisor.advisor.review.assert_not_called()
        ctrl.perform.assert_not_called()

    def test_unresolved_debit_cannot_use_the_free_exit(self):
        rows = [live("CHECK_POWER", i, power_check=False) for i in range(1, 6)]
        host = live_v2.Live(None, rows[0].frame.window, self.root, {"farm_pending": True})
        stream = Mock()
        stream.take.side_effect = [item(o) for o in rows[1:]]
        with (
            patch("visual_processing.games.zzz_energy.pair_energy", return_value=None),
            self.assertRaises(LaunchError),
        ):
            host.terminal_power(stream, rows[0], {})
        self.assertTrue(host.status["farm_pending"])

    def test_pending_blocks_even_after_daily_and_meter_exhaustion(self):
        c = self.begin()
        c.verify_daily(daily=True, pending=False)
        with self.assertRaises(ValueError):
            c.authorize(daily=True, pending=True, power=None, meter_exhausted=True)
        self.assertEqual(c.workflow.current, "select")
        self.assertIsNone(c.selection)

    def test_deferred_patrol_never_becomes_history_or_another_batch(self):
        c = self.begin(production=True)
        atomic(
            self.m.folder / "answer.json",
            c.request | {"stage": SUNBRINGER.stage, "rules": "perfect-v1", "analysis": "test"},
        )
        c.authorize(daily=True, pending=False, power=168)
        c.observe_patrol([(168, 108)], ["discard"])
        for pairs, marks in (
            ([(168, 109)], ["discard", "review"]),
            ([(168, 108)], ["review"]),
        ):
            with self.assertRaises(ValueError):
                c.defer_patrol(pairs, marks)
        c.defer_patrol([(168, 108)], ["discard", "review"])
        self.assertEqual(c.workflow.current, "refresh")
        c.finish(self.training)
        self.assertEqual(c.run["spent"], 60)
        self.assertEqual(c.run["rounds"], 0)
        self.assertFalse(self.m.history.exists())
        self.assertIn("未再战", profile_html("zzz", self.m.view()))

    def test_known_training_tab_with_no_target_preserves_old_snapshot(self):
        c = self.begin()
        original = self.m.view()["snapshot"]
        c.authorize(daily=True, pending=False, power=0)
        with self.assertRaises(ValueError):
            c.finish(None)
        stream, ctrl = Mock(), Mock()
        rows = [live("DISC_TRAINING", i, training=None) for i in range(1, 7)]
        stream.take.side_effect = [item(o) for o in rows]
        host = live_v2.Live(None, rows[0].frame.window, self.root, {})
        with (
            patch("apps.zzz.closing.ObservationStream", return_value=nullcontext(stream)),
            patch("apps.zzz.closing.MenuRewards") as menus,
        ):
            menus.return_value.report = {"review": [], "pending": None}
            menus.return_value.steps.routes = {}
            c.finish(close_tasks(host, None, ctrl, c, live_v2.check_window))
        self.assertEqual(c.run["refresh"], "unverified")
        self.assertEqual(self.m.view()["snapshot"], original)
        ctrl.perform.assert_not_called()
