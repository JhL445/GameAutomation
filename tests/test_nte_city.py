"""Offline NTE city safety boundaries, including an optional private replay."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from apps.nte.gallery import Gallery, batches
from apps.nte.strategy import CURSE, GALLERY, SOURCE, choose
from ext_intf import LaunchError


class CityCases(TestCase):
    def test_timeout_at_gallery_book_requires_unchanged_first_batch(self):
        d = dict(
            gallery_step="arena",
            batch=1,
            spent=0,
            ledger=[],
            pending=None,
            balance=360,
            costs=batches(360),
            target={"book_verified": True},
        )
        port = Mock()
        port.balance.return_value = 360
        report = Mock()
        run = Gallery(port, report)
        run.flow.current = "combat"
        for bad in (
            dict(pending="claim_80"),
            dict(spent=40),
            dict(ledger=[{"cost": 40}]),
            dict(book_reentry=True),
            dict(batch=2),
            dict(active_hp="low"),
            dict(claim_evidence={"frame": 1}),
            dict(costs=[80]),
            dict(balance=320),
        ):
            with self.assertRaises(LaunchError):
                run.return_to_book(dict(d, **bad))
        report.assert_not_called()
        run.return_to_book(d)
        self.assertEqual(run.flow.current, "entry")
        self.assertEqual(report.call_args.kwargs["gallery_step"], "book")
        self.assertEqual(d["ledger"], [])
        port.perform.assert_not_called()

    def test_four_doubles_and_single_not_a_fifth_double(self):
        self.assertEqual(batches(360), [80] * 4 + [40])
        for i in range(40, 361):
            costs = batches(i)
            self.assertLessEqual(sum(costs), i)
            self.assertLess(i - sum(costs), 40)
            self.assertLessEqual(costs.count(40), 1)
        for i in [None, False, 39, 361]:
            with self.assertRaises(LaunchError):
                batches(i)

    def test_goal_and_book_are_independent(self):
        target = {
            "source": SOURCE,
            "name": "妮夏",
            "set": CURSE,
            "location": "雕塑展馆",
            "verified": True,
            "book_verified": True,
        }

        def plan(**changes):
            return choose("test", "2026-12-22", {**target, **changes})

        self.assertEqual(plan().key, GALLERY)
        from apps.combo_library import Battle, NTE_COIN_168, select
        from dataclasses import asdict

        current = plan(package="1.6.9")
        self.assertEqual(current.version, "1.6.9")
        self.assertEqual(
            select(Battle("nte", current.version, *GALLERY, NTE_COIN_168, 1)).battle.version,
            current.version,
        )
        self.assertEqual(plan(package="1.6.10").version, "1.6.10")
        self.assertEqual(plan(package="2.0.0").version, "2.0.0")
        with self.assertRaises(LaunchError):
            plan(package=None)
        with self.assertRaises(LaunchError):
            choose(
                "test", current.day, dict(target, package=current.version), external=asdict(plan())
            )
        for k in target:
            self.assertNotEqual(plan(**{k: None}).key, GALLERY)

    def test_memory_is_scoped_to_target_package_and_account(self):
        from apps.nte.city import city_memory, confirmed_present

        old = dict(name="妮夏", item="blue_bag", stock=69, left=3, daily=10, affinity="705/2000")
        new = dict(old, stock=68, left=2, daily=9, affinity="1125/2000")
        self.assertTrue(confirmed_present(old, new))
        self.assertFalse(confirmed_present(old, dict(new, left=3)))
        self.assertFalse(confirmed_present(old, dict(new, stock=67)))
        prev = dict(
            game="nte",
            account="a",
            package="1.6.8",
            day="2026-12-22",
            present_result=new,
            present_review={"choice": "advance"},
            income_confirmed=41785,
        )
        options = ("a", "2026-12-23", "1.6.8")
        self.assertEqual(
            city_memory(prev, *options), {"approved_present": {"name": "妮夏", "item": "blue_bag"}}
        )
        self.assertEqual(city_memory(dict(prev, account="b"), *options), {})
        self.assertEqual(city_memory(dict(prev, package="1.6.7"), *options), {})
        same = city_memory(prev, "a", prev["day"], "1.6.8")
        self.assertEqual(same["present_result"], new)
        with self.assertRaises(LaunchError):
            city_memory(dict(prev, spent=80), "a", prev["day"], "1.6.8")

    def test_low_bar_is_not_an_empty_frame(self):
        import numpy as np

        from visual_processing.games.nte_city import health_check

        sample = np.zeros((1080, 1920, 3), np.uint8)
        self.assertEqual(health_check(sample), "unknown")
        sample[1012:1017, 819:850] = 255
        self.assertEqual(health_check(sample), "low")
        sample[1012:1017, 819:905] = 255
        self.assertEqual(health_check(sample), "ok")

    def test_progress_requires_level_reward_check(self):
        from scripts.nte_daily import VERSION, already_complete

        row = dict(
            game="nte",
            version=VERSION,
            mode="production",
            day="2026-12-22",
            account="a",
            status="complete",
            activity=100,
            boxes=5,
            pass_tasks=4,
            signin="today_claimed",
            gallery_step="daily",
        )
        self.assertFalse(already_complete(row, "a", row["day"]))
        row.update(gallery_step="done", pass_rewards="verified")
        self.assertTrue(already_complete(row, "a", row["day"]))

    def test_pending_spend_recovery_does_not_pay_again(self):
        from unittest.mock import patch

        from apps.nte.strategy import Plan

        plan = Plan("a", "2026-12-22", "妮夏", *GALLERY, "external", version="1.6.8")
        d = dict(
            package="1.6.8",
            activity=70,
            target=dict(book_verified=True, name=plan.target),
            gallery_step="receipt",
            costs=[80],
            spent=0,
            balance=80,
            ledger=[],
            pending="claim_80",
            trace="local",
        )
        port = Mock()
        port.s.state = d
        port.s.observe.return_value = "GALLERY_REWARD"
        port.s.pair = [SimpleNamespace(frame_id=2)]
        port.balance.return_value = 80
        with (
            patch("apps.nte.gallery.reviewed_portraits", return_value=[1] * 4),
            patch("apps.nte.lineup.bind_gallery_hud", return_value=True),
        ):
            with self.assertRaises(LaunchError):
                Gallery(port, d.update, plan=plan).run_city()
        port.s.submit.assert_not_called()
        port.perform.assert_not_called()
        self.assertEqual((d["spent"], d["pending"]), (0, "claim_80"))

    def test_current_plan_can_be_restored_without_another_agent(self):
        from dataclasses import asdict
        from apps.nte.strategy import supervised_plan
        from unittest.mock import Mock

        goal = dict(
            name="妮夏",
            set=CURSE,
            source=SOURCE,
            location="雕塑展馆",
            verified=True,
            book_verified=True,
        )
        initial = choose("local", "2026-12-22", goal)
        advisor = Mock()
        advisor._ask.return_value = {"choice": "gallery"}
        frozen = supervised_plan(advisor, "local", "2026-12-22", goal, initial)
        self.assertEqual(frozen.version, "1.6.8")
        self.assertEqual(frozen.key, GALLERY)
        self.assertEqual(choose("local", "2026-12-22", goal, external=asdict(frozen)), frozen)
        advisor._ask.assert_called_once()
        with self.assertRaises(LaunchError):
            choose("local", "2026-12-22", goal, external=asdict(frozen), bag_full=True)
