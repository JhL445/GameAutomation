"""Offline checks for plan binding, VP gaps and separate mark receipts."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.farm_advice import valid_advice
from apps.gear_advice import artifacts, discs, freeze_discs, valid_table
from apps.genshin.growth import TrainingStore
from apps.genshin.screening import bound, decide, inspect_batch, queue, verified
from apps.screening_feedback import gap, pending, publish
from apps.screening_summary import action_rows
from apps.zzz.build import SUNBRINGER, evaluate
from visual_processing.games.genshin_artifacts import Tile, parse_detail
from visual_processing.games.zzz_disc_stats import recover_header
from visual_processing.games.zzz_patrol import Disc


RULE = dict(
    main={"时之沙": ["atk%", "er"], "空之杯": ["atk%"], "理之冠": ["cr", "cd"]},
    good=["cr", "cd", "atk%", "er", "em"],
    core=["cr", "cd"],
    three="review",
)


def facts():
    return dict(
        name="角色甲",
        level="80",
        observed="2026-01-01T08:00:00+00:00",
        source="training_plan",
        badge="培养中",
        selected_position=1,
        talent=dict(rows=[]),
        artifact=dict(sets=[dict(stage="甲本", set="甲套")]),
        ascension=dict(missing=True),
    )


def panel(*, lock="锁定", discard="标记", main="攻击力7.0%", extras=()):
    lines = [
        "示例之杯",
        "空之杯",
        "+0",
        "甲套：",
        main,
        "暴击率+3.9%",
        "暴击伤害+7.8%",
        "元素精通+19",
        "元素充能效率+5.2%",
        lock,
        discard,
        *extras,
    ]
    return parse_detail(
        [(x, (30, i * 32, 120, i * 32 + 22)) for i, x in enumerate(lines)], "示例之杯", ["甲套"]
    )


class Notices(TestCase):
    def test_next_item_and_finish_do_not_clear_a_gap(self):
        from apps.incidents import finish, verified as advance

        alerts = []
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            for n in (1, 1, 2, 3, 4, 5, 6):
                frame = NS(session_id="abc", frame_id=n + 10)
                gap(
                    alerts, "starrail", "drops", 1, "套装未确认", frame, "RELIC", item=n, expected=6
                )
                publish(alerts, folder)
            advance(alerts, frame, "WORLD", "world")
            finish(alerts)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["severity"], "batch")
            self.assertEqual(alerts[0]["reason"], "套装未确认 · 6/6 件")
            self.assertEqual(list(pending(folder)), alerts)

    def test_actual_starrail_path_reports_a_missing_set_but_not_a_policy_keep(self):
        from apps.starrail.route import DailyRoute

        task = NS(
            phase="drops",
            trial=False,
            snapshot=dict(battles=[], pending_battle=dict(gold_drops=6)),
            drops=NS(
                history=[],
                audit=[],
                step=Mock(return_value=NS(item_decision="KEEP", intent="NEXT_DROP")),
            ),
        )
        for i in range(1, 7):
            task.drops.history.append(
                dict(decision="KEEP", feedback="未核实套装")
                if i <= 5
                else dict(decision="KEEP", reason="existing")
            )
            obs = NS(facts={}, scene="RELIC", frame=NS(session_id="fresh", frame_id=i))
            self.assertEqual(DailyRoute._battle(task, obs).intent, "NEXT_DROP")
        self.assertEqual(task.snapshot["incidents"][0]["attempts"], 5)
        self.assertEqual(len(task.snapshot["pending_battle"]["reviews"]), 5)

    def test_no_phantom_success(self):
        run = dict(
            screening=dict(source="external", rules={"wing": "review"}),
            disc_audit=[
                dict(decision="discard", mark_after=None),
                dict(decision="lock", mark_after="lock"),
            ],
        )
        text = str(action_rows(run))
        self.assertIn("核实锁定 1", text)
        self.assertIn("待核实 1", text)
        self.assertNotIn("核实标弃", text)


class Drive(TestCase):
    def test_offer_enforces_plan_and_full_table(self):
        req = dict(game="zzz", kind="plan", farm=discs())
        table = dict(star="preset", wing="review")
        self.assertTrue(valid_advice(req, "disc", dict(discs=table)))
        self.assertFalse(valid_advice(req, "material", dict(discs=table)))
        self.assertFalse(valid_table(discs(), dict(star="preset")))
        self.assertFalse(valid_table(discs(), dict(table, wing=dict(RULE, click=[1, 2]))))
        self.assertEqual(freeze_discs(None)["source"], "local_preset")

    def test_override_including_protected_three(self):
        rule = discs()["preset"]["star"]
        rule.update(hold_if=["cr", "cd"])
        rules = freeze_discs(dict(star=rule, wing="review"))["rules"]
        disc = Disc("star", 3, "new", "aa")
        self.assertEqual(
            evaluate(SUNBRINGER, disc, rules=rules, slot=1, main="hp", subs=["cr", "cd", "atk"]),
            "review",
        )
        self.assertEqual(
            evaluate(SUNBRINGER, disc, rules=rules, slot=1, main="hp", subs=["cr", "atk", "def"]),
            "discard",
        )
        self.assertEqual(evaluate(SUNBRINGER, Disc("wing", 3, "new", "ff"), rules=rules), "review")
        self.assertEqual(
            evaluate(
                SUNBRINGER,
                Disc("star", 4, "new", "ff"),
                rules=rules,
                slot=1,
                main="hp",
                subs=["cr", "cd", "def%", "pen"],
            ),
            "lock",
        )

    def test_l3_recovery_requires_two_equal_reads_and_set(self):
        def parse(names, series="star", main=None):
            reader = Mock()
            reader.line.side_effect = names
            return recover_header(reader, series, "", main)

        pair = ["星之碑[6]", "异常掌控7.5%"]
        self.assertEqual(parse(pair * 2), (6, "mastery"))
        self.assertIsNone(parse(pair * 2, "wing"))
        self.assertIsNone(parse(pair * 2, main="def%"))
        self.assertIsNone(parse(pair + ["星之碑[5]", pair[1]]))


class Artifacts(TestCase):
    def test_live_cache_and_scope(self):
        data = facts()
        with TemporaryDirectory() as folder:
            store = TrainingStore(Path(folder))
            advisor = Mock(
                return_value=dict(name=data["name"], artifact="甲本", artifacts={"甲套": RULE})
            )
            first = store.save(data, advisor=advisor)
            self.assertIn("artifacts", first["advice"])
            self.assertEqual(store.save(data, advisor=advisor)["origin"], "history")
            advisor.assert_called_once()
            store.save(data, advisor=advisor, refresh=True)
            self.assertEqual(advisor.call_count, 2)
            updated = store.save(dict(data, name="角色乙"), advisor=advisor, refresh=True)
            self.assertIsNone(updated["advice"])
        screen = dict(
            target=data["name"], stage="甲本", schema=artifacts(data), rules={"甲套": RULE}
        )
        report = dict(
            target_verified=True,
            target=data["name"],
            screening=screen,
            selection=dict(stage="甲本", kind="artifact"),
        )
        self.assertTrue(bound(report))
        from apps.genshin.daily import Daily

        visit = Mock(side_effect=AssertionError("duplicate plan"))
        Daily(
            dict(
                report, selection=None, strategy_source="Claude", recommendation=first["suggestion"]
            ),
            Mock(),
        ).choose(visit)
        visit.assert_not_called()
        self.assertFalse(bound(dict(report, target="角色乙")))
        self.assertFalse(bound(dict(report, selection=dict(stage="甲本", kind="weapon"))))
        self.assertFalse(bound(dict(report, selection=dict(stage="其他", kind="artifact"))))

    def test_preload_and_consume_once(self):
        from scripts.probe_genshin_training import start_preference, update_training, ClaudeControl

        advisor = Mock(spec=ClaudeControl)
        advisor.bound_game, advisor.mode, advisor.cfg, advisor.cancel = (
            "genshin",
            "live",
            None,
            None,
        )
        result = dict(name="角色甲", artifact="甲本", artifacts={"甲套": RULE})
        with (
            TemporaryDirectory() as folder,
            patch("scripts.probe_genshin_training.handoff", return_value=result) as call,
        ):
            store = TrainingStore(Path(folder))
            store.save(facts())
            job = start_preference(store, advisor, Path(folder))
            self.assertIsNotNone(job)
            with patch("scripts.probe_genshin_training.snapshot", return_value=facts()):
                value = update_training(Path(folder), {}, store, advisor, preference=job)
            self.assertEqual(value["advice"]["artifacts"], result["artifacts"])
            call.assert_called_once()
            self.assertNotIn("advice", call.call_args.args[2])

    def test_immutable_preview_and_reversible_labels(self):
        one = panel()
        self.assertIsNotNone(one)
        self.assertEqual(set(one[1]), {"lock"})
        self.assertEqual(set(panel(discard="标记为弃置")[1]), {"lock"})
        self.assertFalse(verified(one, [one, one], "discard"))
        self.assertEqual(decide([one, one], {"甲套": RULE})[0], "lock")
        poor = panel(main="生命值7.0%")
        self.assertEqual(decide([poor, poor], {"甲套": RULE})[:2], ("review", "off_main_keep"))
        self.assertEqual(
            decide([poor, poor], {"甲套": dict(RULE, hold_if=["cr", "cd"])})[0], "review"
        )
        self.assertEqual(decide([one, poor], {"甲套": RULE})[0], "review")
        self.assertIsNone(panel(discard="分解"))
        self.assertIsNone(panel(lock="锁定辅助"))
        self.assertIsNone(panel(extras=("已装备",)))
        confirmed = panel(lock="取消锁定")
        self.assertTrue(verified(one, [confirmed, confirmed], "lock"))
        self.assertFalse(verified(poor, [confirmed, confirmed], "lock"))
        self.assertFalse(verified(one, [confirmed, one], "lock"))
        self.assertEqual(decide([confirmed, confirmed], {"甲套": RULE})[0], "review")

    def test_synthetic_detail_return_and_duplicate_guard(self):
        from contextlib import nullcontext
        from apps.genshin import screening
        from apps.field_routine import Review

        for action in ("lock", "leave", "lost"):
            policy = dict(
                target="角色甲", stage="甲本", schema=artifacts(facts()), rules={"甲套": RULE}
            )
            report = dict(
                screening=policy,
                target="角色甲",
                target_verified=True,
                selection=dict(kind="artifact", stage="甲本"),
                balance_after=40,
                spent=40,
                events=[dict(scene="LOOT")],
                pending=None,
            )
            s = Mock(r=report, s=NS(incidents=[]))
            s.trace.return_value.directory.name = "mock"
            s.trace.return_value.send.return_value = NS(state="SENT", completed_ns=10)
            s.pair.return_value = (
                NS(frame_id=1, session_id="pair", pixels=None),
                NS(frame_id=2, session_id="pair", pixels=None),
            )
            first = panel()
            last = panel(lock="取消锁定") if action == "lock" else None
            if action == "leave":
                first[0]["subs"] = ["def", "def%", "em", "hp"]
                last = first
            tiles = [Tile(580, "示例之杯", "unmarked")]
            final = [Tile(580, "示例之杯", "lock")] if action == "lock" else tiles
            with (
                patch.object(screening, "FrameCapture", return_value=nullcontext()),
                patch.object(screening, "InputController", return_value=nullcontext()),
                patch.object(screening, "Command"),
                patch.object(screening, "publish"),
                patch.object(
                    screening, "grid", side_effect=[tiles.copy() for _ in range(4)] + [final, final]
                ),
                patch.object(screening, "detail", side_effect=[first] * 4 + [last] * 4),
            ):
                if action == "lost":
                    with self.assertRaises(Review):
                        inspect_batch(s)
                    self.assertEqual(report["pending"], "artifact")
                    self.assertEqual(s.trace.return_value.send.call_count, 2)
                else:
                    inspect_batch(s)
                    inspect_batch(s)
                    self.assertIsNone(report["pending"])
                    self.assertEqual(
                        s.trace.return_value.send.call_count, 3 if action == "lock" else 2
                    )
                    row = report["artifact_audit"]["40"][0]
                    self.assertEqual(row["mark_after"], "lock" if action == "lock" else None)
                    if action == "leave":
                        self.assertEqual(row["reason"], "leave_unlocked")

    def test_only_unmarked_and_never_unconfirmed_payment(self):
        entries = queue(
            [Tile(580, "甲", "lock"), Tile(720, "乙", "unmarked"), Tile(860, "丙", "unknown")]
        )
        self.assertEqual([d for _, d in entries], ["existing", "inspect", "review"])
        from apps.field_routine import Review

        with self.assertRaises(Review):
            inspect_batch(NS(r=dict(pending="resin")))
        with patch("apps.genshin.screening.FrameCapture") as camera:
            inspect_batch(
                NS(
                    r=dict(
                        spent=40,
                        events=[dict(scene="LOOT")],
                        selection=dict(kind="artifact"),
                        artifact_audit={"40": []},
                    )
                )
            )
            camera.assert_not_called()
