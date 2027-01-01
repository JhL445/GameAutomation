"""Offline checks only. No game launch, control or real account data."""

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from apps.starrail import decide, run_weekly
from apps.starrail.policy import power_step, relic_step, weekly_step


MONDAY = datetime.fromisoformat("2026-12-14T04:00:00+08:00")
EXAMPLE = Path(__file__).resolve().parents[1] / "docs/examples/starrail-policy.json"


class PowerTest(TestCase):
    def test_spend_current_and_reserve_before_fuel(self):
        power = dict(current=27, reserve=330, fuel=5)
        self.assertEqual(power_step(20, power)["expected"], {"开拓力": 20})
        self.assertEqual(power_step(40, power)["expected"], {"开拓力": 27, "后备开拓力": 13})
        power["reserve"] = 3
        expected = {"开拓力": 27, "后备开拓力": 3, "燃料": 2}
        self.assertEqual(power_step(120, power, expected)["decision"], "PAYMENT_VERIFIED")
        power["fuel"] = 1
        self.assertEqual(power_step(120, power)["decision"], "INSUFFICIENT_POWER")
        self.assertEqual(power_step(120, dict(current=27, fuel=5))["decision"], "REVIEW")

    def test_never_accept_jade_other_currency_or_extra_fuel(self):
        power = dict(current=0, reserve=0, fuel=1)
        for payment in (
            {"星琼": 50},
            {"燃料": 1, "星琼": 1},
            {"燃料": 1, "未知": 12},
            {"燃料": True},
            {"燃料": 2},
            {"燃料": 1.0},
            {},
        ):
            with self.subTest(payment=payment):
                self.assertEqual(power_step(30, power, payment)["decision"], "REVIEW")
        self.assertEqual(power_step(30, power, {"燃料": 1})["decision"], "PAYMENT_VERIFIED")
        self.assertEqual(power_step(30, dict(power, reserve=30), {"燃料": 1})["decision"], "REVIEW")


