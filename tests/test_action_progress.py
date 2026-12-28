"""Closed-loop recovery checks. No camera, input helper or model call."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.agent_recovery import Delegation
from apps.state_watch import ActionProgress
from apps.nte.city import city_receipt
from apps.wuthering.menus import verified_task_points
from apps.wuthering.tacet_daily import Claim
from ext_intf import LaunchError


class Progress(TestCase):
    def test_frames_do_not_count_and_real_progress_breaks_loop(self):
        progress = ActionProgress()
        for _ in range(150):
            self.assertFalse(progress.stalled("A"))
        for i in range(8):
            progress.sent("claim", ("daily", i))
            self.assertFalse(progress.stalled(("daily", i + 1)))
        for _ in range(3):
            progress.sent("open", ("daily", 8))
        self.assertTrue(progress.stalled(("daily", 8)))
        self.assertFalse(progress.stalled(("daily", 9)))
        progress.clear()
        self.assertFalse(progress.stalled(("daily", 8)))

    def test_cycle_and_camera_drift(self):
        p = ActionProgress()
        for i in range(4):
            p.sent("back" if i % 2 else "open", "A" if i % 2 else "B")
        self.assertTrue(p.stalled("B"))
        self.assertFalse(p.stalled("C"))
        for move in ("field_fine_left", "field_right", "field_left"):
            p.sent(move, "CHEST")
        self.assertTrue(p.reversing("field_right"))
        self.assertFalse(p.reversing("field_walk"))
        p.sent("field_walk", "CHEST")
        self.assertFalse(p.reversing("field_right"))

    def test_city_receipt_reads_only_score_and_never_reclaims(self):
        scene = NS(pair=[NS(pixels=(70, "old")), NS(pixels=(70, "new"))])
        self.assertEqual(city_receipt(NS(s=scene), 0, lambda x: x), 70)
        scene.observe = Mock()
        scene.supervisor = True
        scene.gate = NS(last=NS(scene="CITY_POINTS"))
        scene.recover_stall = Mock()
        with self.assertRaises(LaunchError):
            city_receipt(NS(s=scene), 70, lambda x: x)
        self.assertEqual(scene.observe.call_count, 2)
        scene.recover_stall.assert_called_once()

    def test_overflow_requires_all_remaining_tiers(self):
        before = dict(
            ready_task="waveplate",
            task_ready=True,
            waveplate_task_remaining=0,
            bundled_task="echo",
            label="wu_tasks",
            scene="daily",
            claimed_tiers=1,
            activity=20,
            claimable=False,
        )
        after = dict(
            label="wu_tasks",
            scene="daily",
            claimed_tiers=1,
            activity=110,
            claimable=True,
            due=[2, 3, 4, 5],
        )
        self.assertTrue(verified_task_points(before, after))
        for change in (
            dict(due=[2]),
            dict(activity=111),
            dict(claimable=False),
            dict(claimed_tiers=2),
        ):
            self.assertFalse(verified_task_points(before, dict(after, **change)))

    def test_new_scroll_only_for_stacked_unpaid_navigation(self):
        from apps.ext_control import valid_command

        frame = NS(origin="WGC", input_ready=True, window=NS(game="wuthering"), pixels=Mock())
        for phase, stacked, pending, allowed in [
            ("C4.seek", True, False, True),
            ("C4.seek", False, False, False),
            ("C4.seek", True, True, False),
            ("B1.events", True, False, False),
        ]:
            d = Delegation(controller=Mock(), identity=(1,))
            c = dict(
                state=phase,
                expected=["CHEST"],
                observed="CHEST",
                detail=dict(stacked_reward=stacked),
            )
            d.offer_control(frame, c, pending, "exhausted")
            self.assertEqual(
                valid_command("wuthering", {"op": "wu_reward_down"}, c.get("control_intf")), allowed
            )
            if allowed:
                self.assertEqual(c["control_intf"], ["wu_reward_down"])

    def test_stalled_seek_hands_off_before_fourth_reversal(self):
        from apps.field_route import traverse
        import itertools

        p = NS(game="wuthering", monitor="primary")
        model = Mock(game=p.game, version="test")
        state = NS(
            pid=2, hwnd=3, process_started=4, is_foreground=True, window_mode="fullscreen_like"
        )
        calls = []
        gate = Mock()
        gate.attempted = False
        gate.interruption.observe.return_value = None
        gate.duration = 5
        gate.gate.result = dict(choice="recover", scene="IN_RANGE")
        supervisor = Mock(game=p.game)
        supervisor.window.return_value = gate
        stamps = itertools.count(1)

        def read():
            n = next(stamps)
            self.assertLess(n, 15)
            return NS(
                window=state,
                frame_id=n,
                session_id="s",
                pixels=None,
                input_ready=True,
                captured_ns=n * 250_000_000,
            )

        def decide(im, i):
            if gate.ask.called:
                return "IN_RANGE", None
            return "CHEST", ("field_right" if i % 2 else "field_left")

        def send(ctrl, cmd, scene):
            calls.append(scene)
            return NS(state="SENT", completed_ns=0, action="turn")

        def stub(name):
            return self.enterContext(patch("apps.field_route." + name))

        for key in (
            "InputController",
            "Command",
            "validate_after",
            "target_matches",
            "model_view",
            "emit",
            "time.sleep",
        ):
            stub(key)
        stub("FrameCapture").return_value.__enter__.return_value.read.side_effect = read
        stub("Trace").return_value.send.side_effect = send
        folder = Path(self.enterContext(TemporaryDirectory())) / "seek"
        result = traverse(
            p,
            (2, 3, 4),
            model,
            [("CHEST", None)] * 15,
            folder,
            decide=decide,
            supervisor=supervisor,
        )
        gate.ask.assert_called_once()
        self.assertEqual(gate.ask.call_args.kwargs["attempts"], 3)
        self.assertEqual(len(calls), 3)
        self.assertGreater(result.frame_id, gate.ask.call_args.args[0].frame_id)

    def test_normal_and_resumed_balance_limits(self):
        with patch("apps.wuthering.tacet_daily.vp.offer", return_value=123):
            c = Claim(Mock(), 120, 1)
            with self.assertRaises(LaunchError):
                c.decide(None, 1)
            c.regen_limit = 3
            self.assertEqual(c.decide(None, 1), ("SINGLE", (334, 339), 123))

    def test_souvenir_recovers_then_returns_to_la_without_payment(self):
        from apps.nte.battle import fight

        vision = Mock()
        vision.marker.side_effect = (
            [(100, 200)] * 2 + [(800, 200)] * 2 + [(100, 200)] * 2 + [(800, 200)] * 2
        )
        s = NS(
            vision=vision,
            supervisor=object(),
            pair=[NS(pixels=None)] * 2,
            submit=Mock(),
            observe=Mock(return_value="VICTORY"),
            recover_stall=Mock(return_value="LOOT"),
        )
        result = fight(
            s, "VICTORY", "雕塑展馆", "VI", resume=True, wait=lambda _: None, stop_at_souvenir=True
        )
        self.assertEqual(result, "LOOT")
        self.assertEqual([call.args[0] for call in s.submit.call_args_list], ["navigate"] * 3)
        s.recover_stall.assert_called_once_with(
            "VICTORY", ("VICTORY", "LOOT"), ["field_left", "field_right", "field_left"]
        )

    def test_zzz_known_menu_no_progress_calls_existing_recovery(self):
        from apps.recovery import Supervisor
        from apps.zzz.supervision import RouteWatch
        from tests.test_zzz_recovery import daily

        watch = RouteWatch(Supervisor("zzz", Mock()), daily())
        o = NS(scene="WORLD", facts={"counter": 10})
        loc = NS(node="daily.WORLD", status="hold")
        for _ in range(3):
            watch.sent("WORLD", "open_daily", o)
        self.assertEqual(watch.inspect(o, loc, 10), "exhausted")
        self.assertEqual(watch.window.watch.attempts, 3)

    def test_seek_resume_requires_navigation_only_before_interaction(self):
        from apps.wuthering.seek_resume import seek_folder, VERSION
        from apps.wuthering.strategy import FARM

        run = "0" * 32
        day = "2026-12-26"
        root = Path(self.enterContext(TemporaryDirectory()))
        base = root / run / "001-single" / "one"
        path = base / "seek" / "00"
        path.mkdir(parents=True)
        (base / "combat").mkdir()
        (base / "entry").mkdir()
        identity = (1, 2, 3)
        ref = dict(frame_id=8, session_id="frames")
        frame = dict(ref, pid=1, hwnd=2, captured_ns=111, source="WGC", is_foreground=True)
        last = dict(scene="CHEST")
        previous = dict(
            stage=FARM,
            verified=True,
            settled=True,
            balance_after=120,
            repeat_observation=dict(executed=True),
        )
        ev = dict(
            stage=FARM,
            action="challenge",
            entry="rechallenge",
            balance=120,
            cost=60,
            round_index=2,
            rounds_total=2,
            remaining_costs=[60],
            unit_cost=60,
            multiplier=1,
            waveplate_gap=60,
            checkpoints=[last],
        )
        r = dict(
            run_id=run,
            game="wuthering",
            version=VERSION,
            day=day,
            mode="production",
            launch_owner=identity,
            node="C4",
            stop="UNVERIFIED",
            disposition="hold",
            pending="challenge",
            selection=dict(stage=FARM, route_status="direct"),
            spent=120,
            budget=240,
            events=[previous, ev],
            failure=dict(
                ref,
                phase="seek",
                expected="CHEST",
                last_confirmed=last,
                captured_ns=111,
                trace="001-single/one/seek/00",
            ),
        )
        cmd = dict(ref, operation="field_right")
        ack = dict(ref, action="field_right", event="receipt", state="SENT")
        rows = [dict(event="frame", frame=frame), dict(event="decision", command=cmd), ack]

        def evidence(folder):
            return [dict(event="result", scene="CLEAR")] if folder.name == "cleared" else rows

        with patch("visual_processing.demonstration.events", side_effect=evidence):
            self.assertEqual(seek_folder(r, root, identity, day), base)
            self.assertIsNone(seek_folder(r, root, (1, 2, 4), day))
            self.assertIsNone(seek_folder(r, root, identity, "2026-12-27"))
            self.assertIsNone(seek_folder(dict(r, budget=140), root, identity, day))
            cmd["operation"] = ack["action"] = "field_interact"
            self.assertIsNone(seek_folder(r, root, identity, day))
            cmd["operation"] = ack["action"] = "field_right"
            (base / "resume").mkdir()
            self.assertIsNone(seek_folder(r, root, identity, day))
