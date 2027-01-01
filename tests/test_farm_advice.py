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
    return {"cards": {nte.CURSE: {"main": [main], "subs": STATS, "core": STATS[:2], "hold_if": []}}}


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
        policy["cards"][nte.BOXER] = dict(main=["防御力%"], subs=STATS, core=STATS[:2], hold_if=[])
        plan = self.planned(policy)
        self.assertEqual(plan.key, nte.GALLERY)
        self.assertIn("advice.cards", self.events[-1]["data"]["rules"])
        item = dict(card(), batch="b", id="i", new=True, equipped=False)
        self.assertEqual(nte.grade(plan, item, "b"), "lock")
        self.assertEqual(nte.grade(plan, dict(item, set=nte.BOXER), "b"), "review")
        self.assertEqual(nte.grade(self.planned(build("光")), item, "b"), "review")
        self.assertEqual(nte.grade(self.planned(None), item, "b"), "review")
        for changed in (
            dict(mark="lock"),
            dict(equipped=True),
            dict(verified=False),
            dict(batch="old"),
            dict(subs=STATS[:2]),
            dict(set="未知"),
        ):
            self.assertEqual(nte.grade(plan, dict(item, **changed), "b"), "review")

    def test_rail_can_confirm_replace_or_defer_individual_sets(self):
        from apps.starrail.planning import DEFAULT, obj
        from apps.starrail.policy import relic_step
        from apps.starrail.screening import offer, valid_table

        plan = obj(DEFAULT)
        offer_table = offer(plan)["relics"]
        primary, secondary = list(offer_table)
        rules = {primary: "preset", secondary: "review"}
        req = dict(
            game="starrail",
            day=DAY,
            schema="starrail-plan/v1",
            request_id=uuid4().hex,
            version="test",
            target=plan["target"],
            snapshot=dict(target=plan["target"]),
            budget=3,
        )
        new = self.advisor("adopt", dict(relics=rules))(req)["strategy"]
        self.assertEqual(new["screening"]["sets"][primary], "confirmed_preset")
        self.assertFalse(new["relic_rules"][secondary])
        self.assertIn("advice.relics", self.events[-1]["data"]["rules"])
        self.assertIsNone(self.events[-1]["preview"])
        self.assertEqual(self.advisor("adopt")(req)["strategy"], plan)
        self.assertTrue(valid_table(offer_table, offer_table))
        offer_table[primary]["头部"]["生命值"] = dict(
            core=["暴击率", "暴击伤害"], good=["暴击率", "暴击伤害", "攻击力"]
        )
        new = self.advisor("adopt", dict(relics=offer_table))(req)["strategy"]
        self.assertEqual(new["screening"]["sets"][primary], "custom")
        view = dict(
            set_verified=True,
            target=plan["target"],
            new_drop=True,
            origin="侵蚀隧洞",
            relic=dict(
                set=primary,
                slot="头部",
                mark="none",
                stars=5,
                level=0,
                main="生命值112",
                substats=["暴击率3.2%", "攻击力21", "暴击伤害5.8%", "防御力16"],
                active_lines=3,
            ),
        )
        self.assertEqual(relic_step(new, view)["decision"], "MARK_LOCK")
        self.assertEqual(relic_step(plan, view)["decision"], "MARK_DISCARD")
        for invalid in (
            {primary: "preset"},
            {primary: "preset", secondary: {}},
            {primary: "discard", secondary: "preset"},
        ):
            self.assertFalse(valid_table(invalid, offer_table))
        for row in (
            [True, "暴击率", "暴击伤害"],
            [2, "暴击率", "暴击率"],
            [2, "暴击率", "生命值"],
            [4, "暴击率", "速度"],
        ):
            offer_table[primary]["头部"]["生命值"] = row
            self.assertFalse(valid_table(offer_table, offer_table))

    def test_set_identity_requires_exact_title_slot_and_independent_bonus(self):
        from visual_processing.games.relic_ocr import piece_set

        good = dict(
            piece="异端的理性束衣",
            bonus="二件套：暴击伤害提高16%。",
            scores=dict(piece=0.99, bonus=0.99),
        )
        self.assertEqual(piece_set(good, "躯干"), "贪噬禁果的异端")
        self.assertIsNone(piece_set(good, "头部"))
        for update in (
            dict(piece="异端的未知束衣"),
            dict(bonus="二件套：速度提高6%。"),
            dict(set="其他套装"),
            dict(scores=dict(piece=0.91, bonus=0.99)),
        ):
            self.assertIsNone(piece_set(dict(good, **update), "躯干"))

    def test_login_reuses_only_matching_guide_and_never_reuses_balance(self):
        old = dict(target(), energy=279)
        recent = dict(
            game="nte", account="test", package=old["package"], target=old, mode="production"
        )
        policy = build()
        policy["cards"][nte.BOXER] = dict(review="需核对适配角色")
        agent = self.advisor("gallery", policy)
        job = nte.preload(agent, recent, "test", DAY, old["package"])
        job.future.result(5)
        info = {}
        fresh = dict(old, energy=120)
        result = nte.resolve_plan(
            job,
            agent,
            "test",
            DAY,
            fresh,
            nte.choose("test", DAY, fresh),
            bag_full=False,
            report=info.update,
        )
        self.assertEqual(result.advice, policy)
        self.assertEqual(info["planning_phase"], "login")
        self.assertEqual(len(self.events), 1)
        self.assertNotIn("energy", self.events[0]["data"]["snapshot"])
        self.assertEqual(nte.screen_scope(result), {nte.CURSE: "active", nte.BOXER: "review"})
        for bad in (dict(pending="discard"), dict(account="other"), dict(package="older")):
            self.assertIsNone(nte.preload(agent, dict(recent, **bad), "test", DAY, old["package"]))
        changed = dict(fresh, name="目标乙")
        new = nte.resolve_plan(
            job,
            agent,
            "test",
            DAY,
            changed,
            nte.choose("test", DAY, changed),
            bag_full=False,
            report=info.update,
        )
        self.assertEqual(
            (new.target, info["planning_phase"], len(self.events)), ("目标乙", "target_changed", 2)
        )

    def test_off_main_exception_does_not_beat_perfect_lock(self):
        policy = build("暴击率")
        entry = policy["cards"][nte.CURSE]
        entry["hold_if"] = ["暴击率", "暴击伤害"]
        item = dict(
            card(),
            batch="b",
            id="i",
            new=True,
            equipped=False,
            main="环合强度",
            subs=["生命值%", "攻击力", "暴击伤害", "暴击率"],
        )
        plan = self.planned(policy)
        self.assertEqual(nte.grade(plan, item, "b"), "review")
        self.assertEqual(nte.grade(plan, dict(item, main="暴击率", subs=STATS), "b"), "lock")
        self.assertEqual(
            nte.grade(
                plan,
                dict(item, main="治疗加成", subs=["生命值%", "防御力%", "攻击力%", "防御力"]),
                "b",
            ),
            "discard",
        )
        self.assertEqual(
            nte.grade(
                plan,
                dict(item, main="心灵伤害增强", subs=["生命值%", "防御力%", "攻击力%", "防御力"]),
                "b",
            ),
            "discard",
        )
        entry.pop("hold_if")
        self.assertEqual(nte.grade(self.planned(policy), item, "b"), "review")
        entry["hold_if"] = []
        self.assertEqual(nte.grade(self.planned(policy), item, "b"), "review")
        for invalid in (["暴击率"], ["攻击力", "攻击力"], ["攻击力%", "未知"], True):
            entry["hold_if"] = invalid
            self.assertFalse(nte.valid_policy(nte.GALLERY, policy))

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
        self.assertEqual(result["items"][0]["item"]["mark"], "none")
        self.assertEqual(result["items"][0]["mark_after"], "lock")
        self.assertTrue(result["items"][0]["mark_verified"])
        from apps.screening_summary import cassette_rows
        from dataclasses import asdict

        state = dict(plan=asdict(self.planned(build())), ledger=[dict(screening=result)])
        self.assertIn("已锁 1", str(cassette_rows(state)))
        result["items"][0]["mark_verified"] = False
        self.assertNotIn("已锁 1", str(cassette_rows(state)))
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
