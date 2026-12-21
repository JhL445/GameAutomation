"""Offline tests of chart coverage, event guards, evidence and timing."""

import asyncio
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from unittest import TestCase

from apps.ia_probe import Navigator
from apps.node_control import CONTINUOUS, EVENT, PERIODIC, Locator, Workflow, profile
from apps.vision_triage import Decision
from tests.test_vision_quality import example

ROOT = Path(__file__).resolve().parents[1]


def obs(game, scene, number, *, at=None, **facts):
    o = example(game, scene, "L3")
    t = int((at if at is not None else number) * 1e9)
    o.frame = replace(o.frame, origin="REPLAY", frame_id=number, captured_ns=t, received_ns=t)
    o.facts.update(facts)
    return o


def see(locator, scene, number, *, decision=None, **kwargs):
    o = obs(locator.config.policy.game, scene, number, **kwargs)
    if scene == "UNKNOWN":
        o.issues.append("scene_unresolved")
    return locator.observe(o, decision or locator.config.policy.decide(o))


class ChartTests(TestCase):
    def test_all_menu_nodes_start_at_l3_with_only_realtime_exceptions(self):
        realtime = {
            "starrail": set(),
            "wuthering": {"C2.ready", "C2.start", "C4.fight", "C4.echo", "C4.seek"},
            "zzz": {"material.fight", "disc.opening"},
            "genshin": {"combat.FIGHT", "combat.CLEAR", "seek.SEEK"},
            "nte": {"combat.FIGHT", "seek.VICTORY"},
        }
        for game, fast in realtime.items():
            p = profile(game)
            self.assertEqual(p.policy.select(None).level, "L3")
            self.assertEqual(Locator(game).request.level, "L3")
            self.assertLessEqual(fast, set(p.views))
            for key, node in p.views.items():
                with self.subTest(game=game, node=key):
                    if key in fast:
                        self.assertEqual(node.request.level, "L1")
                    else:
                        self.assertEqual((node.request.level, node.request.fps), ("L3", 2))
            fast_tasks = {
                "wuthering": {"C2", "C4"},
                "genshin": {"combat", "seek"},
                "nte": {"combat", "seek"},
            }.get(game, set())
            for key, node in p.tasks.items():
                if node.request:
                    expected = "L1" if key in fast_tasks else "L3"
                    self.assertEqual(node.request.level, expected, (game, key))

    def test_first_menu_after_fast_frames_requires_detail(self):
        for game, scene in (
            ("starrail", "TRAIN_SUPPLY"),
            ("wuthering", "REWARD_CONFIRM"),
            ("zzz", "DISC_RESULT"),
            ("genshin", "TREE"),
            ("nte", "LOOT"),
        ):
            o = obs(game, scene, 1)
            o.detail = "L1"
            policy = profile(game).policy
            self.assertEqual(policy.select(o).level, "L3")
            self.assertEqual(policy.decide(o).request.level, "L3")

    def test_node_tables_are_up_to_date(self):
        from scripts.render_ia_nodes import DOC, render

        self.assertEqual(DOC.read_text(encoding="utf8"), render())

    def test_task_budget_and_nested_cadence(self):
        a = Workflow("wuthering")
        self.assertEqual(a.schedule(), (EVENT, None))
        self.assertEqual(
            [a.failed_check() for _ in range(4)],
            ["retry", "retry", "external_review", "blocked"],
        )
        a = Workflow("wuthering")
        for s in [
            "needs_check",
            "ready",
            "checked",
            "incomplete",
            "missing",
            "selected",
            "frozen",
            "material_needed",
            "selected",
            "authorized",
            "verified",
            "matched",
            "ready",
        ]:
            a.signal(s)
        self.assertEqual(a.current, "C4")
        self.assertEqual(a.schedule()[1].fps, 24)
        o = obs("wuthering", "CLEAR", 1, interaction_prompt=False)
        o.objects = [{"type": "reward_chest_marker", "center_client": [812, 398]}]
        result = a.locator.observe(o, Decision("accept", "ok"))
        self.assertEqual(a.schedule(result)[1].fps, 10)
        self.assertEqual(a.current, "C4")
        result = see(a.locator, "CLEAR", 2, interaction_prompt=True)
        self.assertEqual(a.schedule(result)[0], EVENT)
        self.assertEqual(a.current, "C4")
        self.assertEqual(a.signal("settled"), "C5")

    def test_all_diagram_nodes_and_edges_are_accounted_for(self):
        for game, title in (("starrail", "StarRail"), ("wuthering", "Wuthering")):
            nodes = profile(game).tasks
            tree = ET.parse(ROOT / f"docs/{title}-Control-Flow.drawio")
            cells = tree.findall(".//mxCell")
            ids = {
                c.get("id")
                for c in cells
                if c.get("value") and re.fullmatch("[ABCD][0-9]+|team", c.get("id", ""))
            }
            self.assertEqual(set(nodes), ids)
            # The original business flow predates the single startup request.
            # Pin its three superseded edges separately. test_ia_diagrams checks
            # every current HSM transition against the executable profile.
            historical = {("A2", "A3"), ("A6", "A9"), ("A6", "B1")}
            old_edges = {
                (c.get("source"), c.get("target")) for c in cells if c.get("source") in ids
            }
            self.assertEqual(
                {(a, b) for a, b in old_edges if b not in nodes[a].edges.values()},
                historical,
            )
            for n in (*nodes.values(), *profile(game).views.values()):
                self.assertGreater(n.recovery.limit, 0)
                self.assertGreater(n.recovery.timeout, n.recovery.grace)
                if n.request:
                    self.assertLessEqual(n.request.fps, profile(game).policy.limit)

    def test_fallback_never_skips_budget_or_completion_checks(self):
        for game in ("starrail", "wuthering"):
            a = Workflow(game)
            with self.assertRaises(ValueError):
                a.signal("all_verified")
            for e in (
                "needs_check",
                "ready",
                "checked",
                "incomplete",
                "missing",
                "selected",
                "frozen",
            ):
                a.signal(e)
            self.assertEqual(a.current, "B4")
            a.signal("ordinary" if game == "starrail" else "material_needed")
            a.signal("selected")
            with self.assertRaises(ValueError):
                a.signal("authorized", pending=True)
            self.assertEqual(a.current, "B7")
            self.assertEqual(a.signal("unsafe"), "B8")
            for e in ("stopped", "logged", "exited"):
                a.signal(e)
            self.assertEqual(a.current, "D9")
            with self.assertRaises(ValueError):
                a.signal("needs_check")

    def test_game_specific_task_loops(self):
        for game, steps in (
            (
                "wuthering",
                "echo_needed selected authorized verified matched ready settled game_managed recorded returned",
            ),
            (
                "starrail",
                "monday_available selected authorized direct_swap swapped result_visible check_items item_checked verified returned",
            ),
        ):
            a = Workflow(game)
            for s in (
                "needs_check ready checked incomplete available specified frozen " + steps
            ).split():
                a.signal(s)
            self.assertEqual(a.current, "B1")
            for s in ["checked", "all_verified", "saved", "finished"]:
                a.signal(s)
            self.assertEqual(a.current, "D9")

    def test_plan_is_frozen_once_and_exit_never_reopens_a_stage(self):
        for game in ("starrail", "wuthering"):
            a = Workflow(game)
            for event in "needs_check ready checked".split():
                a.signal(event)
            with self.assertRaises(ValueError):
                a.signal("repeat")
            for event in "incomplete available specified frozen".split():
                a.signal(event)
            self.assertEqual(a.current, "B4")
            a.signal("interrupted")
            for event in (
                "network_verified" if game == "starrail" else "paused",
                "recovered",
                "reconciled",
                "checked",
                "incomplete",
            ):
                a.signal(event)
            self.assertEqual(a.current, "B4")
            b = Workflow(game)
            for event in "needs_check ready checked all_verified".split():
                b.signal(event)
            self.assertEqual(b.current, "B3")
            with self.assertRaises(ValueError):
                b.signal("saved", pending=True)
            b.signal("target_changed")
            self.assertEqual(b.signal("deferred"), "D7")
            self.assertFalse(b.plan_frozen)

    def test_recovery_limit_and_pending_control(self):
        a = Workflow("starrail")
        a.signal("needs_check")
        a.signal("interrupted")
        with self.assertRaises(ValueError):
            a.signal("network_verified", pending=True)
        a.signal("network_verified")
        for state in ("D2", "D2", "D6"):
            self.assertEqual(a.signal("retry"), state)
        self.assertEqual(a.recoveries, 3)


