"""Synthetic live bindings. Never create a controller or capture real pixels."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.zzz import vision_policy
from apps.zzz.live_v2 import Evidence, Live, LocalAgent, bind, check_pending, save
from ext_intf import LaunchError, windows
from ext_intf.control import Receipt
from tests.test_zzz_ia import obs, propose


def live(scene, n, **facts):
    o = obs(scene, n, **facts)
    o.frame = replace(o.frame, origin="WGC", input_ready=True)
    return o


class LiveTest(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.rules = {
            "rules": {
                "WORLD": {
                    "operation": "f2",
                    "point": None,
                    "intent": "open_daily",
                    "next": ["DAILY_START"],
                },
                "DONE": {
                    "operation": "finish",
                    "point": None,
                    "intent": "finish",
                    "next": [],
                },
            }
        }
        with patch("apps.zzz.submachines.policy", return_value=self.rules):
            self.agent = LocalAgent(self.root)

    def test_steam_launcher_coexists_but_duplicates_fail(self):
        exe = self.root / "Zenless Zone Zero" / "HYP.exe"
        procs = [(1, 10, "HYP.exe", None), (1, 11, "HYP.exe", None)]
        with (
            patch.object(windows.win32ts, "ProcessIdToSessionId", return_value=1),
            patch.object(windows.win32ts, "WTSEnumerateProcesses", return_value=procs),
            patch.object(windows.psutil, "Process") as proc,
        ):
            proc.return_value.exe.side_effect = [
                str(self.root / "other/HYP.exe"),
                str(exe),
            ]
            self.assertEqual(windows.find_pid(exe), 11)
            for path, code in (
                (exe, "MULTIPLE_INSTANCES"),
                (self.root / "HYP.exe", "PATH_CONFLICT"),
            ):
                proc.return_value.exe.side_effect = [str(exe), str(exe)]
                with self.assertRaises(LaunchError) as e:
                    windows.find_pid(path)
                self.assertEqual(e.exception.code, code)

    def test_header_requires_every_region_and_never_infers_claims(self):
        import numpy as np

        from visual_processing.games.zzz_rewards import MenuHeaders

        rng = np.random.default_rng(21)
        im = np.zeros((540, 960, 3), np.uint8)
        assets = {}
        for scene, regions in MenuHeaders.regions.items():
            for j, (l, t, r, b) in enumerate(regions):
                data = rng.integers(0, 256, (b - t, r - l, 3), dtype=np.uint8)
                assets[f"{scene}_{j}"] = data
                if scene == "EVENTS_LIST":
                    im[t:b, l:r] = data
        np.savez(self.root / "menu-headers-test.npz", **assets)
        headers = MenuHeaders(self.root, "test")
        pixels = im.repeat(2, axis=0).repeat(2, axis=1)
        self.assertEqual(headers.read(pixels)[0], "EVENTS_LIST")
        l, t, r, b = MenuHeaders.regions["EVENTS_LIST"][0]
        pixels[2 * t : 2 * b, 2 * l : 2 * r] = 0
        self.assertIsNone(headers.read(pixels))
        for scene in ("CITY_FUND_LEVELS", "EVENTS_LIST"):
            self.assertIsNone(propose(self.agent, live(scene, 1)))
            self.assertIsNone(propose(self.agent, live(scene, 2)))

    def test_stale_or_replay_fails(self):
        o = live("WORLD", 2)
        self.assertIsNone(propose(self.agent, live("WORLD", 1)))
        cmd = propose(self.agent, o)
        owner = o.frame.window
        self.assertEqual(bind(self.agent, owner, o, cmd).operation, "f2")
        for wrong in (
            replace(owner, pid=13),
            replace(owner, hwnd=21),
            replace(owner, monitor="DISPLAY1"),
        ):
            with self.assertRaises(LaunchError):
                bind(self.agent, wrong, o, cmd)
        with self.assertRaises(LaunchError):
            bind(self.agent, owner, o, replace(cmd))
        orig = o.frame
        for f in (
            replace(orig, origin="REPLAY"),
            replace(orig, input_ready=False),
            replace(orig, window=replace(owner, is_foreground=False)),
        ):
            o.frame = f
            with self.assertRaises(LaunchError):
                bind(self.agent, owner, o, cmd)
        o.frame = orig
        self.agent.confirm(
            {
                "action": "f2",
                "session_id": orig.session_id,
                "frame_id": 2,
                "state": "SENT",
                "completed_ns": orig.captured_ns + 1,
            }
        )
        with self.assertRaises(LaunchError):
            bind(self.agent, owner, o, cmd)

    def test_only_switch_tab_after_f2_and_never_resend(self):
        a = self.agent
        for scene, n in (("F2_COMBAT", 1), ("F2_COMBAT", 2), ("WORLD", 3)):
            self.assertIsNone(propose(a, live(scene, n)))
        for scene, n, intent, operation in (
            ("WORLD", 4, "open_daily", "f2"),
            ("F2_COMBAT", 6, "select_daily_tab", "reviewed_click"),
        ):
            if n == 6:
                self.assertIsNone(propose(a, live(scene, n - 1)))
            o = live(scene, n)
            p = propose(a, o)
            self.assertEqual(p.intent, intent)
            bind(a, o.frame.window, o, p)
            a.confirm(
                {
                    "session_id": o.frame.session_id,
                    "frame_id": n,
                    "action": operation,
                    "state": "SENT",
                    "completed_ns": o.frame.ready_ns + 1,
                }
            )
        for n in (7, 8):
            self.assertIsNone(propose(a, live("F2_COMBAT", n)))
        self.assertEqual(a.controller.agent.expected, {"DAILY_START"})
        for n in (9, 10):
            propose(a, live("DONE", n, engagement=400, rewards_claimed=True))
        self.assertEqual(a.workflow.current, "A7")

    def test_merged_hold_is_preserved_if_next_input_uses_it(self):
        folder = self.root / "daily"
        with (
            ThreadPoolExecutor(1) as pool,
            patch("apps.vision_events.save_trace", return_value=folder / "obs.json"),
        ):
            writer = Evidence(folder, pool)
            loc = SimpleNamespace(node="daily.WORLD", status="hold", reason="same_node", attempts=0)
            for n in range(1, 5):
                o = live("WORLD", n)
                item = SimpleNamespace(
                    observation=o,
                    decision=vision_policy.decide(o),
                    request=vision_policy.STANDARD,
                    started_ns=o.frame.captured_ns,
                    ready_ns=o.frame.ready_ns,
                )
                writer.record(item, loc, **({"basis": 3} if n == 4 else {}))
            summary = writer.finish()
        rows = [
            json.loads(s) for s in (folder / "events.jsonl").read_text(encoding="utf8").splitlines()
        ]
        self.assertEqual([e["source"]["frame"] for e in rows], [1, 3, 4])
        self.assertEqual(rows[1]["handling"]["basis_for"], 4)
        self.assertEqual((summary["kept"], summary["merged"]), (3, 1))

    def test_durable_interlock(self):
        ledger = self.root / "ledger.json"
        with (
            patch("apps.zzz.live_v2.LEDGER", ledger),
            patch("apps.zzz.live_v2.STATE", self.root),
        ):
            check_pending()
            for row in (
                {"state": "running"},
                {"pending": {"command": "f2"}},
                {"farm_pending": True},
                {"rewards": {"pending": "claim"}},
            ):
                save(ledger, row)
                with self.assertRaises(LaunchError):
                    check_pending()

    def test_failure_summary_links_to_a_single_retained_event_after_flush(self):
        from contextlib import nullcontext

        from apps.zzz import live_v2
        from apps.zzz.campaign import Campaign
        from apps.zzz.monitor import Monitor

        for mode in ("timeout", "INPUT_UNCERTAIN", "RuntimeError"):
            folder = self.root / mode
            monitor = Monitor(folder / "state", "test", live_v2.VERSION)
            campaign = Campaign(monitor, budget=0)
            campaign.start()
            frames = [live("WORLD", i) for i in (1, 2)]
            w = frames[0].frame.window
            manager = Mock(p=SimpleNamespace(monitor="secondary"))
            manager.launch.return_value = {
                "action": "launched",
                "pid": w.pid,
                "hwnd": w.hwnd,
                "state": "ON_TARGET",
            }
            manager.status.return_value = {"state": "NOT_RUNNING"}
            stream = Mock(replaced=0)
            stream.take.side_effect = [
                SimpleNamespace(
                    observation=o,
                    decision=vision_policy.decide(o),
                    request=vision_policy.STANDARD,
                    started_ns=o.frame.captured_ns,
                    ready_ns=o.frame.ready_ns,
                )
                for o in frames
            ]
            ctrl = Mock()
            ctrl.perform.side_effect = (
                RuntimeError("mock") if mode == "RuntimeError" else LaunchError(mode, "mock")
            )
            with (
                self.subTest(mode=mode),
                patch("builtins.print"),
                patch("traceback.print_exc"),
                patch.object(live_v2, "LEDGER", folder / "ledger.json"),
                patch.object(live_v2, "installed", return_value=live_v2.VERSION),
                patch.object(live_v2, "target_matches", return_value=True),
                patch.object(live_v2, "WindowManager") as wm,
                patch.object(live_v2, "MenuRewards") as menus,
                patch.object(live_v2, "ObservationStream", return_value=nullcontext(stream)),
                patch.object(
                    live_v2.RouteWatch,
                    "inspect",
                    side_effect=[None, "timeout" if mode == "timeout" else None],
                ),
                patch.object(live_v2.RouteWatch, "recover", return_value=False),
                patch("apps.zzz.submachines.policy", return_value=self.rules),
                patch("apps.vision_events.save_trace", return_value=folder / "daily" / "obs.json"),
            ):
                wm.return_value.get_info.return_value = w
                menus.return_value.signin.return_value = False
                self.assertEqual(
                    live_v2._run_owned(manager, None, ctrl, folder, {"extra": None}, campaign), 1
                )
            summary = json.loads((folder / "summary.json").read_text(encoding="utf8"))
            failure = summary["failure"]
            self.assertEqual(monitor.view()["current"]["failure"], failure)
            self.assertEqual(failure["phase"], "routine")
            last = failure["last_observation"]
            self.assertEqual(
                (last["node"], last["session"], last["frame"]), ("daily.WORLD", "session", 2)
            )
            kept = failure["last_kept"]
            rows = (folder / kept["events"]).read_text(encoding="utf8").splitlines()
            self.assertEqual((len(rows), kept["line"]), (2, 2))
            event = json.loads(rows[kept["line"] - 1])
            self.assertEqual(
                (event["session"], event["source"]["frame"]), (kept["session"], kept["frame"])
            )
            if mode == "timeout":
                ctrl.perform.assert_not_called()
                self.assertEqual(last["trigger"], event["handling"]["trigger"])
            else:
                ctrl.perform.assert_called_once()
                self.assertEqual(event["handling"]["error"], mode)
                self.assertIn("pending", summary)

    def test_failure_after_merged_hold_points_to_existing_frame_only(self):
        folder = self.root / "daily"
        with (
            ThreadPoolExecutor(1) as pool,
            patch("apps.vision_events.save_trace", return_value=folder / "obs.json"),
        ):
            writer = Evidence(folder, pool)
            loc = SimpleNamespace(node="daily.WORLD", status="hold", reason="same_node", attempts=0)
            for n in (1, 2, 3):
                o = live("WORLD", n)
                item = SimpleNamespace(
                    observation=o,
                    decision=vision_policy.decide(o),
                    request=vision_policy.STANDARD,
                    started_ns=o.frame.captured_ns,
                    ready_ns=o.frame.ready_ns,
                )
                writer.begin(item, loc)
                writer.record(item, loc)
            writer.abort("FRAME_TIMEOUT")
            summary = writer.finish()
        self.assertEqual((summary["kept"], summary["merged"]), (1, 2))
        self.assertEqual(summary["last_kept"]["frame"], 1)

    def test_expiry_rechecks_two_new_frames_only_before_input(self):
        for code, attempts in (("STALE_FRAME", [2, 4, 6]), ("INPUT_UNCERTAIN", [2])):
            with (
                self.subTest(code=code),
                patch("apps.zzz.live_v2.MenuRewards") as menus,
                patch("apps.zzz.live_v2.LEDGER", self.root / "ledger.json"),
                patch("apps.zzz.submachines.policy", return_value=self.rules),
            ):
                items = [live("WORLD", n) for n in range(1, 7)]
                stream = Mock()
                stream.take.side_effect = [
                    SimpleNamespace(
                        observation=o,
                        decision=vision_policy.decide(o),
                        request=vision_policy.STANDARD,
                    )
                    for o in items
                ]
                menus.return_value.signin.return_value = False
                ctrl = Mock()
                ctrl.perform.side_effect = LaunchError(code, "mock")
                session = Live(None, items[0].frame.window, self.root, {})
                with self.assertRaises(LaunchError):
                    session.drive(LocalAgent(self.root), {"actions": []}, stream, ctrl, Mock())
                self.assertEqual(
                    [c.args[0].frame_id for c in ctrl.perform.call_args_list], attempts
                )
                self.assertEqual("pending" in session.status, code == "INPUT_UNCERTAIN")

    def test_done_after_return_not_after_send(self):
        samples = [live("WORLD", n) for n in range(1, 6)]
        samples += [live("DONE", n, engagement=400, rewards_claimed=True) for n in (6, 7)]
        stream = Mock()
        stream.take.side_effect = [
            SimpleNamespace(
                observation=o,
                decision=vision_policy.decide(o),
                request=vision_policy.STANDARD,
            )
            for o in samples
        ]
        ctrl = Mock()
        ctrl.perform.side_effect = lambda f, c: Receipt(
            f.session_id, f.frame_id, c.operation, f.ready_ns + 1, False
        )
        session = Live(None, samples[0].frame.window, self.root, {})
        status = {"actions": []}
        with (
            patch("apps.zzz.live_v2.MenuRewards") as menus,
            patch("apps.zzz.live_v2.LEDGER", self.root / "ledger.json"),
        ):
            menus.return_value.signin.return_value = False
            session.drive(self.agent, status, stream, ctrl, Mock())
        ctrl.perform.assert_called_once()
        self.assertEqual(status["actions"][0]["result_frame"], 7)
        self.assertEqual(session.status["activity_reward_source"], "already_claimed")
        self.assertNotIn("pending", session.status)
