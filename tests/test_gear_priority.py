"""No game, input driver, external agent, or private data needed."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.gear_advice import freeze_discs, screen_initial, valid_rule, discs
from apps.zzz import recycle
from apps.zzz.build import SUNBRINGER, assess
from apps.zzz.submachines import Patrol
from ext_intf import LaunchError
from ext_intf.control import Receipt
from ext_intf.frame_capture import Frame
from visual_processing.games.zzz_recycle import View


class InitialRolls(TestCase):
    def grade(self, stats, matched=True, core=("er", "em")):
        return screen_initial(
            "hp", stats, matched=matched, core=core, good=["atk", "em", "er", "atk%"]
        )

    def test_three_need_all_three_effective_not_the_four_line_priority(self):
        self.assertEqual(self.grade(["atk", "em", "atk%"])[0], "lock")
        self.assertEqual(self.grade(["er", "em", "def"])[0], "discard")
        self.assertEqual(self.grade(["atk", "em", "er"], False), ("review", "off_main_keep"))

    def test_four_needs_two_real_hits_and_entire_target_priority(self):
        for extra in (["def", "cd"], ["def", "atk"], ["atk", "atk%"]):
            self.assertEqual(self.grade(["er", "em", *extra])[0], "lock")
        self.assertEqual(self.grade(["er", "atk", "atk%", "def"])[0], "discard")
        self.assertEqual(self.grade(["er", "cd", "cr", "def"], core=["er"])[0], "discard")
        self.assertEqual(self.grade(["er", "em", "def", "cd"], False), ("review", "off_main_keep"))
        self.assertEqual(self.grade(["er", "em", "def", "cd"], core=[])[0], "review")
        for incomplete in (["er", "em"], ["er", "em", "em"], ["er", "em", None, "atk"]):
            self.assertEqual(self.grade(incomplete)[0], "review")

    def test_stale_three_discard_is_not_authority_and_main_is_not_a_hit(self):
        table = discs()["preset"]
        table["star"]["three"] = "discard"
        rules = freeze_discs(table)["rules"]
        table["star"]["core"].clear()
        self.assertFalse(valid_rule(table["star"], discs()))
        disc = NS(mark="new", series="star", lines=3)
        fields = dict(slot=4, main="cr", rules=rules)
        self.assertEqual(assess(SUNBRINGER, disc, subs=["def%", "cd", "pen"], **fields)[0], "lock")
        disc.lines = 4
        self.assertEqual(
            assess(SUNBRINGER, disc, subs=["hp", "cd", "hp%", "atk%"], **fields)[0], "discard"
        )
        self.assertEqual(
            assess(SUNBRINGER, disc, subs=["def%", "cd", "hp%", "atk%"], **fields)[0], "lock"
        )

    def test_nonfixed_main_two_hits_is_a_floor_not_a_lock(self):
        rule = dict(discs()["preset"]["star"], good=["def%", "cd"], core=["cd"])
        self.assertTrue(valid_rule(rule, discs()))
        disc = NS(mark="new", series="star", lines=3)

        def grade(slot, main, stats):
            disc.lines = len(stats)
            return assess(SUNBRINGER, disc, subs=stats, slot=slot, main=main, rules={"star": rule})

        self.assertEqual(grade(4, "cr", ["def%", "cd", "hp"]), ("review", "variable_main_keep"))
        self.assertEqual(grade(1, "hp", ["def%", "cd", "atk"])[0], "discard")
        self.assertEqual(grade(4, "hp%", ["def%", "cd", "atk"])[0], "discard")
        self.assertEqual(grade(4, "cr", ["def%", "hp", "atk"])[0], "discard")
        self.assertEqual(grade(4, "cr", ["def%", "cd", "hp", "atk"])[0], "lock")
        rule.update(good=["def%", "cd", "pen"], core=["cd"])
        self.assertEqual(
            grade(4, "cr", ["def%", "pen", "hp", "atk"]), ("review", "variable_main_keep")
        )

    def test_first_party_offer_requires_priority_not_a_protection_guess(self):
        from apps.farm_advice import valid_advice, valid_cards

        req = dict(game="nte", kind="plan", farm={"sets": {"gallery": ["甲"]}})
        old = {
            "甲": dict(
                main=["光"], subs=["暴击率", "暴击伤害", "攻击力%"], hold_if=["暴击率", "暴击伤害"]
            )
        }
        self.assertTrue(valid_cards(old, ["甲"]))
        self.assertFalse(valid_advice(req, "gallery", dict(cards=old)))
        old["甲"]["core"] = ["攻击力%"]
        self.assertTrue(valid_advice(req, "gallery", dict(cards=old)))
        old["甲"]["core"] = ["防御力"]
        self.assertFalse(valid_advice(req, "gallery", dict(cards=old)))

    def test_intentional_keep_does_not_turn_into_an_unreadable_disc(self):
        patrol = Patrol(120)
        patrol.phase, patrol.slots = "DETAIL", [0]
        facts = dict(
            disc=dict(series="star", lines=4, mark="new", fingerprint="a0"),
            attributes=dict(slot=5, main="ether", subs=["cr", "cd", "hp", "ap"]),
        )
        obs = NS(scene="DISC_DETAIL", facts=facts, frame=NS(frame_id=1))
        self.assertIsNone(patrol.propose(obs))
        obs.frame.frame_id = 3
        action = patrol.propose(obs)
        self.assertEqual(action.intent, "back_to_rewards")
        patrol.sent(obs, action, 10)
        self.assertFalse(patrol.needs_review)
        self.assertEqual(patrol.history, ["keep"])
        self.assertEqual(patrol.audit[-1]["reason"], "off_main_keep")


class CapacityDetour(TestCase):
    def test_mixed_selection_is_cleared_and_never_reused(self):
        for invalid in (View("mixed", 300), View("selected", 299), View("unsafe_filter")):
            fsm = recycle.Recycle()
            for v, expected in [
                (View("mixed", 298), "clear"),
                (View("empty"), "quick"),
                (View("no_filter"), "discarded_only"),
                (View("discarded_only", 1718), "apply"),
            ]:
                self.assertEqual(fsm.advance(v), expected)
            with self.assertRaises(LaunchError):
                fsm.advance(invalid)

    def test_cannot_reenter_or_expand_an_empty_filter(self):
        fsm = recycle.Recycle()
        self.assertIsNone(fsm.advance(View("confirm_s")))
        fsm.advance(View("empty"))
        with self.assertRaises(LaunchError):
            fsm.advance(View("unsafe_filter"))
        fsm.advance(View("no_filter"))
        with self.assertRaises(LaunchError):
            fsm.advance(View("discarded_only", 0))

    def exercise(self, *, repeat=False, claimed=300, mode="production", prior=None):
        patrol = Patrol(120)
        patrol.phase, patrol.power = "CHARGED", 120
        if repeat:
            patrol.rounds, patrol.runs, patrol.history = [(180, 120)], 1, ["keep"]
            patrol.budget -= 60
        scene = "DISC_RESULT" if repeat else "DISC_TEAM"
        sid = "a" * 32
        parent = dict(
            frame=2,
            scene=scene,
            intent="DISC_AGAIN" if repeat else "DISC_TEAM",
            receipt=dict(
                frame_id=2, session_id=sid, action="reviewed_click", state="SENT", completed_ns=4
            ),
        )
        status = dict(mode=mode, daily_verified=True, farm_pending=True, pending=parent)
        live = Mock(status=status, after=0)
        plan = live.campaign.run = dict(kind="disc", cost=60)
        if prior:
            plan["disc_recycle"] = prior
        win = Mock(game="zzz", client_size=(1920, 1080), is_foreground=True)

        def sample(index, pixel):
            t = index * 500_000_000
            frame = Frame(sid, index, win, t, t, t, pixel)
            obs = NS(
                frame=frame,
                detail="L3",
                scene=scene,
                issues=[],
                facts=dict(cost=60, power=120, drops=[0] if repeat else []),
            )
            return NS(observation=obs)

        views = [
            View("mixed", 11),
            View("empty"),
            View("no_filter"),
            View("discarded_only", 1718),
            View("selected", 300),
            View("confirm_s"),
            View("confirm_s"),
            View("reward", claimed),
            View("empty"),
            None,
        ]
        stream = Mock()
        stream.take.side_effect = [
            sample(i, v) for i, v in enumerate((v for view in views for v in (view, view)), 5)
        ]
        self.buttons = []

        def capture(frame, cmd):
            self.assertGreater(frame.frame_id, 2)
            self.buttons.append(cmd.point(frame))
            return Receipt(sid, frame.frame_id, "reviewed_click", frame.ready_ns + 1, False)

        ctrl = Mock()
        ctrl.perform.side_effect = capture
        self.plan = plan
        with patch.object(recycle, "read", side_effect=lambda im, page: im):
            recycle.run(
                live,
                stream,
                ctrl,
                Mock(),
                Mock(),
                sample(4, None),
                parent,
                patrol,
                1 if repeat else None,
                Mock(),
            )
        self.assertEqual(plan["disc_recycle"]["state"], "verified")
        self.assertEqual(parent["capacity_rejected"]["count"], 300)
        self.assertEqual(self.buttons.count(recycle.Recycle.buttons["confirm"]), 1)
        self.assertEqual(len(self.buttons), 9)
        self.assertEqual(patrol.runs, int(repeat))
        self.assertEqual(patrol.budget, 60 if repeat else 120)
        back = sample(26, None).observation
        self.assertEqual(patrol.propose(back).intent, parent["intent"])
        back.facts["power"] -= 60
        self.assertFalse(recycle.returned(back, patrol))

    def test_double_frames_return_to_team_and_repeat_without_debit(self):
        self.exercise()
        self.exercise(repeat=True)

    def test_wrong_receipt_cannot_confirm_again(self):
        with self.assertRaises(LaunchError):
            self.exercise(claimed=298)
        self.assertEqual(self.buttons.count(recycle.Recycle.buttons["confirm"]), 1)
        self.assertEqual(self.plan["disc_recycle"]["pending"], "confirm")

    def test_daily_executor_rejoins_rejected_team_with_no_extra_round(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from apps.zzz import live_v2, vision_policy
        from apps.zzz.submachines import LocalAgent
        from tests.test_zzz_live_v2 import live

        def frame(i, pixel):
            t = i * 500_000_000
            obs = (
                live("DISC_TEAM", i, cost=60, power=120) if pixel == "team" else live("UNKNOWN", i)
            )
            obs.frame = replace(obs.frame, pixels=pixel, captured_ns=t, ready_ns=t, received_ns=t)
            return NS(
                observation=obs, decision=vision_policy.decide(obs), request=vision_policy.DETAIL
            )

        path = [
            "team",
            "full",
            View("empty"),
            View("no_filter"),
            View("discarded_only", 305),
            View("selected", 300),
            View("confirm_s"),
            View("reward", 300),
            View("empty"),
            "team",
            "team",
        ]
        frames = [frame(i, v) for i, v in enumerate((v for p in path for v in (p, p)), 1)]
        stream, ctrl = Mock(), Mock()
        stream.take.side_effect = frames
        ctrl.perform.side_effect = lambda f, cmd: Receipt(
            f.session_id, f.frame_id, "reviewed_click", f.ready_ns + 1, False
        )
        with (
            TemporaryDirectory() as directory,
            patch("apps.zzz.retained_patrol.capacity_dialog", side_effect=lambda px: px == "full"),
            patch.object(recycle, "read", side_effect=lambda px, page: px),
            patch.object(live_v2, "LEDGER", Path(directory) / "ledger.json"),
        ):
            status = dict(mode="production", daily_verified=True)
            s = live_v2.Live(None, frames[0].observation.frame.window, Path(directory), status)
            s.campaign = Mock(cancel_event=None, limit=2)
            s.campaign.run = status["campaign"] = dict(kind="disc", cost=60)
            agent = LocalAgent(Path(directory), "disc", budget=120)
            agent.controller.phase = "TEAM"
            agent.workflow.locator.current = "disc.team"
            stats = {"actions": []}
            with self.assertRaises(StopIteration):
                s.drive(agent, stats, stream, ctrl, Mock())
            self.assertEqual([v["intent"] for v in stats["actions"]], ["DISC_TEAM"] * 2)
            self.assertEqual(stats["actions"][0]["capacity_rejected"]["count"], 300)
            self.assertFalse(agent.controller.rounds)
            self.assertEqual(agent.controller.budget, 120)
            self.assertEqual(ctrl.perform.call_count, 10)

    def test_not_a_general_inventory_cleaner(self):
        for kw in (dict(mode="probe"), dict(prior={"state": "reward"})):
            with self.assertRaises(LaunchError):
                self.exercise(**kw)
            self.assertFalse(self.buttons)
