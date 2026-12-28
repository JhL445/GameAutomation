"""Offline checks for three practice routes and their input boundaries."""

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.domain_practice import Practice, health, nte_entry, wu_entry, named_tacet_entry
from ext_intf import LaunchError
from apps.field_routine import Review
from apps.nte.agent import Login
from apps.wuthering.reflex import Rotation, Move


class DomainPractice(TestCase):
    def test_genshin_pre_entry_requires_new_evidence_after_recovery(self):
        runner = Practice.__new__(Practice)
        runner.r = dict(round=1, segment="pre", opener_hp={"status": "ok"})
        runner.save = Mock()
        runner.frame = Mock(
            side_effect=[
                SimpleNamespace(frame_id=i, captured_ns=i * 200000000, pixels=None)
                for i in range(32)
            ]
        )
        session = Mock()
        session.probe.match.return_value = True
        with patch("visual_processing.games.genshin_domain.party_health") as read:
            read.side_effect = [
                dict(status="unknown"),
                dict(status="low", slots=[0, 77, 88, 99]),
                dict(status="ok", slots=[100] * 4),
            ]
            self.assertEqual(runner.check_genshin_party(session, None), "low")
            self.assertNotIn("opener_hp", runner.r)
            self.assertEqual(runner.check_genshin_party(session, None), "ok")
            runner.r.update(round=2)
            session.probe.match.return_value = False
            with self.assertRaisesRegex(Review, "world_health"):
                runner.check_genshin_party(session, None)
            self.assertEqual(read.call_count, 3)
        self.assertEqual(
            [(x["round"], x["status"]) for x in runner.r["pre_entry"]],
            [(1, "low"), (1, "ok"), (2, "unknown")],
        )

    def test_free_search_requires_current_goal_and_one_badge(self):
        from apps.domain_practice import guide_choice

        model = Mock()
        model.target.return_value = {"name": "安娜"}
        field = "无法地带无音区"
        rows = [dict(stage=field, action="直接挑战", goal_badge=True)]
        with patch("visual_processing.games.wuthering_tacet.catalog", return_value=rows):
            self.assertEqual(guide_choice(model, None, "安娜"), field)
            self.assertIsNone(guide_choice(model, None, "其他角色"))
            rows.append(dict(stage="沉心域无音区", action="前往", goal_badge=True))
            self.assertIsNone(guide_choice(model, None, "安娜"))

    def test_free_exit_never_interacts_or_repeats(self):
        from apps.wuthering.tacet_daily import free_exit_step

        model = Mock()
        with (
            patch("apps.wuthering.tacet.unclaimed", return_value=True),
            patch("apps.wuthering.tacet.leave_prompt", return_value=False) as prompt,
        ):
            self.assertEqual(free_exit_step(model, None, 0), ("UNCLAIMED", "escape"))
            self.assertIsNone(free_exit_step(model, None, 1))
            prompt.return_value = True
            self.assertEqual(free_exit_step(model, None, 1), ("FREE_EXIT", (630, 339)))
            model.match.return_value = False
            self.assertIsNone(free_exit_step(model, None, 2))
            model.match.return_value = True
            self.assertEqual(free_exit_step(model, None, 2), ("WORLD", None))

    def test_seek_refuses_paid_plan_or_interaction(self):
        job = Practice.__new__(Practice)
        job.r = dict(
            budget=60,
            spent=0,
            pending=None,
            clears=[{}],
            target_choice="无法地带无音区",
            tacet_field="无法地带无音区",
        )
        with self.assertRaises(Review):
            job.find_wu_reward(Mock())
        job.r["budget"] = 0
        job.stage = Mock()
        job.sup, job.p, job.owner = SimpleNamespace(context={}), Mock(), Mock()
        job.folder, job.guard = Path("offline"), Mock()
        with (
            patch(
                "apps.wuthering.tacet_daily.Claim.seek", return_value=("REWARD", "field_interact")
            ),
            patch(
                "apps.field_route.traverse", side_effect=lambda *args, **kw: kw["decide"](None, 0)
            ),
        ):
            with self.assertRaises(Review):
                job.find_wu_reward(Mock())
        self.assertNotIn("reward_found", job.r)

    def test_named_route_travel_does_not_reopen_guide_or_retry_another_field(self):
        v = Mock()
        v.arena.return_value = None
        v.match.side_effect = lambda image, tag, *args: tag == "GUIDE"
        target = "无法地带无音区"
        rows = [
            dict(stage=target, action="前往", point=(1100, 345)),
            dict(stage="沉心域无音区", action="直接挑战", point=(1100, 569)),
        ]
        with patch("visual_processing.games.wuthering_tacet.catalog", return_value=rows):
            self.assertEqual(
                named_tacet_entry(v, None, target, None),
                ("TRAVEL", ("click_element", (1094, 339, 1106, 351))),
            )
            self.assertIsNone(named_tacet_entry(v, None, target, "前往")[1])
            rows.append(rows[0])
            self.assertIsNone(named_tacet_entry(v, None, target, None)[1])
            v.match.side_effect = lambda image, tag, *args: tag == "WORLD"
            self.assertEqual(named_tacet_entry(v, None, target, "前往"), ("TRAVEL_WORLD", None))

    def test_named_route_cannot_count_unrelated_fight(self):
        v = Mock()
        v.arena.return_value = "tacet"
        v.read.return_value = ("FIGHT", 1)
        self.assertEqual(
            named_tacet_entry(v, None, "无法地带无音区", None), ("UNVERIFIED_ARENA", None)
        )

    @patch("apps.domain_practice.time.sleep")
    def test_practice_recovers_capture_only(self, sleep):
        job = Practice.__new__(Practice)
        job.game, job.r, job.guard, job.save = "wuthering", {}, Mock(), Mock()
        cam = Mock()
        timeout = LaunchError("FRAME_TIMEOUT", "timeout")
        cam.read.side_effect = [timeout] * 3
        with self.assertRaises(LaunchError):
            job.frame(cam)
        self.assertEqual(cam.read.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        cam.read.side_effect = LaunchError("STALE_WINDOW", "changed")
        with self.assertRaises(LaunchError) as error:
            job.frame(cam)
        self.assertEqual(error.exception.code, "STALE_WINDOW")
        self.assertEqual(sleep.call_count, 2)

    def test_login_retry_requires_scope_and_is_bounded(self):
        p = Login(entered=True)
        for args in (dict(owned=False), dict(owned=True, pending=True)):
            self.assertEqual(p.decide("ENTRY", entry_confirmed=True, **args), "wait")
        self.assertEqual(p.decide("ENTRY", owned=True, entry_confirmed=True), "enter")
        self.assertEqual(p.decide("ENTRY", owned=True, entry_confirmed=True), "wait")

    def test_gallery_does_not_open_a_reward(self):
        for scene in ("PAY", "VICTORY", "LOOT", "GALLERY_REWARD"):
            with self.subTest(scene=scene):
                v = Mock()
                v.read.return_value = scene
                for healing in (False, True):
                    with self.assertRaises(Review):
                        nte_entry(v, object(), healing=healing)

    def test_hp_unknown_is_not_full(self):
        with patch("apps.domain_practice.for_image") as reader:
            for text, status in (
                ("", "unknown"),
                ("0/15000", "low"),
                ("4500/15000", "low"),
                ("14990/15000", "full"),
                ("9000/15000", "ok"),
                ("20000/15000", "unknown"),
            ):
                reader.return_value.read.return_value = text
                self.assertEqual(health("genshin", None), status)

    def test_tacet_row_requires_exact_target_with_its_own_action(self):
        v = Mock()
        v.arena.return_value = None
        v.match.return_value = False
        values = {"practice.zone901": "沉心域无音区", "practice.enter733": "直接挑战"}
        with patch("apps.domain_practice.for_image") as reader:
            reader.return_value.read.side_effect = lambda key, rect: values.get(key)
            self.assertEqual(wu_entry(v, None), ("UNKNOWN", None))
            values["practice.enter901"] = "直接挑战"
            self.assertEqual(wu_entry(v, None)[0], "TACET")

    def test_echo_exit_needs_prior_slot_three_echo(self):
        rot = Rotation(SimpleNamespace(id="test", steps=[None]))
        self.assertIsNone(rot.propose(("ECHO", None), 2_000_000_000))
        rot.sent(Move(0, "field_echo", 0.2, "combo"), 3, 2_000_000_000)
        self.assertIsNone(rot.propose(("ECHO", None), 3_000_000_000))
        move = rot.propose(("ECHO", None), 4_000_000_000)
        self.assertEqual(move.reason, "exit_echo")
        rot.sent(move, None, 4_200_000_000)
        self.assertIsNone(rot.propose(("ECHO", None), 6_000_000_000))
