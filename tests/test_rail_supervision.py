"""Synthetic clocks & controllers only. No live window, desktop queue or real account."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4
import numpy as np

from apps.starrail import daily
from apps.starrail.live import run_task
from apps.starrail.supervision import SupplyCheck, recovery_options, alternate_world
from apps.terra import Terra, submit
from ext_intf import LaunchError
from scripts.terra_events import receive
from tests.test_daily_automation import route
from tests.test_local_agent import obs


def scene(name, **facts):
    if name == "WORLD":
        facts.setdefault("world_hud", True)
    if name == "ENTRY":
        return obs(name, facts, "enter")
    if name == "TRAIN_SUPPLY":
        card = obs(name, {"supply_days": 30}, "supply_today")
        card.elements[0]["label"] = "点击领取今日补给"
        return card
    if name == "REWARDS":
        return obs(name, facts, "dismiss")
    if name == "UNKNOWN":
        o = obs(name, facts)
        o.issues = ["insufficient_anchors"]
        return o
    return obs(name, facts)


def tick(o, i):
    o.frame = replace(o.frame, frame_id=i, captured_ns=time.perf_counter_ns() + i * 500_000_000)
    return o


class Admission(TestCase):
    def test_relogin_start_entry_requires_independent_anchors(self):
        from visual_processing.games.starrail import _resumed_entry
        from visual_processing.visual import TextLine

        reader = Mock()
        reader.lines = AsyncMock(return_value=[TextLine("开始游戏", (875, 815, 1064, 860))])
        reader.text = AsyncMock(
            side_effect=lambda name, *args, **kwargs: {
                "resumed_settings": "设置",
                "resumed_server": "星穹列车",
            }.get(name, "")
        )
        self.assertEqual(len(asyncio.run(_resumed_entry(reader))), 1)
        reader.text = AsyncMock(
            side_effect=lambda name, *args, **kwargs: {
                "resumed_settings": "设置",
                "resumed_server": "未知",
            }.get(name, "")
        )
        self.assertEqual(asyncio.run(_resumed_entry(reader)), [])

    def test_sent_honor_recovery_requires_receipt_and_matching_gain(self):
        from apps.starrail.daily import sent_honor_result

        instance = dict(pid=42, started=12)
        old = dict(
            tab="任务",
            level=63,
            xp=dict(current=300, target=800),
            weekly_xp=dict(current=5700, target=8000),
            claim_active=True,
            claim_all=True,
            missions_badge=True,
        )
        new = dict(
            tab="任务",
            level=63,
            xp=dict(current=650, target=800),
            weekly_xp=dict(current=6050, target=8000),
            claim_active=False,
            claim_all=False,
            missions_badge=False,
        )
        receipt = dict(
            frame_id=8, session_id="s", completed_ns=150, state="SENT", action="reviewed_click"
        )
        saved = dict(
            status="REVIEW",
            pending_action="CLAIM_HONOR",
            last_receipt=receipt,
            missions=old,
            daily=dict(
                activity=dict(current=500, track_end=500),
                milestones_claimed=[100, 200, 300, 400, 500],
                milestones_claimable=[],
            ),
            rewards=dict(pending="claim_battle_pass"),
            blocked_input_recheck=dict(state="not_sent"),
        )
        log = [
            dict(instance=instance),
            dict(
                intent="CLAIM_HONOR",
                scene="NAMELESS_HONOR",
                facts=old,
                frame=8,
                sample="visual/before",
            ),
            dict(receipt=receipt),
            dict(
                intent="REVIEW", scene="NAMELESS_HONOR", facts=new, frame=9, sample="visual/after"
            ),
        ]

        def load(path):
            after = "after" in str(path)
            return dict(
                source=dict(
                    pid=42,
                    process_started=12,
                    hwnd=22,
                    frame_id=9 if after else 8,
                    session_id="s",
                    ready_ns=100,
                    captured_ns=200 if after else 90,
                ),
                trace=dict(sha256="a" * 64),
            ), Mock()

        with (
            TemporaryDirectory() as folder,
            patch.object(daily, "TRACE_ROOT", Path(folder) / "visual"),
            patch("visual_processing.trace.load_sample", side_effect=load),
        ):
            self.assertEqual(sent_honor_result(saved, log, instance, 22)["gain"], 350)
            receipt["state"] = "UNKNOWN"
            with self.assertRaises(ValueError):
                sent_honor_result(saved, log, instance, 22)

    def test_server_disconnection_is_network_error_not_generic_modal(self):
        from visual_processing.games.starrail_guide import interruption

        reader = Mock()
        reader.result = SimpleNamespace(scene="UNKNOWN", facts={}, issues=[], elements=[])

        async def text(name, rect, **kwargs):
            return {
                "notice": "提示",
                "notice_detail": "与服务器断开连接,请重新登录",
                "disconnect_ack": "确认",
            }.get(name, "")

        reader.text = AsyncMock(side_effect=text)
        self.assertTrue(asyncio.run(interruption(reader)))
        self.assertEqual(reader.result.scene, "NETWORK_ERROR")
        self.assertIs(reader.result.facts["network_verified"], True)
        self.assertEqual(reader.result.elements[0]["id"], "network_ack")

    def test_blocked_honor_fresh_pair_rejects_changed_xp(self):
        async def run_case(changed):
            task = route()
            task.phase = "missions"
            base = dict(
                tab="任务",
                level=63,
                xp={"current": 300, "target": 800},
                weekly_xp={"current": 5700, "target": 8000},
                claim_all=True,
                claim_active=True,
                missions_badge=True,
            )
            task.snapshot.update(
                pending_action="CLAIM_HONOR",
                rewards=dict(pending="claim_battle_pass", review=["pending_reward"]),
            )
            task.blocked_honor = dict(
                hwnd=22, captured_ns=10, facts=base, sample="old", sha256="a" * 64
            )
            window = SimpleNamespace(pid=42, hwnd=22, monitor="DISPLAY1", is_foreground=True)
            frames = [
                SimpleNamespace(
                    window=window,
                    origin="WGC",
                    input_ready=True,
                    session_id="new",
                    frame_id=i,
                    captured_ns=100 + i,
                )
                for i in range(3)
            ]
            camera, control = Mock(), Mock()
            camera.capture.side_effect = frames
            cm, ct = Mock(), Mock()
            cm.__enter__ = Mock(return_value=camera)
            cm.__exit__ = Mock(return_value=False)
            ct.__enter__ = Mock(return_value=control)
            ct.__exit__ = Mock(return_value=False)
            other = dict(base, xp={"current": 650, "target": 800}) if changed else dict(base)
            processor = Mock()
            processor.process = AsyncMock(
                side_effect=[
                    SimpleNamespace(
                        scene="NAMELESS_HONOR", status="ok", facts=base, frame=frames[1], issues=[]
                    ),
                    SimpleNamespace(
                        scene="NAMELESS_HONOR", status="ok", facts=other, frame=frames[2], issues=[]
                    ),
                ]
            )
            args = SimpleNamespace(record=False, allow_elevation=False, resume_battle="log")
            profile = SimpleNamespace(monitor="DISPLAY1", executable=Path("game.exe"))
            with (
                patch.object(daily, "VisualInterface", return_value=cm),
                patch.object(daily, "InputController", return_value=ct),
                patch.object(daily, "identity", return_value={"pid": 42}),
                patch.object(daily, "run_task", new=AsyncMock(return_value="done")) as runner,
                patch.object(daily, "publish"),
            ):
                if changed:
                    with self.assertRaises(LaunchError):
                        await daily.execute(
                            profile, task, processor, {"pid": 42}, args, lambda: None
                        )
                    self.assertEqual(task.snapshot["rewards"]["pending"], "claim_battle_pass")
                    runner.assert_not_called()
                else:
                    await daily.execute(profile, task, processor, {"pid": 42}, args, lambda: None)
                    self.assertIsNone(task.snapshot["rewards"]["pending"])
                    self.assertEqual(task.snapshot["blocked_input_recheck"]["state"], "not_sent")
                control.perform.assert_not_called()

        asyncio.run(run_case(False))
        asyncio.run(run_case(True))

    def test_daily_card_uses_padded_progress_only_when_readable(self):
        from visual_processing.games.starrail_daily import _card
        from visual_processing.visual import TextLine

        reader = Mock()
        reader.result = SimpleNamespace(issues=[])

        async def text(name, rect, **kwargs):
            return {
                "tasks.0.progress_padded": "进度120/120",
                "tasks.0.title": "累计消耗120点开拓力",
                "tasks.0.reward": "+200",
            }.get(name, "")

        reader.text = AsyncMock(side_effect=text)
        reader.lines = AsyncMock(return_value=[TextLine("领取", (1, 2, 3, 4))])
        card = asyncio.run(_card(reader, 0, 277, 567))
        self.assertEqual(card["progress"], dict(current=120, target=120))
        self.assertEqual(card["button"], "领取")
        self.assertFalse(reader.result.issues)

    def test_blocked_honor_requires_presend_code_and_unanswered_journal(self):
        from apps.starrail.daily import blocked_honor_result

        instance = dict(pid=42, started=12)
        source = dict(
            pid=42, process_started=12, hwnd=22, session_id="s", frame_id=8, captured_ns=200
        )
        facts = dict(tab="任务", claim_all=True)
        saved = dict(
            status="STOPPED",
            worker_started=time.time() + 100,
            events=[dict(code="POINT_BLOCKED")],
            pending_action="CLAIM_HONOR",
            rewards=dict(pending="claim_battle_pass"),
            missions=facts,
            resume_only=True,
            battles=[dict(drops_status="unknown")],
            last_receipt=dict(session_id="s", frame_id=7, state="SENT", completed_ns=100),
        )
        saved["events"][0]["last_receipt"] = saved["last_receipt"]
        log = [
            dict(instance=instance),
            dict(
                intent="CLAIM_HONOR",
                scene="NAMELESS_HONOR",
                phase="missions",
                facts=facts,
                sample="visual/frame",
                frame=8,
            ),
        ]
        sample = dict(source=source, trace=dict(sha256="a" * 64))
        with (
            TemporaryDirectory() as folder,
            patch.object(daily, "TRACE_ROOT", Path(folder) / "visual"),
            patch("visual_processing.trace.load_sample", return_value=(sample, Mock())),
        ):
            self.assertEqual(blocked_honor_result(saved, log, instance, 22)["hwnd"], 22)
            saved["events"][-1]["code"] = "INPUT_UNCERTAIN"
            with self.assertRaises(ValueError):
                blocked_honor_result(saved, log, instance, 22)
            saved["events"][-1]["code"] = "POINT_BLOCKED"
            with self.assertRaises(ValueError):
                blocked_honor_result(saved, log + [dict(receipt={})], instance, 22)

    def test_historical_result_requires_same_instance_later_frame_and_spend(self):
        from apps.starrail.daily import historical_result

        instance = dict(pid=42, started=12)
        battle = dict(
            before=dict(current=300, cap=300, reserve=193),
            payment={"开拓力": 120},
            cost=120,
            runs=3,
        )
        source = dict(
            pid=42, process_started=12, hwnd=22, session_id="session", frame_id=8, captured_ns=200
        )
        sample = dict(source=source, trace=dict(sha256="a" * 64))
        log = [
            dict(receipt=dict(session_id="session", completed_ns=100)),
            dict(intent="TIMEOUT", scene="BATTLE_RESULT", sample="visual/frame", frame=8),
        ]
        processor = Mock()
        processor.process = AsyncMock(
            return_value=SimpleNamespace(
                scene="BATTLE_RESULT",
                facts={
                    "success": True,
                    "runs": 3,
                    "power": dict(current=180, cap=300, reserve=193),
                },
            )
        )
        with (
            TemporaryDirectory() as folder,
            patch.object(daily, "TRACE_ROOT", Path(folder) / "visual"),
            patch("visual_processing.trace.load_sample", return_value=(sample, Mock())),
        ):
            result = historical_result(log, instance, 22, processor, battle)
            self.assertEqual(result["runs"], 3)
            source["captured_ns"] = 99
            with self.assertRaises(ValueError):
                historical_result(log, instance, 22, processor, battle)
            source["captured_ns"] = 200
            processor.process.return_value.facts["power"]["current"] = 200
            with self.assertRaises(ValueError):
                historical_result(log, instance, 22, processor, battle)

    def test_exited_reconciliation_requires_matching_fresh_pair(self):
        async def run_case(conflict=False):
            task = route()
            task.strategy.update(stage="测试关卡", difficulty="VI")
            task.snapshot.update(
                pending_battle=dict(stage="测试关卡", runs=3),
                pending_action="START_BATTLE",
                resume_only=True,
            )
            task.historical_settlement = dict(
                after=dict(current=180), runs=3, hwnd=22, captured_ns=10
            )
            window = SimpleNamespace(pid=42, hwnd=22, monitor="DISPLAY1", is_foreground=True)
            frames = [
                SimpleNamespace(
                    window=window,
                    origin="WGC",
                    input_ready=True,
                    session_id="new",
                    frame_id=i,
                    captured_ns=100 + i,
                )
                for i in range(3)
            ]
            camera, control = Mock(), Mock()
            camera.capture.side_effect = frames
            camera_context, control_context = Mock(), Mock()
            camera_context.__enter__ = Mock(return_value=camera)
            camera_context.__exit__ = Mock(return_value=False)
            control_context.__enter__ = Mock(return_value=control)
            control_context.__exit__ = Mock(return_value=False)
            observations = [
                SimpleNamespace(
                    scene="STAGE", facts=dict(stage="测试关卡", difficulty="VI"), frame=f, issues=[]
                )
                for f in frames[1:]
            ]
            if conflict:
                observations[-1].facts["stage"] = "其他关卡"
            processor = Mock()
            processor.process = AsyncMock(side_effect=observations)
            args = SimpleNamespace(record=False, allow_elevation=False, resume_battle="log")
            profile = SimpleNamespace(monitor="DISPLAY1", executable=Path("game.exe"))
            with (
                patch.object(daily, "VisualInterface", return_value=camera_context),
                patch.object(daily, "InputController", return_value=control_context),
                patch.object(daily, "identity", return_value={"pid": 42}),
                patch.object(daily, "run_task", new=AsyncMock(return_value="done")) as runner,
                patch.object(daily, "publish"),
            ):
                if conflict:
                    with self.assertRaises(LaunchError):
                        await daily.execute(
                            profile, task, processor, {"pid": 42}, args, lambda: None
                        )
                    self.assertIn("pending_battle", task.snapshot)
                    runner.assert_not_called()
                else:
                    await daily.execute(profile, task, processor, {"pid": 42}, args, lambda: None)
                    self.assertEqual(task.phase, "exited")
                    self.assertEqual(task.snapshot["unresolved_drops"]["status"], "unknown")
                    self.assertTrue(task.snapshot["resume_only"])
                    self.assertEqual(task.snapshot["battles"][0]["runs"], 3)
                control.perform.assert_not_called()

        asyncio.run(run_case())
        asyncio.run(run_case(True))

    def test_partial_scrollbar_needs_first_gold_card_for_shifted_grid(self):
        from visual_processing.games.starrail_battle import _drops

        def run(has_gold):
            pixels = np.zeros((1080, 1920, 4), dtype=np.uint8)
            pixels[391:403, 1382:1387, :3] = 200
            if has_gold:
                pixels[396 + 73 : 396 + 81, 550:556, 2] = 150
                pixels[396 + 103 : 396 + 106, 547:652, 2] = 150
            result = SimpleNamespace(
                frame=SimpleNamespace(pixels=pixels), issues=[], facts={}, elements=[]
            )
            _drops(SimpleNamespace(result=result, note=Mock()), 47)
            return result

        accepted, rejected = run(True), run(False)
        self.assertEqual(accepted.facts["gold_drops"], 1)
        self.assertEqual(accepted.elements[0]["box_client"][1], 396)
        self.assertIn("incomplete_drop_grid", rejected.issues)

    def test_execute_preserves_distinct_signin_and_supervision_callbacks(self):
        task = route()
        window = SimpleNamespace(pid=42, monitor="DISPLAY1")
        frame = SimpleNamespace(window=window)
        camera, control = Mock(), Mock()
        camera.capture.return_value = frame
        camera_context, control_context = Mock(), Mock()
        camera_context.__enter__ = Mock(return_value=camera)
        camera_context.__exit__ = Mock(return_value=False)
        control_context.__enter__ = Mock(return_value=control)
        control_context.__exit__ = Mock(return_value=False)
        menu_callbacks = []

        def menu_factory(*args, **kwargs):
            menu_callbacks.append(args[5])
            return Mock()

        async def run(*args, **kwargs):
            kwargs["checkpoint"]("CHECK_SUPPLY", None, {})
            menu_callbacks[0]()
            return "done"

        profile = SimpleNamespace(monitor="DISPLAY1", executable=Path("game.exe"))
        args = SimpleNamespace(record=False, allow_elevation=False, resume_battle=None)
        with (
            patch.object(daily, "VisualInterface", return_value=camera_context),
            patch.object(daily, "InputController", return_value=control_context),
            patch.object(daily, "identity", return_value={"pid": 42}),
            patch.object(daily, "MenuRewards", side_effect=menu_factory),
            patch.object(daily, "run_task", side_effect=run),
            patch.object(daily, "publish") as publish,
            patch("version_manager.starrail.installed", return_value="test"),
        ):
            result = asyncio.run(
                daily.execute(profile, task, Mock(), {"pid": 42}, args, lambda: None)
            )
        self.assertEqual(result, "done")
        self.assertEqual(
            [call.args[2] for call in publish.call_args_list], ["CHECK_SUPPLY", "CHECK_SIGNIN"]
        )

    def drive(
        self,
        seq,
        steps=1,
        *,
        phase="entry",
        reply=None,
        owned=False,
        perform=None,
        setup=None,
        **kw,
    ):
        self.task, self.ctrl, self.events = route(), Mock(), []
        if perform:
            self.ctrl.perform.side_effect = perform
        self.task.phase = phase
        if setup:
            setup(self.task)
        source = iter(enumerate(seq, 1))
        cam, vp = Mock(), Mock()

        def grab(**kwargs):
            i, item = next(source)
            self.o = tick(scene(item) if isinstance(item, str) else item, i)
            return self.o.frame

        cam.capture.side_effect = grab
        vp.process = AsyncMock(side_effect=lambda _: self.o)
        self.advisor = None
        if reply:
            self.advisor = Mock()
            if isinstance(reply, list):
                self.advisor.review.side_effect = reply
            else:
                self.advisor.review.return_value = (
                    None
                    if reply == "timeout"
                    else dict(choice=reply[0], scene=reply[1], reason="test")
                )

        def checkpoint(kind, o, info):
            self.events.append(kind)

        with patch("apps.starrail.live.validate_after"):
            return asyncio.run(
                run_task(
                    self.task,
                    cam,
                    vp,
                    self.ctrl,
                    max_steps=steps,
                    waits=daily.WAITS,
                    checkpoint=checkpoint,
                    advisor=self.advisor,
                    owned=owned,
                    **kw,
                )
            )

    def test_world_needs_continuity_even_before_signin(self):
        menu = Mock(return_value=False)
        self.drive(["WORLD"] * 10 + ["UNKNOWN"] + ["WORLD"] * 12, intercept=menu)
        self.assertEqual(self.task.snapshot["supply_check"]["frames"], 11)
        self.assertEqual(menu.call_args_list[0].args[0].frame_id, 22)
        self.assertEqual(self.ctrl.perform.call_args.args[0].frame_id, 23)
        self.assertEqual(self.events, ["CHECK_SUPPLY", "SUPPLY_CHECKED"])
        self.assertNotIn("supply", self.task.snapshot)

    def test_visible_map_transitions_before_supply_confirmation(self):
        t, gate = route(), SupplyCheck()
        _, can_act = gate.observe(t, tick(scene("WORLD"), 1), Mock())
        self.assertEqual(t.phase, "world")
        self.assertFalse(can_act)
        self.assertFalse(gate.passed)
        self.assertEqual(gate.check(tick(scene("TRAIN_SUPPLY"), 2)), "card")

    def test_repeated_entry_waits_for_fresh_pair_after_receipt(self):
        def entry():
            o = scene("ENTRY")
            o.elements[0]["label"] = "点击进入"
            return o

        def sent(f, cmd):
            return Mock(state="SENT", completed_ns=f.captured_ns, action="reviewed_click")

        self.drive([entry() for _ in range(9)], 2, perform=sent)
        self.assertEqual(self.events.count("ENTRY_RETRY"), 1)
        self.assertEqual([a.args[0].frame_id for a in self.ctrl.perform.call_args_list], [2, 9])

    def test_rejoin_needs_fresh_local_hud(self):
        advice = dict(choice="rejoin", scene="WORLD")
        unknown = scene("UNKNOWN")
        self.assertIs(alternate_world(unknown, advice), unknown)
        self.assertEqual(
            alternate_world(scene("UNKNOWN", world_hint="four_hud_icons"), advice).scene, "WORLD"
        )

    def test_discontinuity_session_missing_id_and_large_gap_reset(self):
        gate = SupplyCheck()
        for i in range(1, 11):
            self.assertEqual(gate.check(tick(scene("WORLD"), i)), "checking")
        for i, session in [(12, "run"), (13, "other")]:
            o = tick(scene("WORLD"), i)
            o.frame = replace(o.frame, session_id=session)
            self.assertEqual(gate.check(o), "checking")
            self.assertEqual(gate.frames.count, 1)
        delayed = tick(scene("WORLD"), 14)
        delayed.frame = replace(
            delayed.frame, session_id="other", captured_ns=delayed.frame.captured_ns + 6_000_000_000
        )
        self.assertEqual(gate.check(delayed), "checking")
        self.assertEqual(gate.frames.count, 1)

    def test_late_card_preempts_world_then_verified_reward(self):
        self.drive(
            ["ENTRY"] * 2
            + ["LOADING"] * 3
            + ["WORLD"] * 9
            + ["TRAIN_SUPPLY"] * 2
            + ["REWARDS"] * 2
            + ["WORLD"] * 2,
            4,
        )
        self.assertEqual(
            [a.args[0].frame_id for a in self.ctrl.perform.call_args_list], [2, 16, 18, 20]
        )
        self.assertEqual(
            self.task.snapshot["supply"], {"days": 30, "status": "reward_shown", "returned": True}
        )
        self.assertFalse(self.task.pending)
        self.assertEqual(self.events.count("BOUNDARY"), 6)

    def test_no_double_claim_or_payment_on_ambiguous_evidence(self):
        t = route()
        card = scene("TRAIN_SUPPLY")
        self.assertEqual(t.step(card).intent, "CLAIM_SUPPLY")
        self.assertEqual(t.step(card).intent, "REVIEW")
        self.assertEqual(recovery_options(t, "CLAIM_SUPPLY", owned=True), ["hold", "escalate"])
        for status in ("0", 0, True, 1000):
            c = scene("TRAIN_SUPPLY")
            c.facts["supply_days"] = status
            self.assertIsNone(route().step(c).command)
        c = scene("TRAIN_SUPPLY")
        c.elements[0]["label"] = "续费"
        self.assertIsNone(route().step(c).command)

    def test_return_without_rewards_does_not_prove_claim(self):
        self.drive(["TRAIN_SUPPLY"] * 2 + ["WORLD"] * 12, 2)
        self.assertEqual(self.task.snapshot["supply"]["status"], "unverified")

    def test_unknown_three_periods_then_alternate_evidence(self):
        hints = [scene("UNKNOWN", world_hint="four_hud_icons") for i in range(12)]
        self.drive(["UNKNOWN"] * 17 + hints, reply=("advance", "WORLD"))
        self.assertEqual(self.advisor.review.call_args.args[2:5], ("unknown", 3, 3))
        self.assertEqual(self.events.count("ALTERNATE_HUD"), 1)
        self.assertEqual(self.ctrl.perform.call_count, 1)
        self.assertEqual(self.ctrl.perform.call_args.args[0].frame_id, 29)
        self.assertEqual(hints[0].scene, "UNKNOWN")

    def test_terra_alone_cannot_prove_world(self):
        hint = scene("UNKNOWN")
        self.assertIs(alternate_world(hint, {"choice": "advance", "scene": "WORLD"}), hint)
        with self.assertRaises(LaunchError):
            self.drive(["UNKNOWN"] * 34, reply=("advance", "WORLD"))
        self.ctrl.perform.assert_not_called()
        self.advisor.review.assert_called_once()

    def test_wrong_state_is_not_a_reason_to_click_login(self):
        self.drive(["ENTRY"] * 3, phase="daily", reply=("escalate", "ENTRY"))
        self.assertEqual(self.advisor.review.call_args.args[2:5], ("conflict", 3, 3))
        self.assertEqual(self.task.snapshot["disposition"], "escalate")
        self.ctrl.perform.assert_not_called()

    def test_relocate_requires_a_new_entry_pair(self):
        self.drive(["ENTRY"] * 5, phase="daily", reply=("relocate", "ENTRY"))
        self.assertEqual(self.ctrl.perform.call_args.args[0].frame_id, 5)
        self.assertEqual(self.task.phase, "world")

    def test_restart_only_for_dedicated_window(self):
        stop = self.drive(["UNKNOWN"] * 17, reply=("restart", "UNKNOWN"), owned=True)
        self.assertEqual(stop.intent, "RESTART_REQUESTED")
        with self.assertRaises(LaunchError):
            self.drive(["UNKNOWN"] * 17, reply=("restart", "UNKNOWN"))
        self.ctrl.perform.assert_not_called()
        self.assertEqual(self.task.snapshot["disposition"], "hold")

    def test_fight_and_loading_are_not_unknown_failures(self):
        self.drive(["LOADING"] * 25 + ["WORLD"] * 12, reply=("hold", "UNKNOWN"))
        self.advisor.review.assert_not_called()

    def test_train_backdrop_read_only_in_login_phase(self):
        from apps.starrail.supervision import transition_hint

        frames = [scene("UNKNOWN", transition_hint="loading_backdrop") for _ in range(22)]
        self.drive(frames + ["WORLD"] * 12, reply=("hold", "UNKNOWN"))
        self.advisor.review.assert_not_called()
        self.assertEqual([c.args[0].frame_id for c in self.ctrl.perform.call_args_list], [34])
        self.assertFalse(transition_hint(frames[0], "daily"))
        frames[0].issues.append("unverified_modal")
        self.assertFalse(transition_hint(frames[0], "entry"))
        self.assertFalse(transition_hint(self.disconnected(), "entry"))

    def test_terra_wait_does_not_resend(self):
        self.drive(["UNKNOWN"] * 17 + ["WORLD"] * 12, reply=("wait", "UNKNOWN"))
        self.advisor.review.assert_called_once()
        self.assertEqual(self.ctrl.perform.call_count, 1)
        self.assertEqual(self.ctrl.perform.call_args.args[0].frame_id, 29)

    def test_loading_wait_outlasts_a_second_unknown_streak(self):
        self.drive(["UNKNOWN"] * 36 + ["WORLD"] * 12, reply=("wait", "LOADING"))
        self.advisor.review.assert_called_once()
        self.assertEqual(self.ctrl.perform.call_count, 1)
        self.assertEqual(self.ctrl.perform.call_args.args[0].frame_id, 48)

    @staticmethod
    def disconnected():
        item = obs("NETWORK_ERROR", dict(network_verified=True, reauth_prompt=True), "network_ack")
        item.elements[0]["label"] = "确认"
        return item

    def test_external_relogin_waits_for_new_pair_and_returns_to_the_guide(self):
        def sent(frame, command):
            return SimpleNamespace(
                action="reviewed_click", state="SENT", completed_ns=frame.captured_ns
            )

        self.drive(
            [self.disconnected() for _ in range(4)] + ["WORLD"] * 12,
            steps=2,
            phase="daily",
            reply=("reconnect", "NETWORK_ERROR"),
            perform=sent,
            setup=lambda task: task.snapshot.update(local_relogin=True),
        )
        self.advisor.review.assert_called_once()
        control = self.advisor.review.call_args.kwargs["control"]
        self.assertEqual(control["incident"], "connection")
        self.assertIn("reconnect", control["allowed"])
        self.assertEqual([c.args[0].frame_id for c in self.ctrl.perform.call_args_list], [4, 16])
        self.assertEqual(self.ctrl.perform.call_args.args[1].operation, "f4")
        (issue,) = self.task.snapshot["incidents"]
        self.assertEqual(issue["frame"]["frame_id"], 2)
        self.assertEqual(issue["external"], "reconnect")
        self.assertEqual(issue["status"], "recovered")
        self.assertTrue(self.task.snapshot["external_relogin"])

    def test_network_failure_during_unsettled_payment_must_not_relogin(self):
        self.drive(
            [self.disconnected(), self.disconnected()],
            phase="battle",
            owned=True,
            setup=lambda task: task.snapshot.update(pending_battle={"cost": 40}),
            reply=("escalate", "NETWORK_ERROR"),
        )
        self.assertEqual(
            self.advisor.review.call_args.kwargs["control"]["allowed"], ["hold", "escalate"]
        )
        self.ctrl.perform.assert_not_called()
        self.assertEqual(self.task.snapshot["pending_battle"], {"cost": 40})

    def test_previously_blocked_honor_click_only_allows_verified_relogin(self):
        def setup(task):
            task.blocked_honor = dict(sha256="a" * 64)
            task.snapshot.update(
                resume_only=True,
                rewards=dict(pending="claim_battle_pass"),
                blocked_input_recheck=dict(
                    code="POINT_BLOCKED", state="awaiting_honor", source_sha256="a" * 64
                ),
            )

        self.drive([self.disconnected(), self.disconnected()], phase="network_relogin", setup=setup)
        self.assertEqual(self.ctrl.perform.call_count, 1)
        self.assertEqual(self.task.snapshot["rewards"]["pending"], "claim_battle_pass")
        self.assertEqual(self.task.phase, "entry")
        from apps.starrail.supervision import blocked_relogin

        self.task.phase = "network_relogin"
        self.task.snapshot["blocked_input_recheck"]["source_sha256"] = "b" * 64
        self.assertFalse(blocked_relogin(self.task, self.disconnected(), None))

    def test_loading_wait_can_be_interrupted_by_a_new_network_fault(self):
        step = self.drive(
            ["UNKNOWN"] * 17 + [self.disconnected(), self.disconnected()],
            owned=True,
            setup=lambda task: task.snapshot.update(local_relogin=True),
            reply=[
                dict(choice="wait", scene="LOADING", reason="loading"),
                dict(choice="restart", scene="NETWORK_ERROR", reason="network"),
            ],
        )
        self.assertEqual(step.intent, "RESTART_REQUESTED")
        self.assertEqual(
            [r.args[2] for r in self.advisor.review.call_args_list], ["unknown", "network"]
        )
        self.ctrl.perform.assert_not_called()

    def test_reconnection_visible_in_monitor_and_daily_history(self):
        from apps.starrail import monitor, planning

        self.drive(["UNKNOWN"] * 17 + ["WORLD"] * 12, reply=("wait", "LOADING"))
        s = self.task.snapshot
        s["run_id"] = "network-test"
        with TemporaryDirectory() as folder:
            root = Path(folder)
            monitor.publish(s, "RUNNING", "OPEN_GUIDE", root)
            current = monitor.load(root / "run.json")
            self.assertIn("已恢复 1", monitor.progress_text(current))
            day = monitor.load(root / "history.json")[s["game_day"]]
            for lines in (
                monitor.daily_lines(monitor.load(root / "daily.json")),
                planning.history_lines(day),
            ):
                log = next(t for t in lines if t.startswith("异常"))
                for key in ("加载未确认", "/17", "Ext Agent wait", "已恢复", "/29"):
                    self.assertIn(key, log)

    def test_network_timeout_retains_evidence_without_input(self):
        with self.assertRaises(LaunchError):
            self.drive(
                [self.disconnected(), self.disconnected()],
                phase="daily",
                setup=lambda task: task.snapshot.update(local_relogin=True),
                reply="timeout",
            )
        self.ctrl.perform.assert_not_called()
        self.assertEqual(self.task.snapshot["incidents"][0]["external"], "hold")
        from apps.starrail.incidents import lines

        self.assertIn("未返回有效答复", next(lines(self.task.snapshot)))

    def test_network_reply_cannot_trigger_a_different_dialog(self):
        other = obs("NETWORK_ERROR", {"network_verified": True})
        with self.assertRaises(LaunchError):
            self.drive(
                [self.disconnected(), self.disconnected(), other, other],
                setup=lambda task: task.snapshot.update(local_relogin=True),
                reply=("reconnect", "NETWORK_ERROR"),
            )
        self.ctrl.perform.assert_not_called()

    @staticmethod
    def login_error():
        error = obs(
            "LOGIN_NETWORK_ERROR", dict(error_code="1001_0", network_verified=True), "network_ack"
        )
        error.elements[0]["label"] = "确认"
        return error

    @staticmethod
    def sent_ack(frame, command):
        return SimpleNamespace(
            state="SENT", completed_ns=frame.captured_ns, action="reviewed_click"
        )

    def test_three_confirmations_before_login_restart_or_escalation(self):
        step = self.drive(
            [self.login_error() for _ in range(17)],
            4,
            owned=True,
            perform=self.sent_ack,
            reply=("restart", "LOGIN_NETWORK_ERROR"),
        )
        self.assertEqual(step.intent, "RESTART_REQUESTED")
        self.assertEqual([c.args[0].frame_id for c in self.ctrl.perform.call_args_list], [2, 7, 12])
        self.assertEqual([i["attempts"] for i in self.task.snapshot["incidents"]], [1, 2, 3, 3])
        self.advisor.review.assert_called_once()
        request = self.advisor.review.call_args
        self.assertEqual(request.args[2:5], ("network", 3, 3))
        self.assertEqual(request.kwargs["control"]["login_retries"], 3)
        self.assertNotIn("reconnect", request.kwargs["control"]["allowed"])

    def test_login_recovered_after_second_confirmation_resumes_without_agent(self):
        self.drive(
            [self.login_error() for _ in range(7)] + ["ENTRY"] * 2 + ["WORLD"] * 12,
            4,
            perform=self.sent_ack,
            reply=("hold", "UNKNOWN"),
        )
        self.advisor.review.assert_not_called()
        self.assertEqual(self.task.snapshot["login_retries"], 2)
        self.assertEqual([i["status"] for i in self.task.snapshot["incidents"]], ["recovered"] * 2)
        self.assertEqual(self.ctrl.perform.call_args.args[1].operation, "f4")

    def test_return_to_entry_does_not_bypass_grace_or_reset_attempts(self):
        # At 2 FPS the popup on frame 5 is still within the first click's grace.
        self.drive(
            [self.login_error(), self.login_error(), "ENTRY", "ENTRY"]
            + [self.login_error() for _ in range(13)],
            5,
            perform=self.sent_ack,
            reply=("escalate", "LOGIN_NETWORK_ERROR"),
        )
        self.assertEqual(
            [c.args[0].frame_id for c in self.ctrl.perform.call_args_list], [2, 4, 7, 12]
        )
        self.advisor.review.assert_called_once()
        self.assertEqual(self.advisor.review.call_args.kwargs["control"]["login_retries"], 3)

    def test_unowned_login_exhaustion_preserves_instance(self):
        step = self.drive(
            [self.login_error() for _ in range(17)],
            4,
            owned=False,
            perform=self.sent_ack,
            reply=("escalate", "LOGIN_NETWORK_ERROR"),
        )
        self.assertEqual(step.intent, "REVIEW")
        self.assertEqual(self.ctrl.perform.call_count, 3)
        self.advisor.review.assert_called_once()
        self.assertEqual(
            set(self.advisor.review.call_args.kwargs["control"]["allowed"]),
            {"wait", "hold", "escalate"},
        )

    def test_retry_requires_fresh_pairs_after_grace_and_then_escalates(self):
        def popup():
            item = obs(
                "LOGIN_NETWORK_ERROR",
                {"resource_retry": True, "network_verified": True},
                "network_ack",
            )
            item.elements[0]["label"] = "确认"
            return item

        def sent(frame, command):
            return SimpleNamespace(
                state="SENT", completed_ns=frame.captured_ns, action="reviewed_click"
            )

        step = self.drive(
            [popup() for _ in range(21)], 5, perform=sent, reply=("escalate", "UNKNOWN")
        )
        self.assertEqual(step.intent, "REVIEW")
        self.assertEqual([c.args[0].frame_id for c in self.ctrl.perform.call_args_list], [2, 7, 12])
        self.advisor.review.assert_called_once()
        review = self.advisor.review.call_args
        self.assertEqual(review.args[2:5], ("exhausted", 3, 3))
        self.assertEqual(review.kwargs["control"]["resource_retries"], 3)
        self.assertNotIn("restart", review.kwargs["control"]["allowed"])

    def test_download_retry_requires_matched_label_and_stops_at_three(self):
        def popup():
            item = obs(
                "LOGIN_NETWORK_ERROR",
                {"resource_retry": True, "network_verified": True},
                "network_ack",
            )
            item.elements[0]["label"] = "确认"
            return item

        refused = popup()
        refused.elements[0]["label"] = "查看详情"
        self.assertIsNone(route().step(refused).command)
        missing = popup()
        missing.facts.pop("network_verified")
        self.assertIsNone(route().step(missing).command)
        task = route()
        for n in range(1, 4):
            self.assertEqual(task.step(popup()).intent, "ACK_NETWORK")
            self.assertEqual(task.snapshot["resource_retries"], n)
        self.assertEqual(task.step(popup()).intent, "REVIEW")
        self.assertEqual(task.snapshot["resource_retries"], 3)

    def test_recover_phone_uses_only_an_escape_from_verified_menu(self):
        self.drive(["UNKNOWN"] * 17 + ["PHONE"] * 2, reply=("recover", "PHONE"))
        self.assertEqual(self.ctrl.perform.call_args.args[1].operation, "escape")
        self.assertEqual(self.task.phase, "entry")

    def test_ack_network_is_not_a_login_conflict(self):
        error = [self.login_error(), self.login_error()]
        self.drive(
            ["ENTRY"] * 2 + error + ["ENTRY"] * 2 + ["WORLD"] * 12,
            4,
            reply=("hold", "UNKNOWN"),
            perform=self.sent_ack,
        )
        self.advisor.review.assert_not_called()
        self.assertEqual(self.task.snapshot["network_retry"], "1001_0")
        self.assertEqual(self.ctrl.perform.call_count, 4)

    def test_restart_and_abort_options_respect_ownership_and_pending(self):
        task = route()
        self.assertNotIn("abort", recovery_options(task, None, owned=False))
        self.assertIn("abort", recovery_options(task, None, owned=True))
        task.snapshot["restarts"] = 3
        self.assertNotIn("restart", recovery_options(task, None, owned=True))
        task.snapshot["pending_battle"] = {"stage": "example"}
        self.assertEqual(recovery_options(task, None, owned=True), ["hold", "escalate"])

    def test_abort_stops_instead_of_closing_attached_window(self):
        step = self.drive(["UNKNOWN"] * 17, reply=("abort", "UNKNOWN"), owned=True)
        self.assertEqual(step.intent, "REVIEW")
        self.assertEqual(self.task.snapshot["disposition"], "abort")
        with self.assertRaises(LaunchError):
            self.drive(["UNKNOWN"] * 17, reply=("abort", "UNKNOWN"))
        self.assertEqual(self.task.snapshot["disposition"], "hold")

    def test_same_phase_progress_clock(self):
        from apps.state_watch import ProgressClock
        from apps.starrail.supervision import phase_bound

        timer = ProgressClock()
        t = route()
        t.phase = "daily"
        self.assertEqual(phase_bound(timer, t, 2), 62)
        t.snapshot["last_receipt"] = {"frame_id": 123}
        self.assertEqual(phase_bound(timer, t, 61), 62)
        t.snapshot["claims"].append(["milestone", 100])
        self.assertEqual(phase_bound(timer, t, 63), 123)

    def test_context_is_role_and_game_scoped(self):
        from apps.terra_context import context

        rail = context("starrail", "review", {"phase": "supply_result"})
        wave = context("wuthering", "plan", {})
        self.assertIn("A2.supply", rail["nodes"])
        self.assertIn("A2.gift", rail["nodes"])
        self.assertEqual(set(rail["levels"]), {"L1", "L2", "L3"})
        self.assertIn("web", rail["tools"])
        self.assertNotEqual(wave["objective"], rail["objective"])
        self.assertNotIn("A2.supply", wave["nodes"])
        for ctx in (rail, wave):
            self.assertTrue(all(Path(p).is_file() for p in ctx["references"]))


class PartialBatchRecovery(TestCase):
    @staticmethod
    def rows():
        result = []
        for index, (intent, mark) in enumerate(
            [
                ("OPEN_DROPS", None),
                ("MARK_DISCARD", "none"),
                ("NEXT_DROP", "discard"),
                ("NEXT_DROP", "none"),
            ],
            1,
        ):
            result.extend(
                [
                    dict(
                        frame=index,
                        session_id="test",
                        action_id=f"test/{index}",
                        follows=f"test/{index - 1}",
                        scene="RELIC" if mark else "BATTLE_RESULT",
                        intent=intent,
                        facts={"mark": mark, "slot": "手部"},
                    ),
                    {
                        "receipt": dict(
                            action="reviewed_click", state="SENT", session_id="test", frame_id=index
                        )
                    },
                ]
            )
        return result

    def test_partial_prefix_demands_all_receipts_and_matching_mark_identity(self):
        decisions = ["MARK_DISCARD", "KEEP"]
        self.assertEqual(
            daily.reviewed_prefix(self.rows(), decisions, 3), ["discard", "none", "none"]
        )
        for i, change in [
            (1, {"receipt": {}}),
            (3, {"receipt": {"state": "UNKNOWN"}}),
            (4, {"facts": {"mark": "none", "slot": "手部"}}),
            (4, {"facts": {"mark": "discard", "slot": "脚部"}}),
            (6, {"session_id": "other"}),
            (6, {"follows": "test/1"}),
        ]:
            broken = self.rows()
            broken[i].update(change)
            with self.assertRaises(ValueError):
                daily.reviewed_prefix(broken, decisions, 3)
        with self.assertRaises(ValueError):
            daily.reviewed_prefix(self.rows()[:-2], decisions, 3)

    def resumed(self):
        from apps.starrail.agent import ReviewDrops

        task = route()
        task.phase = "drops"
        task.snapshot.update(
            detail_origin="test/4",
            resume_only=True,
            pending_action="NEXT_DROP",
            pending_battle=dict(
                stage="example",
                difficulty="VI",
                origin="侵蚀隧洞",
                cost=40,
                before=dict(current=100, cap=300, reserve=0),
                after=dict(current=60, cap=300, reserve=0),
                payment={"开拓力": 40},
                gold_drops=3,
                runs=1,
                decisions=["MARK_DISCARD", "KEEP"],
            ),
        )
        task.drops = ReviewDrops(task.strategy, target="example", origin="侵蚀隧洞")
        task.drops.phase, task.drops.expected = "item", ["discard", "none", "none"]
        return task

    def test_no_extra_mark_after_an_unreadable_item_and_grid_must_still_match(self):
        task = self.resumed()
        item = obs("RELIC", {"detail_only": True, "mark": "none"})
        self.assertEqual(task.step(item).intent, "CLOSE_DROPS")
        self.assertEqual(task.phase, "verify_grid")
        changed = obs(
            "BATTLE_RESULT",
            dict(
                success=True,
                runs=1,
                gold_drops=3,
                marks=["none"] * 3,
                power=task.snapshot["pending_battle"]["after"],
            ),
            "exit_stage",
        )
        self.assertEqual(task.step(changed).intent, "REVIEW")

    def test_stage_after_automatic_exit_is_receipt_only(self):
        view = obs("STAGE", dict(stage="example", origin="侵蚀隧洞", difficulty="VI"))
        view.issues = ["power_unreadable"]
        task = self.resumed()
        self.assertEqual(task.step(view).intent, "RETURN_WORLD")
        self.assertEqual(task.snapshot["battles"][0]["drops_status"], "unknown")
        self.assertTrue(task.snapshot["resume_only"])
        self.assertNotIn("pending_battle", task.snapshot)
        for field, value in [("difficulty", "V"), ("stage", "other"), ("origin", "other")]:
            wrong = obs("STAGE", {**view.facts, field: value})
            self.assertIsNone(self.resumed().step(wrong).command)
        task = self.resumed()
        task.snapshot["pending_battle"]["after"]["current"] += 10
        self.assertIsNone(task.step(view).command)


class SessionDisposition(TestCase):
    """Exercise the real session cleanup boundary against a synthetic owner."""

    def finish(self, disposition, *, attached=False):
        from types import SimpleNamespace
        from apps.starrail.agent import Step

        task, manager = route(), Mock()
        off = dict(state="NOT_RUNNING")
        manager.status.return_value = dict(state="ON_TARGET", pid=99) if attached else off

        def launch(*, cancel):
            manager.status.return_value = dict(
                state="ON_TARGET", pid=100 + manager.launch.call_count, action="launched"
            )
            return manager.status.return_value

        def close(*, expected_pid):
            self.assertEqual(expected_pid, manager.status.return_value["pid"])
            manager.status.return_value = off

        manager.launch.side_effect = launch
        manager.close.side_effect = close
        args = SimpleNamespace(
            launch=False,
            launch_if_needed=True,
            launcher_run=None,
            advisor=Mock(),
            keep_on_review=True,
            relic_model=None,
            guide_model=None,
            resume_battle=None,
        )

        async def execute(*_):
            if task.snapshot["restarts"]:
                return Step("COMPLETE")
            task.snapshot["disposition"] = disposition
            return Step(
                "RESTART_REQUESTED" if disposition == "restart" else "REVIEW", reason="replay"
            )

        with (
            patch.object(daily, "output"),
            patch.object(daily, "publish"),
            patch.object(daily, "identity", side_effect=lambda p, pid: dict(pid=pid)),
            patch.object(daily, "execute", execute),
            patch.object(daily, "VisualProcessor"),
            patch.object(daily, "Event") as evt,
        ):
            evt.return_value.is_set.return_value = evt.return_value.wait.return_value = False
            daily.run_session(args, task, Mock(), manager)
        return manager.launch.call_count, manager.close.call_count

    def test_hold_escalate_abort_and_restart(self):
        for choice in ("escalate", "hold"):
            self.assertEqual(self.finish(choice), (1, 0))
        self.assertEqual(self.finish("abort"), (1, 1))
        self.assertEqual(self.finish("restart"), (2, 2))
        for choice in ("abort", "restart"):
            self.assertEqual(self.finish(choice, attached=True), (0, 0))


class Resident(TestCase):
    @patch("apps.terra.preview", return_value=b"test-placeholder")
    def test_reconnect_only_from_explicit_network_context(self, _):
        from apps.terra_context import context

        with TemporaryDirectory() as tmp, ThreadPoolExecutor() as pool:
            root, session, sender = Path(tmp), uuid4().hex, Mock()
            agent = Terra(
                str(uuid4()), "replay", session=session, root=root, timeout=4, send=sender
            )
            control = dict(
                episode="disconnect",
                observed="NETWORK_ERROR",
                relogin_verified=True,
                allowed=["reconnect", "hold"],
            )
            info = context("starrail", "review", {"phase": "daily", "control": control})
            self.assertEqual(info["anchor"], "D1.network")
            self.assertIn("reconnect", info["guidance"])
            job = pool.submit(
                agent.review, "starrail", "daily", "network", 1, 3, None, control=control
            )
            req = receive(session, "replay", timeout=2, root=root)
            with self.assertRaises(ValueError):
                submit(req["id"], "reconnect", "bad", "ENTRY", root=root)
            submit(req["id"], "reconnect", "recheck", "NETWORK_ERROR", root=root)
            self.assertEqual(job.result(3)["choice"], "reconnect")
            sender.assert_not_called()

    @patch("apps.terra.preview", return_value=b"test-placeholder")
    def test_private_mailbox_no_nested_turn_replay_isolation(self, _):
        with TemporaryDirectory() as tmp, ThreadPoolExecutor() as pool:
            root, session, sender = Path(tmp), uuid4().hex, Mock()
            agent = Terra(
                str(uuid4()), "replay", session=session, root=root, timeout=4, send=sender
            )
            ctx = dict(episode="new", allowed=["advance", "hold"])
            job = pool.submit(agent.review, "starrail", "entry", "unknown", 3, 3, None, control=ctx)
            req = receive(session, "replay", timeout=2, root=root)
            self.assertIsNone(receive(session, "live", timeout=0, root=root))
            self.assertIsNone(receive(uuid4().hex, "replay", timeout=0, root=root))
            for choice, scene_name in [
                ("advance", "REWARDS"),
                ("restart", "ENTRY"),
                ("click", "WORLD"),
            ]:
                with self.assertRaises(ValueError):
                    submit(req["id"], choice, "bad", scene_name, root=root)
            submit(req["id"], "advance", "HUD", "WORLD", root=root)
            self.assertEqual(job.result(3)["choice"], "advance")
            self.assertIsNone(receive(session, "replay", timeout=0, root=root))
            sender.assert_not_called()
