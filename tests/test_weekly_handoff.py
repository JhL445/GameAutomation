"""Offline regressions for weekly navigation, remaining power and optional menus."""

from datetime import timedelta
from unittest import TestCase

from apps.starrail.monitor import honor_status
from apps.starrail.policy import ECHO
from tests.test_daily_automation import NOW, daily, obs, route


class WeeklyHandoff(TestCase):
    def setUp(self):
        self.r = route(NOW - timedelta(days=1), needs_echo=False)
        self.r.snapshot["daily"] = daily()

    def test_moving_guide_can_reach_weekly_after_more_than_five_scrolls(self):
        r = self.r
        for i in range(9):
            frame = obs(
                "GUIDE_CATEGORIES",
                dict(
                    categories=[
                        (name, [0, 520 + 132 * j - i * 33, 100, 800])
                        for j, name in enumerate(("一", "二"))
                    ]
                ),
                n=i + 1,
            )
            self.assertEqual(r._guide_scroll(frame, down=True).intent, "FIND_ECHO")
        for _ in range(2):
            self.assertEqual(r._guide_scroll(frame, down=True).intent, "FIND_ECHO")
        self.assertEqual(r._guide_scroll(frame, down=True).intent, "REVIEW")

    def test_weekly_then_cavern_never_refills_after_daily_or_exceeds_explicit_cap(self):
        r = self.r
        r.snapshot.update(
            allocation="weekly_then_cavern",
            battles=[dict(origin=ECHO, runs=1, after=dict(current=v)) for v in (270, 240, 211)],
        )
        r.echo_remaining, r.origin, r.phase = 0, "侵蚀隧洞", "stage"
        for limit, balance, expected in ((5, 211, 2), (8, 211, 5), (8, 132, 3), (8, 39, 0)):
            r.limit = r.runs = limit
            r.expected_count = None
            r.snapshot["battles"][-1]["after"]["current"] = balance
            self.assertEqual(r._remaining_allocation(), expected > 0)
            frame = obs(
                "STAGE",
                dict(
                    stage=r.strategy["stage"],
                    difficulty="VI",
                    origin=r.origin,
                    runs=1,
                    cost=40,
                    power=dict(current=balance, cap=300, reserve=298),
                ),
                "runs_more",
            )
            step = r._battle(frame)
            self.assertEqual(step.intent, "INCREASE_RUNS" if expected else "REVIEW")
            if expected:
                self.assertEqual(r.snapshot["power_allocation"]["runs"], expected)
            self.assertNotIn("pending_battle", r.snapshot)

    def test_phone_with_verified_shifted_row_checks_events_without_crediting_honor(self):
        r = self.r
        r.phase = "phone"
        phone = obs("PHONE", {"honor_entry": "not_listed"}, "events", "guide")
        phone.elements[0]["label"] = "旅情事记"
        self.assertEqual(r.step(phone).intent, "OPEN_EVENTS")
        self.assertEqual(honor_status(r.snapshot), "本轮未见入口")
        self.assertEqual(r.snapshot["rewards"]["pass_rewards"], "unverified")