class SensorTests(TestCase):
    def test_same_world_needs_history_and_receipts_never_advance(self):
        a = Locator("starrail")
        self.assertEqual(see(a, "WORLD", 1).node, "A2.world")
        receipt = {
            "state": "SENT",
            "session_id": "session",
            "frame_id": 1,
            "completed_ns": 2200000000,
        }
        with self.assertRaises(ValueError):
            a.after_input({**receipt, "session_id": "other"})
        a.after_input(receipt)
        with self.assertRaises(ValueError):
            a.after_input(receipt)
        self.assertEqual(see(a, "DAILY_TRAINING", 2).status, "stale")
        self.assertEqual(a.current, "A2.world")
        self.assertEqual(see(a, "DAILY_TRAINING", 3).node, "B1.daily")
        self.assertEqual(see(a, "WORLD", 4).node, "B1.world")
        self.assertEqual(see(a, "WORLD", 5).status, "hold")
        self.assertEqual(see(a, "RELIC", 6).reason, "unexpected_transition")
        self.assertEqual(a.current, "B1.world")

    def test_multi_node_team_and_support(self):
        a = Locator("starrail")
        m = {"members": list("ABCD"), "support": False}
        self.assertEqual(see(a, "TEAM", 1, **m).node, "C1.team")
        self.assertEqual(see(a, "SUPPORT", 2, **m).node, "C1.support")
        m.update(support=True, support_slot=2, support_name="C")
        self.assertIsNone(see(a, "TEAM", 3, **m).node)
        m["support_name"] = "B"
        self.assertEqual(see(a, "SUPPORT", 4, **m).node, "C2.swap")
        self.assertEqual(see(a, "TEAM", 5, **m).node, "C4.team")

    def test_wait_through_auto_battle_cutscene_until_result(self):
        a = Locator("starrail")
        battle = see(a, "BATTLE", 1)
        self.assertEqual((battle.mode, battle.request.fps), (PERIODIC, 2))
        for n in range(2, 14):
            x = see(a, "UNKNOWN", n)
            self.assertIsNone(x.node)
            self.assertEqual(a.current, "C4.auto")
        self.assertEqual(see(a, "BATTLE_RESULT", 14, success=True).node, "C5.result")
        self.assertEqual(see(a, "RELIC", 15).node, "C7.item")
        self.assertEqual(see(a, "BATTLE_RESULT", 16).node, "C5.marked")
        self.assertEqual(see(a, "STAGE", 17).node, "C6.leave")
        self.assertEqual(see(a, "WORLD", 18).node, "C6.world")

    def test_second_drop_keeps_the_same_batch_and_clock_has_a_deadline(self):
        a = Locator("starrail")
        for i, scene in enumerate(
            ("BATTLE_RESULT", "RELIC", "BATTLE_RESULT", "RELIC", "BATTLE_RESULT"), 1
        ):
            self.assertIsNotNone(see(a, scene, i).node)
        self.assertEqual(a.current, "C5.marked")
        a = Locator("starrail")
        for n, at, want in [
            (1, 1, "watch"),
            (2, 100, "watch"),
            (3, 152, "external_review"),
        ]:
            o = obs("starrail", "UNKNOWN", n, at=at, transition_hint="battle_hud")
            self.assertEqual(a.observe(o, Decision("wait", "battle_hud")).status, want)

    def test_invalid_combat_evidence_never_schedules_an_input(self):
        for slot in (True, 2, None):
            self.assertIsNone(see(Locator("zzz"), "YIXUAN", 1, active_slot=slot).node)
        for marker in ([-1, 100], [0, 1080], ["right", 10], [1]):
            o = obs("wuthering", "CLEAR", 1, interaction_prompt=False)
            o.objects = [{"type": "reward_chest_marker", "center_client": marker}]
            self.assertIsNone(Locator("wuthering").observe(o, Decision("accept", "test")).node)
        options = [{"multiplier": True, "cost": 40}, {"multiplier": 2, "cost": 80}]
        self.assertIsNone(
            see(
                Locator("wuthering"),
                "REWARD_CONFIRM",
                1,
                waveplate={"current": 180, "maximum": 240},
                reward_options=options,
            ).node
        )

    def test_wu_switches_modes_and_never_resumes_combo_after_clear(self):
        a = Locator("wuthering")
        self.assertEqual(see(a, "READY", 1).mode, PERIODIC)
        self.assertEqual(see(a, "START", 2).node, "C2.start")
        z = see(a, "FIGHT", 3, active_slot=1)
        self.assertEqual((z.mode, z.request.level, z.request.fps), (CONTINUOUS, "L1", 24))
        self.assertEqual(see(a, "FIGHT", 4, at=3.01, active_slot=1).status, "hold")
        self.assertEqual(see(a, "FIGHT", 5, at=3.05, active_slot=1).status, "tick")
        self.assertIsNone(see(a, "CLEAR", 6, interaction_prompt=False).node)
        o = obs("wuthering", "CLEAR", 7, interaction_prompt=False)
        o.objects = [{"type": "reward_chest_marker", "center_client": [30, 88]}]
        x = a.observe(o, Decision("accept", "ok"))
        self.assertEqual((x.node, x.request.fps), ("C4.seek", 10))
        self.assertIsNone(see(a, "FIGHT", 8, active_slot=1).node)
        self.assertEqual(see(a, "CLEAR", 9, interaction_prompt=True).mode, EVENT)
        self.assertIsNone(see(a, "REWARD_CONFIRM", 10).node)
        options = [{"multiplier": i, "cost": i * 40} for i in (1, 2)]
        z = see(
            a,
            "REWARD_CONFIRM",
            11,
            waveplate={"current": 85, "maximum": 240},
            reward_options=options,
        )
        self.assertEqual((z.node, z.request.level), ("C4.cost", "L3"))
        self.assertEqual(see(a, "SETTLED", 12).node, "C5.result")

    def test_watch_is_not_a_command_and_has_a_deadline(self):
        p = Navigator("wuthering")
        p.phase = "detail"
        for n in (1, 2):
            o = obs("wuthering", "DAILY", n, activity=0)
            o.elements = [{"id": "training_tab", "box_client": [1, 2, 3, 4]}]
            o.issues.append("daily_body_pending")
            self.assertIsNone(p.inspect(o, p.route.policy.decide(o)))
            self.assertEqual(p.location.status, "watch")
        a = Locator("wuthering")
        self.assertEqual(a.observe(o, p.route.policy.decide(o)).status, "watch")
        o.frame = replace(o.frame, frame_id=3, captured_ns=26_000_000_000)
        self.assertEqual(a.observe(o, p.route.policy.decide(o)).status, "external_review")

    def test_clock_is_provisional_and_requires_recent_start(self):
        for prior, when, want in (
            (False, 2, None),
            (True, 6, None),
            (True, 3, "C4.fight"),
        ):
            a = Locator("wuthering")
            if prior:
                see(a, "START", 1)
            o = obs("wuthering", "UNKNOWN", 2, at=when)
            o.issues.append("scene_unresolved")
            o.confidence.candidates["transition_hint"] = "combat_clock"
            result = a.observe(o, a.config.policy.decide(o))
            self.assertEqual(result.node, want)
            if want:
                self.assertEqual(result.status, "watch")
                self.assertEqual(see(a, "FIGHT", 3, at=4, active_slot=2).status, "enter")

    def test_count_completed_retries_only_and_escalate_once(self):
        a = Locator("wuthering")
        see(a, "FIGHT", 1, active_slot=1)
        for n, t, expected in [
            (2, 2, "wait"),
            (3, 2.3, "retry"),
            (4, 2.31, "wait"),
            (5, 2.6, "retry"),
            (6, 2.9, "external_review"),
            (7, 3, "blocked"),
        ]:
            self.assertEqual(see(a, "UNKNOWN", n, at=t).status, expected)
        self.assertEqual(a.attempts, 3)

    def test_no_live_or_cross_session_pixels_in_replay(self):
        a = Locator("starrail")
        o = example("starrail", "WORLD", "L3")
        with self.assertRaises(ValueError):
            asyncio.run(a.read(None, o.frame))
        a.observe(o, Decision("accept", "test"))
        o.frame = replace(o.frame, session_id="other")
        with self.assertRaises(ValueError):
            a.observe(o, Decision("accept", "test"), continuation=True)
        with self.assertRaises(ValueError):
            see(a, "WORLD", 2)
