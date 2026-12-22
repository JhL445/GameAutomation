"""Five isolated briefs. All traffic stays in temporary replay mailboxes."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps.node_control import profile
from apps.terra import Terra, prompt, submit, validate
from apps.terra_context import GAMES, context, load_profile
from scripts.terra_events import receive


PHASES = {
    "starrail": ("supply_result", "A2.supply", "列车补给"),
    "wuthering": ("B1.echo.quantity", "B1.daily", "结晶波片"),
    "zzz": ("daily.DAILY_200", "daily.DAILY_200", "丽都城募"),
    "genshin": ("commissions", "daily.DAILY", "原粹树脂"),
    "nte": ("victory", "seek.VICTORY", "纪念品"),
}


class ContextTests(TestCase):
    def test_live_responsibilities_do_not_authorize_replay_input(self):
        for game, (phase, _, _) in PHASES.items():
            with self.subTest(game=game):
                req = dict(
                    id=uuid4().hex,
                    game=game,
                    kind="review",
                    phase=phase,
                    context=context(game, "review", {"phase": phase}),
                    control={"allowed": ["hold", "escalate"], "targets": {}},
                )
                live = prompt(dict(req, mode="live"))
                replay = prompt(dict(req, mode="replay"))
                self.assertIn("本地 IA 负责调度和输入", live)
                self.assertIn("不另发消息", live)
                self.assertNotIn("Design Agent", live)
                self.assertIn("hold|escalate", live)
                self.assertIn("context.limits", live)
                self.assertIn("先核未决", req["context"]["limits"])
                self.assertIn("取舍时优先完成每日并核实领奖", req["context"]["limits"])
                self.assertNotIn("实机联测", replay)
                self.assertIn("不操作游戏", replay)

    def test_all_profiles_resolve_real_nodes_and_files(self):
        self.assertEqual(set(GAMES), set(PHASES))
        for game in GAMES:
            with self.subTest(game=game):
                cfg = load_profile(game)
                hsm = profile(game)
                graph = {**hsm.tasks, **hsm.views}
                self.assertTrue(set(cfg["aliases"].values()) <= graph.keys())
                self.assertTrue(set(cfg["planning_nodes"]) <= graph.keys())
                self.assertTrue(cfg["recovery"].keys() <= graph.keys() | cfg["aliases"].keys())
                plan = context(game, "plan", {})
                self.assertEqual(set(plan["nodes"]), set(cfg["planning_nodes"]))
                self.assertEqual(plan["guidance"], cfg["plan"])
                self.assertIn("本轮预算", plan["limits"])
                self.assertIn("无需等待每日完成", plan["limits"])
                self.assertIn("取舍时优先完成每日并核实领奖", plan["limits"])
                self.assertIn("docs/Ext-Agent-Handbook.md", plan["references"])
                self.assertTrue(all(Path(ref).is_file() for ref in plan["references"]))
                for key in graph:
                    brief = context(game, "review", {"phase": key})
                    self.assertEqual(brief["anchor"], key)
                    self.assertIn(key, brief["nodes"])
                    self.assertTrue(set(brief["nodes"]) <= graph.keys())

    def test_request_owned_fields_do_not_leak_across_games_or_turns(self):
        prior = context("zzz", "review", {"phase": "daily.ENTRY"})
        for key in ("modules", "terms", "levels"):
            prior[key].clear()
        prior["nodes"]["daily.ENTRY"]["edges"].clear()
        self.assertTrue(
            context("zzz", "review", {"phase": "daily.ENTRY"})["nodes"]["daily.ENTRY"]["edges"]
        )
        for game in GAMES:
            brief = context(game, "plan", {})
            self.assertEqual(set(brief["levels"]), {"L1", "L2", "L3"})
            self.assertTrue(brief["modules"])
            self.assertTrue(brief["terms"])

    def test_aliases_and_unknown_phases_never_import_another_game(self):
        wave = context("wuthering", "review", {"phase": "B1.echo.debit"})
        self.assertEqual(wave["phase"], "B1.echo.debit")
        self.assertIn("随机声骸盒", wave["guidance"])
        self.assertNotIn("B5", wave["nodes"])
        rail = context(
            "starrail", "review", {"phase": "world", "control": {"checking_supply": True}}
        )
        self.assertEqual(rail["anchor"], "A2.supply")
        unknown = context("genshin", "review", {"phase": "disc.team"})
        self.assertIsNone(unknown["anchor"])
        self.assertNotIn("disc.team", unknown["nodes"])
        with self.assertRaises(ValueError):
            context("zzz", "plan", {"identity": {"game": "nte"}})
        with self.assertRaises(ValueError):
            context("zzz", "review", {"control": {"game": "wuthering"}})
        with self.assertRaises(ValueError):
            load_profile("../zzz")

    def test_reply_lock_retries_only_the_read_and_malformed_data_is_rejected(self):
        original = Path.read_text
        reads = 0
        sent = []

        def busy_once(path, *args, **kwargs):
            nonlocal reads
            if path.name == "answer.json":
                reads += 1
                if reads == 1:
                    raise PermissionError("temporary sharing violation")
            return original(path, *args, **kwargs)

        def responder(*_):
            token = agent.records[-1]["id"]
            sent.append(token)
            submit(token, "defer", "使用本地后备", root=root)
            if len(sent) == 2:
                (root / token / "answer.json").write_text("{}", encoding="utf8")

        with TemporaryDirectory() as tmp, patch.object(Path, "read_text", busy_once):
            root = Path(tmp)
            agent = Terra(str(uuid4()), "replay", root=root, timeout=2, send=responder)
            self.assertEqual(agent._ask("starrail", "plan", {})["choice"], "defer")
            self.assertEqual((len(sent), reads), (1, 2))
            with self.assertRaisesRegex(ValueError, "unexpected fields"):
                agent._ask("starrail", "plan", {})
            self.assertEqual((len(sent), reads), (2, 3))
            self.assertEqual(agent.records[-1]["status"], "invalid")

    @patch("apps.terra.preview", return_value=b"synthetic")
    def test_four_network_prompts_are_isolated_and_can_wait(self, _):
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
            root, session = Path(tmp), uuid4().hex
            agent = Terra(
                str(uuid4()),
                "replay",
                root=root,
                timeout=5,
                session=session,
                send=lambda *_: self.fail("external dispatch is disabled"),
            )
            for game in ("genshin", "wuthering", "nte", "zzz"):
                phase = PHASES[game][0]
                scene = "RECONNECT" if game == "nte" else "NETWORK_ERROR"
                control = {
                    "state": phase,
                    "episode": game,
                    "allowed": ["hold", "wait"],
                    "targets": {},
                    "observed": scene,
                }
                future = pool.submit(
                    agent.review, game, phase, "network", 3, 3, None, control=control
                )
                req = receive(session, "replay", root=root, timeout=3)
                self.assertIsNotNone(req)
                self.assertEqual(req["context"]["game_id"], game)
                self.assertIn(req["context"]["guidance"], prompt(req))
                self.assertIsNone(receive(session, "live", root=root, timeout=0))
                with self.assertRaises(ValueError):
                    submit(req["id"], "reconnect", "不允许跨游戏重登", scene, root=root)
                submit(req["id"], "wait", "保留当前节点，等待重连", scene, root=root)
                self.assertEqual(future.result(timeout=4)["choice"], "wait")

    def test_one_listener_five_games_uses_fresh_request_and_reply_binding(self):
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
            root, session = Path(tmp), uuid4().hex
            agent = Terra(
                str(uuid4()),
                "replay",
                root=root,
                timeout=5,
                session=session,
                send=lambda *_: self.fail("unexpected external queue"),
            )
            previous = None
            for game, (phase, anchor, term) in PHASES.items():
                control = {"state": phase, "allowed": ["hold", "escalate"], "targets": {}}
                future = pool.submit(
                    agent._ask,
                    game,
                    "review",
                    {"phase": phase, "pending": True, "control": control},
                )
                req = receive(session, "replay", root=root, timeout=3)
                self.assertIsNotNone(req)
                brief = req["context"]
                self.assertEqual(brief["game_id"], game)
                self.assertEqual(brief["anchor"], anchor)
                self.assertIn(term, brief["terms"].values())
                self.assertIn(brief["game"], prompt(req))
                self.assertIn(brief["guidance"], prompt(req))
                self.assertIsNone(receive(session, "live", root=root, timeout=0))
                with self.assertRaises(ValueError):
                    submit(req["id"], "recover", "未决禁止恢复", "WORLD", root=root)
                if previous:
                    with self.assertRaises(ValueError):
                        validate(req, dict(previous, id=req["id"]))
                    with self.assertRaises(ValueError):
                        prompt(dict(req, game="nte" if game != "nte" else "zzz"))
                submit(req["id"], "hold", "保留现场", "UNKNOWN", root=root)
                previous = future.result(timeout=5)
                self.assertEqual(previous["id"], req["id"])
            self.assertIsNone(receive(session, "replay", root=root, timeout=0))
