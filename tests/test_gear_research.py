"""Offline contracts for post-settlement screening. No game or channel dependency."""

from copy import deepcopy
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps import gear_research as gr
from apps.farm_advice import valid_advice
from apps.gear_advice import discs, freeze_discs
from apps.nte import strategy
from apps.terra import plan_choices
from apps.zzz.build import SUNBRINGER
from apps.zzz.submachines import Patrol
from visual_processing.games.zzz_patrol import Disc


def cassette():
    return dict(
        set=strategy.BOXER,
        rank="S",
        level=0,
        main="相",
        subs=["暴击率", "暴击伤害", "攻击力", "生命值"],
        mark="none",
        verified=True,
    )


def plan(advice=None):
    return strategy.Plan(
        "test",
        "day",
        "妮夏",
        *strategy.GALLERY,
        "test",
        version=strategy.GALLERY_REFERENCE,
        advice=advice,
    )


def card_offer(policy=None, **fields):
    row = dict(cassette(), batch="batch", id="fresh", new=True, equipped=False)
    return gr.card_offer(plan(policy), dict(row, **fields), "batch")


def disc_fields():
    return dict(slot=4, main="cr", subs=["cd", "atk%", "atk"])


class Offer(TestCase):
    def test_game_scope_and_no_route_or_price(self):
        farm = card_offer()
        req = dict(game="nte", farm=farm, kind="plan")
        self.assertEqual(plan_choices(req), ("supplement", "defer"))
        row = dict(main=["相"], subs=["暴击率", "暴击伤害"], core=["暴击率"])
        advice = dict(cards={strategy.BOXER: row})
        self.assertTrue(valid_advice(req, "supplement", advice))
        for value in (
            dict(advice, route={}),
            dict(cards={strategy.CURSE: row}),
            dict(cards={strategy.BOXER: dict(row, price=0)}),
            dict(cards={strategy.BOXER: "preset"}),
        ):
            self.assertFalse(valid_advice(req, "supplement", value))
        self.assertFalse(valid_advice(req, "defer", advice))
        self.assertFalse(valid_advice(dict(req, game="zzz"), "supplement", advice))

    def test_conflicts_existing_marks_and_explicit_holds_stay_local(self):
        for change in (
            dict(batch="earlier"),
            dict(new=False),
            dict(mark="lock"),
            dict(equipped=True),
            dict(main="?"),
            dict(subs=["生命值"]),
            dict(verified=False),
            dict(set="新套装"),
        ):
            self.assertIsNone(card_offer(**change))
        self.assertIsNone(card_offer(dict(cards={strategy.BOXER: dict(review="暂留")})))
        disc = Disc("wing", 3, "new", "01")
        self.assertIsNone(gr.disc_offer(SUNBRINGER, disc, disc_fields(), {"wing": "review"}))
        self.assertIsNone(gr.disc_offer(SUNBRINGER, disc, dict(disc_fields(), main="?"), {}))

    def test_only_missing_priority_is_mutable(self):
        row = dict(
            main=["相"], subs=["暴击率", "暴击伤害", "攻击力"], hold_if=["暴击率", "暴击伤害"]
        )
        rules = {strategy.BOXER: row}
        farm = card_offer(dict(cards=rules))
        patch = dict(cards={strategy.BOXER: dict(core=["暴击率"])})
        self.assertEqual(gr.merge("nte", farm, patch, rules), dict(row, core=["暴击率"]))
        self.assertNotIn("core", row)
        for bad in (dict(core=["防御力"]), dict(core=["暴击率"], hold_if=[])):
            self.assertFalse(gr.valid_patch("nte", farm, dict(cards={strategy.BOXER: bad})))
        with self.assertRaises(ValueError):
            gr.merge("nte", farm, patch, {strategy.BOXER: dict(row, core=["攻击力"])})

    def test_starrail_ignores_weekly_and_unverified_relics(self):
        item = dict(
            set="伴生套",
            slot="头部",
            level=0,
            stars=5,
            main="生命值112",
            mark="none",
            substats=["攻击力19", "防御力4.3%", "速度2"],
            active_lines=3,
        )
        view = dict(
            origin="侵蚀隧洞", target="星神★阿哈", new_drop=True, relic=item, set_verified=True
        )
        strategy = dict(target=view["target"], stage="密伶之径·侵蚀隧洞", relic_rules={})
        self.assertEqual(gr.relic_offer(strategy, view)["key"], "伴生套")
        from apps.starrail.screening import freeze

        base = dict(strategy, relic_rules={"伴生套": {}})
        self.assertIsNone(gr.relic_offer(freeze(base, dict(relics={"伴生套": "review"})), view))
        self.assertIsNotNone(gr.relic_offer(freeze(base, dict(relics={"伴生套": "lookup"})), view))
        for change in (
            dict(origin="历战余响"),
            dict(set_verified=False),
            dict(new_drop=False),
            dict(relic=dict(item, substats=["?"])),
            dict(relic=dict(item, mark="discard")),
        ):
            self.assertIsNone(gr.relic_offer(strategy, dict(view, **change)))

    def test_patrol_suspends_before_mark_then_grades_same_item(self):
        patrol = Patrol(60)
        patrol.lookup_enabled = True
        patrol.phase, patrol.slots = "DETAIL", [0]
        patrol.rules = freeze_discs(dict(star="preset", wing="lookup"))["rules"]
        self.assertEqual(set(patrol.rules), {"star"})
        obs = NS(
            scene="DISC_DETAIL",
            frame=NS(frame_id=10),
            facts=dict(
                disc=dict(series="wing", lines=3, mark="new", fingerprint="01"),
                attributes=disc_fields(),
            ),
        )
        self.assertIsNone(patrol.propose(obs))
        obs.frame.frame_id = 12
        self.assertIsNone(patrol.propose(obs))
        self.assertEqual(patrol.lookup_needed["key"], "wing")
        self.assertFalse(patrol.audit)
        patrol.rules["wing"] = gr.merge(
            "zzz",
            patrol.lookup_needed,
            {"discs": {"wing": discs()["preset"]["wing"]}},
            patrol.rules,
        )
        patrol.lookup_needed = None
        obs.frame.frame_id = 15
        altered = deepcopy(obs)
        altered.facts["attributes"]["main"] = "ap"
        with self.assertRaises(ValueError):
            patrol.propose(altered)
        self.assertEqual(patrol.propose(obs).intent, "lock")
        self.assertEqual(len(patrol.audit), 1)


