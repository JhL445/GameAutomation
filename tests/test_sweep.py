"""Offline queue checks. Never create a live game manager."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.sweep import GAMES, run_queue


class QueueTest(TestCase):
    def setUp(self):
        self.stop = Event()
        self.events = []
        self.adapter = Mock()
        self.adapter.execute.return_value = ("done", "ok")
        self.adapter.released.return_value = True

    def test_selected_games_only_then_one_round_finish(self):
        games = ("nte", "wuthering", "genshin")
        log = []
        self.adapter.execute.side_effect = lambda game, update: log.append(game) or ("done", "ok")
        with TemporaryDirectory() as folder:
            rows = run_queue(
                self.adapter,
                self.stop,
                Mock(),
                games=games,
                folder=Path(folder),
                on_finish=lambda batch, rows: log.append(tuple(rows)),
            )
        self.assertEqual(log, [*games, games])
        self.assertEqual(tuple(rows), games)

    def test_rail_recording_and_strategy_are_independent(self):
        from scripts import daily_sweep as worker

        for options, wanted in (
            ({}, set()),
            ({"record": True}, {"--record"}),
            ({"terra": True}, {"--terra", "--record"}),
            ({"demo": Mock(), "record": True}, {"--record", "--demo-default"}),
        ):
            with (
                self.subTest(options=options),
                patch("apps.starrail.daily.main", return_value=0) as rail,
                patch("apps.starrail.monitor.load", return_value={}),
            ):
                worker.Live(self.stop, **options).rail(Mock())
                args = rail.call_args.args[0]
                self.assertEqual(set(args) & {"--record", "--terra", "--demo-default"}, wanted)
                self.assertLessEqual(args.count("--record"), 1)

    def test_queue_cli_can_request_rail_evidence_without_demo(self):
        from scripts import daily_sweep as worker

        with (
            patch("sys.argv", ["test", "--execute", "--record"]),
            patch.object(worker, "Thread"),
            patch.object(worker.windows, "launch_lock"),
            patch.object(worker, "run_queue") as run,
        ):
            worker.main()
            live = run.call_args.args[0]
            self.assertTrue(live.record)
            self.assertFalse(live.terra)
            self.assertIsNone(live.demo)

    def queue(self, **options):
        with TemporaryDirectory() as root:
            rows = run_queue(
                self.adapter,
                self.stop,
                lambda line: self.events.append(json.loads(line)),
                folder=Path(root),
                **options,
            )
            self.assertEqual(
                self.events[-1],
                json.loads((Path(root) / "latest.json").read_text(encoding="utf8")),
            )
            self.assertTrue(self.events[-1]["finished"])
            for event in self.events:
                self.assertLessEqual(
                    sum(x["status"] == "running" for x in event["games"].values()), 1
                )
            return rows

    def test_demo_presets_limit_inspection_actions_and_reports(self):
        from apps.sweep import DEMO_LINEUPS
        from scripts import daily_sweep as worker

        for key, args, expected in (
            ("trio", [], ("starrail", "zzz", "wuthering")),
            ("genshin", ["--lineup", "genshin"], ("genshin",)),
        ):
            with (
                self.subTest(lineup=key),
                patch("sys.argv", ["test", "--demo", *args]),
                patch.object(worker, "inspect") as inspect,
                patch("builtins.print"),
            ):
                worker.main()
                self.assertEqual(tuple(c.args[0] for c in inspect.call_args_list), expected)
                self.events.clear()
                self.adapter.reset_mock()
                self.assertEqual(tuple(self.queue(games=DEMO_LINEUPS[key])), expected)
                for action in (self.adapter.execute, self.adapter.released):
                    self.assertEqual(tuple(c.args[0] for c in action.call_args_list), expected)
                self.assertTrue(all(tuple(e["games"]) == expected for e in self.events))

    def test_invalid_lineup_fails_before_first_action(self):
        from scripts import daily_sweep as worker

        for games in ((), ("zzz", "zzz"), ("nte",)):
            with self.assertRaises(ValueError):
                self.queue(games=games)
        self.adapter.execute.assert_not_called()
        with (
            patch("sys.argv", ["test", "--lineup", "genshin"]),
            patch("sys.stderr"),
            self.assertRaises(SystemExit),
        ):
            worker.main()

    def test_genshin_update_blocks_before_launch(self):
        from scripts import daily_sweep as worker

        with (
            patch.object(worker, "load_profile"),
            patch("scripts.run_field.installed", return_value="new"),
            patch.object(worker, "Manager") as manager,
        ):
            with self.assertRaisesRegex(worker.LaunchError, "重新校准"):
                worker.Live(self.stop).execute("genshin", Mock())
            manager.assert_not_called()

    def test_order_and_partial_failure(self):
        self.adapter.execute.side_effect = [
            RuntimeError("login"),
            ("review", "no receipt"),
            ("skipped", "open"),
            ("done", "ok"),
        ]
        rows = self.queue()
        order = ["starrail", "zzz", "wuthering", "genshin"]
        self.assertEqual(list(rows), order)
        self.assertEqual(
            [(c[0], c.args[0]) for c in self.adapter.method_calls],
            [(method, g) for g in order for method in ("execute", "released")],
        )
        self.assertEqual(
            [r["status"] for r in rows.values()],
            ["failed", "review", "skipped", "done"],
        )

    def test_unknown_exit_stops(self):
        self.adapter.released.side_effect = OSError("unknown")
        rows = self.queue()
        self.assertEqual(rows["starrail"]["status"], "blocked")
        self.assertEqual(rows["zzz"]["status"], "cancelled")
        self.adapter.execute.assert_called_once()

    def test_stop_still_requires_release(self):
        def stop(game, update):
            update("stopping")
            self.stop.set()
            return "done", "ok"

        self.adapter.execute.side_effect = stop
        self.assertTrue(all(row["status"] == "cancelled" for row in self.queue().values()))
        self.adapter.released.assert_called_once_with("starrail")

    def test_no_input_on_preexisting_window(self):
        from scripts import daily_sweep as worker

        with (
            patch.object(worker, "inspect"),
            patch.object(worker, "Manager") as manager,
        ):
            manager.return_value.status.return_value = {"state": "ON_TARGET", "pid": 5}
            live = worker.Live(self.stop)
            for g in GAMES:
                self.assertEqual(live.execute(g, Mock())[0], "skipped")
                self.assertTrue(live.released(g))
            manager.return_value.launch.assert_not_called()
            manager.return_value.close.assert_not_called()

    def test_cleanup_on_error_and_pid_reuse(self):
        from scripts.daily_sweep import Live

        live = Live(self.stop)
        live.manager = m = Mock()
        path = Path("game.exe")
        m.launch.return_value = {
            "state": "ON_TARGET",
            "pid": 42,
            "hwnd": 1,
            "action": "launched",
        }
        m.status.return_value = {"pid": 42}
        with (
            patch("psutil.Process") as process,
            patch("scripts.daily_sweep.WindowManager") as wm,
        ):
            wm.return_value.get_info.return_value = SimpleNamespace(
                pid=42, hwnd=1, process_started=2
            )
            process.return_value.exe.return_value = str(path)
            process.return_value.create_time.side_effect = [2, 2, 2, 3]
            for _ in range(2):
                with (
                    self.assertRaises(ValueError),
                    live.owned(SimpleNamespace(executable=path), Mock()),
                ):
                    raise ValueError("review")
            m.close.assert_called_once_with(expected_pid=42)

    def test_farm_with_counters_does_not_assert_a_claim(self):
        from apps.field_routine import Routine, planned_action
        from scripts.field_daily import Offline, scenario

        for game in ("wuthering", "genshin"):
            ctx, rows = scenario(game, "normal")
            for row in rows[4:]:
                if row["ack"] not in ("open_daily", "challenge"):
                    break
                view = row["view"]
                for key in (
                    "task_ready",
                    "claimable",
                    "bonus_claimed",
                    "waveplate_task_remaining",
                    "claimed_tiers",
                ):
                    view[key] = None
            first = rows[4]["view"]
            self.assertNotEqual(planned_action(game, first, True), "challenge")
            self.assertEqual(planned_action(game, first, True, farm=True), "challenge")
            for updated in (
                {"claimable": True},
                {"pending": True},
                {"task_ready": True},
                {"complete": True},
                {"resin_progress": None, "activity": None},
                {"network_error": True},
            ):
                self.assertNotEqual(
                    planned_action(game, first | updated, True, farm=True), "challenge"
                )
            report = Routine(ctx, "simulation", farm=True).run(Offline(game, rows))
            self.assertEqual(report["spent"], 120 if game == "genshin" else 80)
            self.assertFalse(report["daily"])
            self.assertFalse(report["pending"])
            self.assertEqual(
                report["stop"],
                "inspect_commissions" if game == "genshin" else "no_progress",
            )

    def test_independent_zzz_ledger(self):
        from apps.zzz import daily

        with TemporaryDirectory() as folder, patch.object(daily, "STATE", Path(folder)):
            daily.save({"sweep_day": "2026-12-15", "farm_pending": True})
            daily.save({"state": "COMPLETE"})
            self.assertTrue(json.loads((Path(folder) / "sweep.json").read_text())["farm_pending"])

    def test_travel_requires_two_frames_and_waits_out_animation(self):
        from apps import sweep_routes as bridge

        profile = SimpleNamespace(game="genshin", monitor="secondary")
        window = SimpleNamespace(
            pid=2,
            hwnd=4,
            process_started=5,
            game="genshin",
            client_size=(1920, 1080),
            monitor="DISPLAY2",
            client_rect=(-1920, 600, 0, 1680),
            display_layout=(("DISPLAY2", False, (-1920, 600, 0, 1680)),),
            window_mode="fullscreen_like",
            is_foreground=True,
        )

        def frame(i, name):
            return SimpleNamespace(
                window=window,
                origin="WGC",
                session_id="test",
                frame_id=i,
                captured_ns=i * 300_000_000,
                pixels=name,
                input_ready=True,
            )

        with (
            patch.object(bridge, "FrameCapture") as camera,
            patch.object(bridge, "InputController") as ctrl,
            patch.object(bridge, "validate_after"),
        ):
            cam = camera.return_value.__enter__.return_value
            send = ctrl.return_value.__enter__.return_value.perform
            send.return_value.completed_ns = 1_200_000_000
            cam.read.side_effect = [
                frame(i, name)
                for i, name in enumerate(
                    (
                        "genshin",
                        None,
                        "genshin",
                        "genshin",
                        "WORLD",
                        "WORLD",
                        "genshin",
                        "WORLD",
                        "WORLD",
                    ),
                    1,
                )
            ]
            bridge.travel(profile, (2, 4, 5), lambda im: im, ("genshin", "WORLD"), Mock())
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0].frame_id, 4)
            self.assertEqual(cam.read.call_count, 9)