class WeeklyTest(TestCase):
    def setUp(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf8"))
        self.strategy, self.view = data["strategy"], data["view"]

    def test_server_day_boundaries_across_time_zones(self):
        for at, expected in [
            ("2026-12-13T13:59:59-06:00", "SKIP_ECHO"),
            ("2026-12-13T14:00:00-06:00", "READ_ECHO"),
            ("2026-12-15T03:59:59+08:00", "READ_ECHO"),
            ("2026-12-15T04:00:00+08:00", "SKIP_ECHO"),
        ]:
            self.assertEqual(weekly_step({}, {}, datetime.fromisoformat(at))["decision"], expected)
        with self.assertRaises(ValueError):
            weekly_step({}, {}, datetime(2026, 12, 14))

    def test_material_priority_and_top_row_fallback_are_distinct(self):
        target = dict(self.strategy, needs_echo=True, echo_stage="周本乙")
        self.assertEqual(weekly_step(target, self.view, MONDAY)["stage"], "周本乙")
        chosen = dict(self.view, stage="周本乙", at_top=False)
        self.assertEqual(weekly_step(target, chosen, MONDAY)["decision"], "RUN_ECHO_ONCE")
        self.assertEqual(weekly_step(self.strategy, chosen, MONDAY)["decision"], "READ_FIRST_ROW")
        first = weekly_step(self.strategy, self.view, MONDAY)
        self.assertEqual((first["reason"], first["stage"]), ("first_row", self.view["first_row"]))
        missing = dict(self.view, list_complete=True, available=[self.view["first_row"]])
        self.assertEqual(weekly_step(target, missing, MONDAY)["decision"], "REVIEW")
        for need in (None, 0, True):
            self.assertEqual(
                weekly_step(dict(self.strategy, needs_echo=need), self.view, MONDAY)["decision"],
                "REVIEW",
            )

    def test_no_blind_retries_or_cross_day_reuse(self):
        for change in (
            dict(remaining=None),
            dict(remaining=4),
            dict(remaining=True),
            dict(cost=40),
            dict(origin="侵蚀隧洞"),
            dict(target="其他角色"),
            dict(game_day="2026-12-07"),
            dict(remaining=2, before_battle=2),
            dict(remaining=0, before_battle=3),
            dict(payment={"开拓力": 10, "后备开拓力": 20, "星琼": 5}),
        ):
            with self.subTest(change=change):
                self.assertEqual(
                    weekly_step(self.strategy, dict(self.view, **change), MONDAY)["decision"],
                    "REVIEW",
                )

    def test_shared_counter_drives_actual_number_of_runs(self):
        for initial in range(4):
            battles = []

            def exchange(step):
                if step["decision"] == "RUN_ECHO_ONCE":
                    battles.append(step["stage"])
                return dict(self.view, remaining=initial - len(battles))

            end = run_weekly(self.strategy, exchange, clock=lambda: MONDAY, feedback_dir=None)
            self.assertEqual(end["decision"], "ECHO_COMPLETE")
            self.assertEqual(battles, [self.view["first_row"]] * initial)

    def test_navigation_and_payment_need_new_observations(self):
        actions = []
        views = iter(
            [
                dict(self.view, stage=None, at_top=False),
                dict(self.view, stage=None),
                dict(self.view, payment=None),
                self.view,
                self.view,
            ]
        )

        def exchange(step):
            actions.append(step["decision"])
            return next(views)

        end = run_weekly(self.strategy, exchange, clock=lambda: MONDAY, feedback_dir=None)
        self.assertEqual(
            actions,
            ["READ_ECHO", "READ_FIRST_ROW", "SELECT_ECHO", "CHECK_PAYMENT", "RUN_ECHO_ONCE"],
        )
        self.assertEqual(end["decision"], "REVIEW")

    def test_off_day_does_not_request_a_frame(self):
        result = run_weekly(
            {}, self.fail, clock=lambda: datetime.fromisoformat("2026-12-15T13:00:00+08:00")
        )
        self.assertEqual(result["decision"], "SKIP_ECHO")

    def test_recheck_target_after_materials_are_filled(self):
        strategy = dict(self.strategy, needs_echo=True, echo_stage="周本乙")
        battles = []
        view = dict(self.view, remaining=2)

        def exchange(step):
            if step["decision"] == "SELECT_ECHO":
                view["stage"] = step["stage"]
            elif step["decision"] == "RUN_ECHO_ONCE":
                battles.append(step["stage"])
                view["remaining"] -= 1
                strategy["needs_echo"] = False
            return view

        result = run_weekly(strategy, exchange, clock=lambda: MONDAY, feedback_dir=None)
        self.assertEqual(result["decision"], "ECHO_COMPLETE")
        self.assertEqual(battles, ["周本乙", self.view["first_row"]])

    def test_stale_selection_is_not_sent_twice_and_leaves_feedback(self):
        actions = []

        def exchange(step):
            actions.append(step["decision"])
            return dict(self.view, stage=None)

        with TemporaryDirectory() as folder:
            end = run_weekly(self.strategy, exchange, clock=lambda: MONDAY, feedback_dir=folder)
            self.assertEqual(actions, ["READ_ECHO", "SELECT_ECHO"])
            self.assertEqual(end["decision"], "REVIEW")
            self.assertTrue((Path(folder) / end["note"]).is_file())


class DropTest(TestCase):
    def setUp(self):
        self.plan = json.loads(EXAMPLE.read_text(encoding="utf8"))["strategy"]
        self.relic = {
            "mark": "none",
            "set": "戏梦点星的伶人",
            "level": 0,
            "stars": 5,
            "slot": "躯干",
            "main": "暴击伤害10.3%",
            "active_lines": 3,
            "substats": ["防御力16", "暴击率3.2%", "效果抵抗3.8%", "速度2"],
        }
        self.view = dict(
            origin="历战余响",
            new_drop=True,
            set_verified=True,
            target=self.plan["target"],
            relic=self.relic,
        )

    def test_only_verified_weekly_off_target_sets_bypass_rules(self):
        self.relic.update({"set": "野穗伴行的快枪手", "substats": None})
        result = relic_step(self.plan, self.view)
        self.assertEqual(result, dict(decision="MARK_DISCARD", reason="weekly_outside_target"))
        for change in (
            dict(origin="侵蚀隧洞"),
            dict(origin=None),
            dict(set_verified=False),
            dict(target="另一角色"),
            dict(new_drop=None),
        ):
            result = relic_step(self.plan, dict(self.view, **change))
            self.assertEqual(result["decision"], "KEEP")
            self.assertIn("feedback", result)
        for change in (
            dict(target_sets_complete=False),
            dict(target_sets=[]),
            dict(target_sets=["未知"]),
        ):
            self.assertIn("feedback", relic_step(dict(self.plan, **change), self.view))
        for mark in ("lock", "discard"):
            self.relic["mark"] = mark
            self.assertEqual(relic_step(self.plan, self.view)["decision"], "KEEP")

    def test_perfect_companion_piece_keeps_its_own_rule_in_normal_stage(self):
        self.relic.update(
            {
                "set": "贪噬禁果的异端",
                "slot": "头部",
                "main": "生命值112",
                "active_lines": 4,
                "substats": ["暴击率2.5%", "速度2", "防御力19", "暴击伤害6.4%"],
            }
        )
        normal = dict(self.view, origin="侵蚀隧洞")
        self.assertEqual(relic_step(self.plan, normal)["decision"], "MARK_LOCK")
        self.relic["substats"][0] = "攻击力19"
        self.assertEqual(relic_step(self.plan, normal)["decision"], "MARK_DISCARD")
        self.relic["substats"][3] = "效果抵抗4.3%"
        self.assertEqual(relic_step(self.plan, normal)["decision"], "MARK_DISCARD")

    def test_target_needs_slot_rule_and_explicit_preview_setting(self):
        self.relic["active_lines"] = 4
        self.assertEqual(relic_step(self.plan, self.view)["decision"], "MARK_LOCK")
        self.relic["active_lines"] = 3
        rule = self.plan["relic_rules"][self.relic["set"]]["躯干"]["暴击伤害"]
        rule["include_preview"] = False
        self.assertEqual(
            relic_step(self.plan, self.view),
            dict(decision="MARK_DISCARD", reason="insufficient_effective", hits=1),
        )
        rule["keep_min"] = 1  # Older strategy files no longer enable near-perfect retention.
        self.assertEqual(relic_step(self.plan, self.view)["decision"], "MARK_DISCARD")
        rule["effective"] = ["错误词条", "速度"]
        self.assertIn("feedback", relic_step(self.plan, self.view))
        self.relic["substats"].pop()
        self.assertIn("feedback", relic_step(self.plan, self.view))

    def test_ood_keeps_one_note_and_replay_does_not_write(self):
        self.relic["slot"] = "未知"
        request = dict(
            kind="relic", strategy=self.plan, view=dict(self.view, frame_id=1, session_id="demo")
        )
        self.assertNotIn("note", decide(request, feedback_dir=None))
        with TemporaryDirectory() as folder:
            result = decide(request, feedback_dir=folder)
            self.assertEqual(result["decision"], "KEEP")
            changed = deepcopy(request)
            changed["view"]["frame_id"] += 1
            self.assertEqual(result["note"], decide(changed, feedback_dir=folder)["note"])
            (path,) = Path(folder).glob("*.json")
            note = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(note["frame_id"], 1)
            self.assertEqual(note["facts"]["relic"], self.relic)

    def test_known_main_outside_positive_rules_is_discarded(self):
        normal = dict(self.view, origin="侵蚀隧洞")
        self.relic["main"] = "防御力8.6%"
        self.assertEqual(
            relic_step(self.plan, normal),
            dict(decision="MARK_DISCARD", reason="insufficient_effective", hits=1),
        )
        self.relic["substats"] = None
        self.assertEqual(relic_step(self.plan, normal)["decision"], "KEEP")
        for change in (
            dict(main="未知8.6%"),
            dict(main="速度4"),
            dict(main="暴击率5.4%"),
            dict(slot="未知"),
            dict(level=1),
            dict(stars=4),
            dict(set="新套装"),
            dict(mark="lock"),
        ):
            item = dict(self.relic, **change)
            self.assertEqual(relic_step(self.plan, dict(normal, relic=item))["decision"], "KEEP")

    def test_companion_atk_boots_only_lock_when_perfect(self):
        normal = dict(self.view, origin="侵蚀隧洞")
        self.relic.update(
            {
                "set": "贪噬禁果的异端",
                "slot": "脚部",
                "main": "攻击力6.9%",
                "substats": ["攻击力16", "生命值3.4%", "速度2", "防御力4.3%"],
            }
        )
        self.assertEqual(relic_step(self.plan, normal)["decision"], "MARK_DISCARD")
        self.relic["substats"][1] = "暴击率2.9%"
        self.assertEqual(relic_step(self.plan, normal)["decision"], "KEEP")
        self.assertEqual(relic_step(self.plan, normal)["reason"], "variable_main_keep")
        self.relic["active_lines"] = 4
        self.relic["substats"][3] = "暴击伤害5.8%"
        self.assertEqual(relic_step(self.plan, normal)["decision"], "MARK_LOCK")
