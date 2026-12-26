"""Exercise both sides of the Channels contract with an in-process fixture only."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from apps.claude_channel import validate_answer
from apps.claude_transport import make_event
from apps.farm_advice import valid_advice
from apps.nte import strategy as nte
from apps.nte.gallery import Gallery
from apps.nte.live import Live
from apps.terra import Terra, submit
from apps.wuthering import strategy as wu
from apps.wuthering.growth import WavePlanning, training_snapshot


DAY = "2026-12-22"
LINK = "https://example.org/guide"
STATS = ["暴击率", "暴击伤害", "攻击力%", "伤害增加"]


def build(main="攻击力%"):
    return {"cards": {nte.CURSE: {"main": [main], "subs": STATS}}}


def target():
    return dict(
        name="目标甲",
        source=nte.SOURCE,
        verified=True,
        set=nte.CURSE,
        location=nte.GALLERY[0],
        book_verified=True,
        package=nte.GALLERY_REFERENCE,
    )


def card():
    return dict(
        rank="S", level=0, set=nte.CURSE, mark="none", verified=True, main="攻击力%", subs=STATS
    )


class Planner(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.events = []

    def advisor(self, choice, advice=None):
        agent = Terra(str(uuid4()), "replay", root=self.root / "mail", send=self.fail, timeout=5)

        def offline(req, image, record):
            event = make_event(req, image, allow_tools=True)
            self.events.append(event)
            a = dict(ref=event["ref"], scene=None, choice=choice, reason="离线契约测试")
            if advice:
                a["advice"] = advice
            answer = validate_answer(event, a)
            submit(req["id"], root=agent.root, **{k: v for k, v in answer.items() if k != "ref"})

        agent._dispatch = offline
        return agent

    def wave(self, choice, advice=None, available=None, budget=240):
        params = self.root, "test", DAY, budget
        model = WavePlanning(*params, local_only=True)
        model.store.update(
            {"day": DAY},
            snapshot=training_snapshot(dict(name="目标乙", source=wu.SOURCE, domain=wu.DEFAULT)),
        )
        job = WavePlanning(*params, provider=self.advisor(choice, advice), available=available)
        job.job.future.result(5)
        return job, job.freeze()

    def test_wave_preference_and_new_source_do_not_grant_live_route(self):
        route = dict(stage="其他无音区", set="新声骸套装", source=LINK)
        job, frozen = self.wave(
            "prefer_echo_fallback", {"route": route}, available={wu.DEFAULT: 40}
        )
        event = self.events[0]
        self.assertTrue(event["data"]["farm"]["needs_research"])
        self.assertIn("advice", event["data"]["rules"])
        self.assertEqual(event["data"]["farm"]["routes"][0]["stage"], wu.FARM)
        self.assertNotIn("echo", event["options"])
        self.assertEqual(frozen["preferred_stage"], route["stage"])
        self.assertEqual(frozen["stage"], wu.DEFAULT)
        self.assertFalse(job.candidates[0]["executable"])
        self.assertEqual(job.candidates[0]["source"], LINK)

    def test_wave_executable_and_budget_are_independent(self):
        from apps.field_policy import select

        supported = {wu.FARM: 60, wu.DEFAULT: 40}
        ctx = dict(
            account="offline",
            day=DAY,
            game="wuthering",
            version=wu.VERSION,
            available=supported,
            prefer_echo=True,
        )
        self.assertEqual(select(dict(ctx, budget=60)).stage, wu.FARM)
        self.assertEqual(select(dict(ctx, budget=40)).stage, wu.DEFAULT)
        _, frozen = self.wave("echo", available=supported, budget=60)
        self.assertEqual((frozen["stage"], frozen["cost"]), (wu.FARM, 60))
        self.assertNotIn("switch_after_one", self.events[-1]["options"])
        _, frozen = self.wave("prefer_echo_fallback", available=supported, budget=40)
        self.assertEqual(frozen["fallback"], "over_budget")
        self.assertNotIn("echo", self.events[-1]["options"])

    def test_deferred_route_survives_without_an_external_order(self):
        route = dict(stage="其他无音区", set="新声骸套装", source=LINK)
        job, frozen = self.wave("defer", {"route": route}, available={wu.DEFAULT: 40})
        self.assertIsNone(frozen)
        self.assertEqual(job.candidates[0]["stage"], route["stage"])
        self.assertFalse(job.candidates[0]["executable"])

    def planned(self, advice):
        snapshot = target()
        local = nte.choose("test", DAY, snapshot)
        return nte.supervised_plan(self.advisor("gallery", advice), "test", DAY, snapshot, local)

    def test_plan_controls_marks_for_both_sets(self):
        policy = build()
        policy["cards"][nte.BOXER] = dict(main=["防御力%"], subs=STATS)
        plan = self.planned(policy)
        self.assertEqual(plan.key, nte.GALLERY)
        self.assertIn("advice.cards", self.events[-1]["data"]["rules"])
        item = dict(card(), batch="b", id="i", new=True, equipped=False)
        self.assertEqual(nte.grade(plan, item, "b"), "lock")
        self.assertEqual(nte.grade(plan, dict(item, set=nte.BOXER), "b"), "discard")
        self.assertEqual(nte.grade(self.planned(build("光")), item, "b"), "discard")
        self.assertEqual(nte.grade(self.planned(None), item, "b"), "review")
        for changed in (
            dict(mark="lock"),
            dict(equipped=True),
            dict(verified=False),
            dict(batch="old"),
            dict(subs=STATS[:3]),
            dict(set="未知"),
        ):
            self.assertEqual(nte.grade(plan, dict(item, **changed), "b"), "review")

    def test_missing_book_research_cannot_authorize_travel(self):
        snapshot = dict(target(), book_verified=False)
        farm = nte.shortlist(snapshot, {})
        self.assertTrue(farm["needs_research"])
        result = {}
        route = dict(stage=nte.GALLERY[0], set=nte.CURSE, source=LINK)
        nte.request_plan(
            self.advisor("defer", dict(route=route)),
            dict(
                snapshot=snapshot, farm=farm, candidate={}, day=DAY, version=nte.GALLERY_REFERENCE
            ),
            None,
            None,
            result.update,
        )
        self.assertNotIn("gallery", self.events[-1]["options"])
        self.assertEqual(
            result["stage_candidates"], [dict(route, status="verify_in_game", executable=False)]
        )

    def test_no_prices_foreign_sets_or_review_mutations(self):
        req = dict(game="nte", kind="plan", farm={"sets": {"gallery": [nte.CURSE]}})
        route = dict(stage=nte.GALLERY[0], set=nte.CURSE, source=LINK)
        for wrong in [
            dict(route=dict(route, cost=40)),
            dict(route=dict(route, source="file://local")),
            dict(cards={nte.DARK: build()["cards"][nte.CURSE]}),
            build("未识别"),
        ]:
            self.assertFalse(valid_advice(req, "gallery", wrong))
        self.assertFalse(valid_advice(dict(req, kind="review"), "gallery", build()))
        self.assertFalse(valid_advice(dict(req, game="wuthering"), "gallery", build()))

    def test_gallery_marks_only_after_agreement_and_checks_receipt(self):
        port = Live.__new__(Live)
        port.report = Mock()
        port.s = Mock()
        port.s.pair = [SimpleNamespace(pixels=x) for x in (0, 1)]
        port.s.vision.read.return_value = "GALLERY_REWARD"
        port.s.vision.drops.return_value = [(153, None), (239, None)]
        port.s.vision.cassette.side_effect = [
            card(),
            card(),
            dict(card(), mark="lock"),
            dict(card(), mark="lock"),
            card(),
            dict(card(), main="生命值"),
        ]
        port.go = Mock()
        result = port.process_drops(self.planned(build()), "batch")
        self.assertEqual([row["decision"] for row in result["items"]], ["lock", "review"])
        self.assertEqual(
            [c.args[0] for c in port.go.call_args_list],
            ["detail", "lock", "dismiss_detail", "detail", "dismiss_detail"],
        )
        port.s.vision.read.return_value = "INVENTORY"
        port.go.reset_mock()
        self.assertEqual(
            port.process_drops(self.planned(build()), "batch")["status"], "unverified_receipt"
        )
        port.go.assert_not_called()

    def test_settled_batch_is_screened_once_before_leaving(self):
        run = Gallery.__new__(Gallery)
        run.port = Mock()
        run.plan = self.planned(build())
        run.stage, run.flow = nte.GALLERY, Mock()
        state = dict(
            target=target(),
            activity=60,
            package=nte.GALLERY_REFERENCE,
            gallery_step="settled",
            ledger=[dict(cost=80, trace="t", frame=7)],
            costs=[80],
            balance=20,
            spent=80,
        )
        run.port.s.state = state
        run.port.s.observe.return_value = "GALLERY_REWARD"
        run.port.balance.return_value = 20
        run.port.process_drops.return_value = dict(status="visible_only", items=[{}])
        run.report, run.advance, run.finish_city = state.update, Mock(), Mock()
        with (
            patch("apps.nte.gallery.reviewed_portraits", return_value=["fixture"]),
            patch("apps.nte.lineup.bind_gallery_hud", return_value=True),
        ):
            run.run_city()
            run.run_city()
        run.port.process_drops.assert_called_once_with(run.plan, "t#7")
        self.assertEqual(state["ledger"][0]["screening"]["status"], "visible_only")