class Handoff(TestCase):
    def setUp(self):
        self.farm = card_offer()
        self.advice = {
            "cards": {
                strategy.BOXER: dict(main=["相"], subs=["暴击率", "暴击伤害"], core=["暴击率"])
            }
        }
        self.advisor = NS(cfg=NS(resume="fixture"), records=[])

        def reply(*args):
            self.advisor.records.append(
                dict(
                    id="request",
                    channel_ref="ref",
                    status="received",
                    transport="channels",
                    session_verified=True,
                )
            )
            return dict(
                id="request",
                choice="supplement",
                advice=self.advice,
                reason="本次来源 https://example.org/guide",
            )

        self.advisor.research_gear = Mock(side_effect=reply)
        self.rules, self.ledger = {}, {}
        self.args = (self.advisor, "nte", self.farm, self.rules, self.ledger, Mock())

    def test_no_channels_no_calls(self):
        self.assertFalse(gr.lookup(*self.args))
        self.advisor.research_gear.assert_not_called()

    @patch.object(gr, "enabled", return_value=True)
    @patch.object(gr, "evidence", side_effect=ValueError("citation not in search"))
    def test_no_unverified_rule_or_second_request(self, evidence, enabled):
        self.assertTrue(gr.lookup(*self.args))
        self.assertFalse(gr.lookup(*self.args))
        self.assertEqual(self.rules, {})
        self.assertEqual(list(self.ledger.values())[0]["state"], "unresolved")
        self.advisor.research_gear.assert_called_once()

    @patch.object(gr, "enabled", return_value=True)
    @patch.object(gr, "evidence", return_value={"research_tools": {"WebSearch": 1}})
    def test_stale_cannot_commit(self, evidence, enabled):
        self.assertTrue(gr.lookup(*self.args, current=lambda: False))
        self.assertEqual(self.rules, {})

    @patch.object(gr, "enabled", return_value=True)
    def test_timeout_does_not_retry(self, enabled):
        self.advisor.research_gear.side_effect = TimeoutError()
        self.assertTrue(gr.lookup(*self.args))
        self.assertFalse(gr.lookup(*self.args))
        self.assertEqual(self.rules, {})

    @patch.object(gr, "enabled", return_value=True)
    @patch.object(gr, "evidence", return_value={"research_tools": {"WebSearch": 1}})
    def test_card_requires_new_pair_after_lookup(self, evidence, enabled):
        from apps.nte.live import Live
        from ext_intf import LaunchError

        session = NS(
            state={},
            vision=Mock(),
            supervisor=NS(advisor=self.advisor),
            pair=[
                NS(pixels=0, session_id="a", captured_ns=1),
                NS(pixels=1, session_id="a", captured_ns=2),
            ],
        )
        session.vision.read.return_value = "GALLERY_REWARD"
        session.vision.drops.return_value = [(153, None)]
        session.vision.cassette.return_value = cassette()
        session.observe = Mock(return_value="DETAIL")
        port = Live(session, Mock())
        port.go = Mock()
        with patch("visual_processing.games.nte_cards.gallery_emblem", return_value=strategy.BOXER):
            with self.assertRaises(LaunchError):
                port.process_drops(plan(), "batch")
        port.go.assert_called_once_with("detail", (153, 264), "DETAIL")
        session.observe.assert_called_once()
