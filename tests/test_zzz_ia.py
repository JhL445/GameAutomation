"""Checks for ZZZ's v2 perception, task isolation and dry-run controls."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from apps.node_control import CONTINUOUS, EVENT, Locator, Workflow, profile
from apps.vision_review import validate
from apps.zzz import vision_policy as policy
from apps.zzz.agent import LIMITS
from apps.zzz.nodes import DAILY
from apps.zzz.submachines import LocalAgent, Patrol, Proposal, stable
from ext_intf.launch import LaunchError
from tests.test_vision_quality import example
from visual_processing import VisualProcessor


def obs(scene, n=1, **facts):
    o = example("zzz", scene, "L3")
    t = n * 50_000_000
    o.frame = replace(
        o.frame,
        origin="REPLAY",
        input_ready=False,
        frame_id=n,
        captured_ns=t,
        ready_ns=t,
        received_ns=t,
    )
    o.facts.update(facts)
    o.confidence.fields.update({k: "high" for k in facts})
    return o


def observe(machine, o):
    return machine.observe(o, policy.decide(o))


def propose(agent, o):
    return agent.observe(o, observe(agent.workflow.locator, o))


def receipt(o, op="reviewed_click"):
    f = o.frame
    return {
        "action": op,
        "completed_ns": f.captured_ns + 1,
        "state": "SENT",
        "frame_id": f.frame_id,
        "session_id": f.session_id,
    }


class ZZZNodeTests(TestCase):
    def test_noncombat_starts_detailed_and_rechecks_after_combat(self):
        self.assertEqual(Locator("zzz").request, policy.DETAIL)
        for scene in (*DAILY, "DISC_LIST", "DISC_RESULT", "MATERIAL_CLEAR"):
            current = obs(scene)
            self.assertEqual(policy.select(current), policy.DETAIL)
            current.detail = "L2"
            self.assertEqual(policy.decide(current).request, policy.DETAIL)
        for scene in ("YIXUAN", "FUFU", "LUCIA", "DISC_CHARGED"):
            self.assertEqual(policy.select(obs(scene)), policy.COMBAT)

    def test_modes_and_isolated_branches(self):
        p = profile("zzz")
        self.assertEqual(DAILY.keys(), LIMITS.keys())
        self.assertEqual(len(p.views), 49)
        self.assertEqual(p.views["disc.detail"].mode, EVENT)
        w = Workflow("zzz")
        self.assertEqual(w.signal("materials"), "material")
        a = observe(w.locator, obs("YIXUAN", active_slot=1, ultimate_ready=True))
        self.assertEqual(w.schedule(a), (CONTINUOUS, policy.COMBAT))
        b = observe(w.locator, obs("DISC_RESULT", 2, power=108, drops=[0]))
        self.assertIsNone(b.node)
        self.assertEqual(w.locator.current, "material.fight")
        with self.assertRaises(ValueError):
            w.signal("verified", pending=True)
        self.assertEqual(w.signal("verified"), "A7")

    def test_repeated_unknown_blocks_once(self):
        l = Locator("zzz")
        seq = [observe(l, obs("UNKNOWN", n)).status for n in (1, 801, 861, 921, 981, 1041)]
        self.assertEqual(seq[-2:], ["external_review", "blocked"])

    def test_team_fades_do_not_leave_the_material_task(self):
        l = Locator("zzz")
        self.assertEqual(observe(l, obs("YIXUAN_TEAM", 1, power_check=True)).node, "material.team")
        self.assertIsNone(observe(l, obs("CHECK_POWER", 2, power_check=False)).node)
        self.assertEqual(observe(l, obs("UNKNOWN", 210)).status, "wait")
        self.assertEqual(observe(l, obs("YIXUAN", 235, active_slot=1)).node, "material.fight")
        self.assertEqual(observe(l, obs("UNKNOWN", 236)).status, "wait")
        self.assertEqual(observe(l, obs("UNKNOWN", 321)).status, "wait")
        self.assertEqual(
            observe(l, obs("MATERIAL_CLEAR", 324, materials={"a": 16})).node,
            "material.result",
        )

    def test_no_route_is_auto_paid(self):
        with patch(
            "apps.zzz.submachines.policy",
            return_value={
                "rules": {"DONE": {"intent": "finish", "operation": "finish", "point": None}}
            },
        ):
            a = LocalAgent(Path())
        for n in (1, 2):
            self.assertIsNone(propose(a, obs("DONE", n, engagement=400, rewards_claimed=False)))
        self.assertFalse(a.controller.done)
        self.assertIsNone(propose(a, obs("DONE", 3, engagement=400, rewards_claimed=True)))
        self.assertEqual(
            propose(a, obs("DONE", 4, engagement=400, rewards_claimed=True)).operation,
            "finish",
        )
        self.assertEqual(a.workflow.current, "A7")
        self.assertIsNone(propose(a, obs("DISC_TRAINING", 5)))
        for amount in (None, 0, 59, 301, True):
            with self.assertRaises(ValueError):
                LocalAgent(Path(), "disc", budget=amount)

    def test_material_pair_window_tracks_the_scene(self):
        for scene, ms in (
            ("EXP_4", 334),
            ("YIXUAN_TEAM", 334),
            ("MATERIAL_CLEAR", 500),
            ("CHECK_POWER", 334),
            ("YIXUAN", 42),
        ):
            x, y = obs(scene), obs(scene, 2)
            t = x.frame.captured_ns + ms * 1_000_000
            y.frame = replace(y.frame, captured_ns=t, received_ns=t, ready_ns=t)
            self.assertTrue(stable(x, y, "material"), scene)
            # Only short, time-bounded gaps are allowed if a frame was skipped.
            y.frame = replace(y.frame, frame_id=3)
            self.assertEqual(stable(x, y, "material"), ms <= 150, scene)
        late = obs("YIXUAN", 6)
        late.frame = replace(late.frame, frame_id=2)
        self.assertFalse(stable(obs("YIXUAN"), late, "material"))

    def test_receipt_binding_and_no_cross_session_pair(self):
        a = LocalAgent(Path(), "disc", budget=60)
        x, y = (obs("DONE", n, engagement=400, rewards_claimed=True) for n in (1, 2))
        self.assertFalse(stable(x, replace(y, frame=replace(y.frame, session_id="other")), "disc"))
        self.assertIsNone(propose(a, x))
        self.assertEqual(propose(a, y).intent, "DISC_DAILY")
        for bad in (receipt(x), receipt(y, "escape")):
            with self.assertRaises(ValueError):
                a.confirm(bad)
        a.confirm(receipt(y))
        self.assertEqual(a.controller.phase, "TRAINING")
        with self.assertRaises(ValueError):
            a.confirm(receipt(y))

    def test_unreadable_power_only_allows_verified_item_inspection(self):
        a = LocalAgent(Path(), "disc", budget=120)
        c = a.controller
        c.phase = "RESULT"
        c.power = 168

        def weak(n):
            o = obs("DISC_RESULT", n, drops=[0], cost=60, power=None)
            o.issues.append("power_unreadable")
            self.assertEqual(policy.decide(o).usable_fields, ("drops",))
            return o

        self.assertIsNone(propose(a, weak(1)))
        self.assertIsNone(propose(a, weak(2)))
        self.assertEqual(c.runs, 0)
        c.slots = [0]
        self.assertEqual(propose(a, weak(3)).intent, "inspect_0")
        c.index = 1
        self.assertIsNone(propose(a, weak(4)))
        self.assertEqual(c.budget, 120)

    def test_battery_and_item_list_must_agree(self):
        c = Patrol(120)
        c.phase = "RESULT"
        c.power = 168
        with self.assertRaises(LaunchError):
            c.propose(obs("DISC_RESULT", 1, power=102, cost=60, drops=[0]))
        self.assertIsNone(c.propose(obs("DISC_RESULT", 2, power=108, cost=60, drops=[1])))
        self.assertEqual(
            c.propose(obs("DISC_RESULT", 3, power=108, cost=60, drops=[0])).intent,
            "inspect_0",
        )
        self.assertEqual(c.rounds, [(168, 108)])
        with self.assertRaises(ValueError):
            c.propose(obs("DISC_RESULT", 4, power=108, cost=60, drops=[0, 1]))
        self.assertEqual(c.budget, 60)

    def test_four_lines_need_a_second_pair_then_a_mark_readback(self):
        c = Patrol(60)
        c.phase = "DETAIL"
        d = {"series": "wing", "lines": 4, "mark": "new", "fingerprint": "0000"}
        attrs = {"slot": 3, "main": "def", "subs": ["def%", "pen", "atk", "cr"]}

        def detail(n):
            return obs("DISC_DETAIL", n, disc=d, attributes=attrs)

        self.assertIsNone(c.propose(detail(2)))
        self.assertIsNone(c.propose(detail(3)))
        choice = c.propose(detail(4))
        self.assertEqual(choice.intent, "discard")
        c.sent(detail(4), choice, 200000001)
        with self.assertRaises(ValueError):
            c.propose(detail(5))
        with self.assertRaises(ValueError):
            c.propose(
                obs(
                    "DISC_DETAIL",
                    6,
                    disc={**d, "mark": "discard", "fingerprint": "ffff"},
                )
            )
        after = obs("DISC_DETAIL", 7, disc={**d, "mark": "discard"})
        self.assertEqual(c.propose(after), Proposal("back_to_rewards", "escape"))
        self.assertFalse(c.history)
        c.sent(after, c.propose(after), 400000000)
        self.assertEqual(c.history, ["discard"])

    def test_known_perfect_and_ood(self):
        for series, expected in (("wing", "lock"), ("alien", "back_to_rewards")):
            c = Patrol(120)
            c.phase = "DETAIL"
            disc = {"series": series, "lines": 4, "mark": "new", "fingerprint": "0010"}
            attrs = {"slot": 3, "main": "def", "subs": ["atk%", "pen", "cd", "cr"]}
            self.assertIsNone(c.propose(obs("DISC_DETAIL", 2, disc=disc, attributes=attrs)))
            r = c.propose(obs("DISC_DETAIL", 4, disc=disc, attributes=attrs))
            self.assertEqual(r.intent, expected)
            self.assertEqual(c.needs_review, series == "alien")

    def test_finishing_without_a_second_charge(self):
        c = Patrol(120)
        c.phase = "RESULT"
        c.power = 168
        page = obs("DISC_RESULT", power=108, cost=60, drops=[0])
        self.assertEqual(c.propose(page).intent, "inspect_0")
        c.index = 1
        self.assertEqual(c.propose(page).intent, "DISC_AGAIN")
        c.needs_review = True
        finish = c.propose(page)
        self.assertEqual(finish.intent, "DISC_FINISH")
        c.sent(page, finish, 0)
        self.assertFalse(c.done)
        self.assertIsNone(c.propose(obs("DISC_STAGE", power=108, cost=60)))
        self.assertTrue(c.done)
        self.assertEqual(c.rounds, [(168, 108)])

    def test_early_combat_proposal_and_stale_observation(self):
        with patch("apps.zzz.submachines.policy", return_value={"rules": {}}):
            a = LocalAgent(Path(), "material")
        c = a.controller
        c.gate = 600_000_000
        with patch.object(c.agent, "next_action", return_value=None) as action:
            self.assertIsNone(c.propose(obs("YIXUAN_TEAM", 2, power_check=True)))
            action.assert_not_called()
            self.assertIsNone(c.propose(obs("EXP_4", 12, power_check=True)))
            action.assert_called_once()
        x = obs("EXP_4", 1, power_check=True)
        l = a.workflow.locator
        loc = observe(l, x)
        with self.assertRaises(ValueError):
            a.observe(obs("EXP_4", 2, power_check=True), loc)
        self.assertIsNone(propose(a, x))
        self.assertIsNone(a.offer)

    def test_diagram_nodes_match_routes(self):
        import xml.etree.ElementTree as et

        from tests.test_ia_diagrams import chart

        states, arrows = chart("ZZZ-IA-Routes")
        p = profile("zzz")
        # The overview is historical. The current HSM adds a post-exit
        # event branch. Check both new diagrams against every live view.
        diagrams = Path(__file__).resolve().parents[1] / "docs" / "hsm"
        current = set()
        for number in ("02", "03"):
            for cell in et.parse(diagrams / f"ZZZ-{number}.drawio").iter("mxCell"):
                key = cell.get("id", "").split("@")[0]
                if key.startswith(("disc.", "material.")):
                    current.add(key)
                    req = p.views[key].request
                    self.assertIn(f"{key}  ·  {req.level} / {req.fps}", cell.attrib["value"])
                if cell.get("edge"):
                    start, end = (cell.attrib[k].split("@")[0] for k in ("source", "target"))
                    self.assertIn(end, p.views[start].edges)
        self.assertEqual(current, {k for k in p.views if k.startswith(("material.", "disc."))})
        visible = {k.split("@")[0] for k in states if "." in k}
        self.assertTrue(current - {"disc.card"} <= visible)
        for k, v in states.items():
            if "." in k:
                name = k.split("@")[0]
                request = p.views[name].request
                self.assertEqual(v.split(), [name, "·", request.level, "/", str(request.fps)])
        for a, b in arrows:
            if a in p.views and b in p.views:
                self.assertIn(b, p.views[a].edges)
        daily, links = chart("ZZZ")
        self.assertEqual(set(daily.values()), DAILY.keys())
        # The original diagram describes the trained v1 policy. The v2
        # guide detour rejoins its exact destinations, including DONE.
        # A short world glimpse can precede the startup monthly overlay.
        detour = {("WORLD", "MONTHLY"), ("DAILY_FULL", "DONE")}
        for guide in ("F2_COMBAT", "F2_TARGETS"):
            detour.add(("WORLD", guide))
            detour.update((guide, b) for a, b in links if a == "WORLD")
        self.assertEqual(
            links | detour,
            {
                (a[6:], b[6:])
                for a, v in p.views.items()
                if a.startswith("daily.")
                for b in v.edges
                if b.startswith("daily.")
            },
        )

    def test_review_labels_and_missing_assets(self):
        validate({"scene": "DISC_DETAIL", "mark": "discard"}, "zzz")
        for row in (
            {"scene": "WORLD", "mark": "discard"},
            {"scene": "DISC_STAGE", "power": True},
            {"scene": "YIXUAN", "command": "attack"},
        ):
            with self.assertRaises(ValueError):
                validate(row, "zzz")
        with TemporaryDirectory() as root, self.assertRaises(LaunchError) as e:
            VisualProcessor(assets=root).prepare("zzz")
        self.assertEqual(e.exception.code, "INVALID_MODEL")
