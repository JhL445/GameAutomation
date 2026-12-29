"""Live launcher worker. Dry inventory without --execute. Closing stdin requests cleanup."""

from __future__ import annotations

import argparse
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4

from apps.launcher_pipe import watch_launcher
from apps.sweep import (
    DEFAULT_LINEUP,
    DEMO_LINEUPS,
    GAMES,
    PREFIX,
    ROOT,
    VISION,
    run_queue,
)
from dataset_paths import DATASET
from ext_intf import LaunchError, Manager, WindowManager, load_profile, windows
from scripts.field_daily import Journal, game_day

BUDGET = {"wuthering": 240, "genshin": 120}
OFFSET = 8
ACCOUNT = "local"


def training_only(profile):
    """A reviewed read-only flow can ship ahead of the daily spending gates."""
    from apps.genshin.growth import VERSION
    from apps.genshin.strategy import VERSION as payable_version
    from scripts.run_field import installed

    return (
        profile.game == "genshin" and installed(profile) == VERSION and VERSION != payable_version
    )


def inspect(game, *, disc_demo=False, supervised=False):
    """No launch, capture, network, or state writes."""
    p = load_profile(game)
    if game == "genshin":
        from scripts.check_daily import check_genshin
        from scripts.run_field import installed

        if disc_demo or (not supervised and not training_only(p)):
            check_genshin(installed(p))
    target = Manager(p).launch(dry_run=True)["target"]
    left, top, right, bottom = target["bounds"]
    if (right - left, bottom - top) not in ((1920, 1080), (3840, 2160)):
        raise LaunchError("DISPLAY", "目标屏幕需要 4K 或 1080p 全屏")
    base = DATASET
    if game == "starrail":
        required = [ROOT / "models/starrail" / name for name in ("guide-v2.npz", "relic-v1.npz")]
    elif game == "zzz":
        names = ("daily",) if disc_demo else ("daily", "team")
        required = [
            ROOT / "models/zzz" / (name + ext) for name in names for ext in (".json", ".npz")
        ]
        if disc_demo:
            required.extend(
                [
                    base / game / "disc-calibration" / "discs.json",
                    base / game / "trial-calibration",
                ]
            )
        else:
            required.append(base / game / "hia-calibration")
    elif game == "nte":
        required = [base / game]
    else:
        required = [base / game / "field-calibration"]
    if any(not f.exists() for f in required):
        raise LaunchError("MISSING_MODEL", "缺少本地模型或训练样本")
    return p


class Live:
    def __init__(
        self,
        cancel,
        demo=None,
        *,
        terra=False,
        terra_session=None,
        claude=False,
        record=False,
        resume_genshin=False,
        resume_wuthering_patch=False,
        single_rewards=False,
    ):
        if claude and (terra or terra_session or demo):
            raise ValueError("Claude needs exclusive supervision of a normal queue")
        self.claude = claude
        self.learning = {}
        self.resume_zzz_daily = False
        self.resume_genshin = resume_genshin
        self.genshin_recovery = None
        self.resume_commission = False
        self.resume_wuthering_patch = resume_wuthering_patch
        self.resume_wuthering_trial = False
        self.resume_wuthering_seek = False
        self.resume_wuthering_login = False
        self.resume_wuthering_daily = False
        self.single_rewards = single_rewards
        self.resume_events = False
        self.resume_daily = None
        self.resume_balance = False
        self.rewards_only = False
        self.resume_radio = None
        self.resume_terminal = False
        self.terra_session = terra_session
        self.terra = terra and not demo
        self.demo = demo
        # Recording is independent of planning. Never select the demo policy
        # merely to retain supervision evidence from a regular run.
        self.record = bool(record or self.terra or claude or demo)
        self.proposal = None
        self.cancel = cancel
        self.manager = None
        self.preserved = False

    def check(self):
        if self.cancel.is_set():
            raise LaunchError("CANCELLED", "已停止队列")

    def released(self, game):
        return (
            self.preserved
            or self.manager is None
            or self.manager.status()["state"] == "NOT_RUNNING"
        )

    def execute(self, game, update):
        from apps.learning import Journal as Learning, capture

        journal = Learning(game)
        with capture(journal):
            try:
                result = self._execute(game, update)
                if self.claude and not self.demo:
                    self.learning[game] = journal
                return result
            finally:
                journal.save()

    def on_release(self, game, run_id):
        journal = self.learning.pop(game, None)
        if journal is not None and not self.cancel.is_set():
            try:
                from apps.learning_queue import enqueue

                enqueue(journal, run_id)
            except Exception as exc:
                journal.errors.add(type(exc).__name__)
                print("学习队列入队失败，保留本地记录", game, type(exc).__name__, flush=True)

    def _execute(self, game, update):
        self.manager = None
        self.preserved = False
        self.hold_owned = False
        self.check()
        if self.demo:
            from apps.demo_plans import proposal

            self.demo.cancel = self.cancel
            self.demo.update = update
            # The trio records the fixed, local routes. Genshin remains a separate take.
            self.proposal = proposal(game, game_day(OFFSET)) if game == "genshin" else None
            self.demo.record(
                "plan",
                source="Codex" if self.proposal else "local_default",
                proposal=self.proposal,
            )
            if self.proposal:
                plan = self.proposal.get("strategy") or self.proposal.get("plan") or self.proposal
                update("Codex 当日方案 · " + plan["stage"])
        profile = inspect(game, disc_demo=bool(self.demo), supervised=self.claude)
        self.manager = Manager(profile, advance_wuthering=True)
        state = self.manager.status()
        if self.resume_wuthering_daily:
            from apps.wuthering.menus import (
                reconcile_daily_navigation,
                reconcile_free_bundle,
                verified_daily_pause,
            )

            if game != "wuthering" or not self.claude or state["state"] != "ON_TARGET":
                raise LaunchError("INSTANCE_CHANGED", "没有保留的鸣潮行迹窗口")
            w = WindowManager(profile).get_info()
            identity = (w.pid, w.hwnd, w.process_started)
            log = Journal(ROOT / "state" / "field", game, ACCOUNT)
            latest = next(reversed(log.log.values()), {})
            folder = DATASET / game / "daily"
            day = game_day(OFFSET)
            if not latest or latest.get("run_id") != next(reversed(log.log)):
                raise LaunchError("UNVERIFIED", "行迹记录不匹配")
            if self.resume_wuthering_trial:
                from apps.wuthering.trial_exit import pause_trial

                pause_trial(
                    log, latest, folder, identity, day, self.check, self.cancel, update, OFFSET
                )
                self.resume_wuthering_trial = False
            elif self.resume_wuthering_seek:
                from apps.wuthering.seek_resume import finish_seek

                finish_seek(
                    log, latest, folder, identity, day, self.check, self.cancel, update, OFFSET
                )
                self.rewards_only = True
                self.resume_wuthering_seek = False
            elif latest.get("pending") == "open_pass":
                from apps.wuthering.radio import resume_panel

                proof = resume_panel(latest, folder, identity, day, terminal=True)
                if not proof:
                    raise LaunchError("UNVERIFIED", "未核实电台前的终端菜单与原每日五档")
                latest["events"][-1].update(navigation_recovery=proof)
                latest.update(
                    stop="terminal_verified", pending=None, recovered_failure=latest.pop("failure")
                )
                log.run_id = latest["run_id"]
                log.save(latest)
                self.resume_terminal, self.resume_radio = True, latest["activity"]
            elif reconcile_daily_navigation(latest, folder, identity, day) or reconcile_free_bundle(
                latest, folder, identity, day
            ):
                log.run_id = latest["run_id"]
                log.save(latest)
            elif not verified_daily_pause(latest, folder, identity, day):
                raise LaunchError("UNVERIFIED", "未核实行迹导航")
            if (latest.get("last", {}).get("activity") or 0) >= 100:
                self.rewards_only = True
            self.resume_daily = (latest["run_id"], latest["signin"])
            return self.field(profile, update)
        if self.resume_wuthering_login:
            if game != "wuthering" or not self.claude or state["state"] != "ON_TARGET":
                raise LaunchError("INSTANCE_CHANGED", "没有保留的鸣潮登录实例")
            return self.field(profile, update)
        if self.resume_wuthering_patch:
            if game == "wuthering" and self.claude:
                self.resume_event_navigation()
            if game != "wuthering" or not self.claude or not self.patch_child():
                raise LaunchError("INSTANCE_CHANGED", "没有本次更新重启的鸣潮实例")
            return self.field(profile, update)
        if self.resume_genshin:
            if game != "genshin" or not self.claude or not state.get("pid"):
                raise LaunchError("INSTANCE_CHANGED", "只能续接本轮保留的原神窗口")
            return self.field(profile, update)
        if game == "zzz" and self.resume_zzz_daily:
            if not self.claude or self.demo or state["state"] != "ON_TARGET":
                raise LaunchError("RESUME_UNVERIFIED", "绝区零保留的窗口未就绪")
            with windows.launch_lock("zzz.daily"):
                return self.zzz(profile, update)
        if state["state"] != "NOT_RUNNING":
            if not state.get("pid"):
                raise LaunchError("STATUS", state.get("message") or state["state"])
            self.preserved = True
            return "skipped", "已在运行，保留原窗口"
        if game == "nte":
            from scripts.nte_daily import run
            from apps.learning import CURRENT

            update("异环 · 城市任务、清体力与领奖")
            outcome = run(
                account=ACCOUNT,
                claude=True,
                city=True,
                round_journal=CURRENT.get(),
                cancel=self.cancel,
            )
            return outcome or ("skipped", "当日已完成")
        if game == "starrail":
            return self.rail(update)
        if game == "zzz":
            with windows.launch_lock("zzz.daily"):
                return self.zzz(profile, update)
        return self.field(profile, update)

    @contextmanager
    def owned(self, profile, update):
        """Close only the PID and creation time returned by our launch."""
        import psutil

        self.check()
        update("正在启动并核对目标屏幕")
        try:
            launch = self.manager.launch(cancel=self.cancel)
        except LaunchError as exc:
            if self.demo and not self.cancel.is_set() and self.demo.review(str(exc)) != "next":
                self.cancel.set()
            raise
        pid = launch.get("pid")
        if launch.get("action") != "launched" or not pid:
            raise LaunchError("LAUNCH", launch.get("message") or launch["state"])
        proc = psutil.Process(pid)
        born = proc.create_time()
        if Path(proc.exe()) != profile.executable:
            raise LaunchError("INSTANCE_CHANGED", "启动进程身份不符")
        try:
            self.check()
            if launch["state"] != "ON_TARGET":
                raise LaunchError("NOT_READY", launch["state"])
            w = WindowManager(profile).get_info()
            if (w.pid, w.process_started, w.hwnd) != (pid, born, launch["hwnd"]):
                raise LaunchError("INSTANCE_CHANGED", "游戏窗口已变化")
            yield w
        except Exception as exc:
            if self.demo:
                self.demo.keep = (
                    True if self.cancel.is_set() else self.demo.review(str(exc)) != "next"
                )
            raise
        finally:
            keep = getattr(self, "hold_owned", False) or (
                self.demo and (self.demo.keep or self.cancel.is_set())
            )
            try:
                update("保留本轮窗口" if keep else "核对结果并关闭本轮游戏")
            finally:
                if (
                    not keep
                    and self.manager.status().get("pid") == pid
                    and proc.is_running()
                    and psutil.Process(pid).create_time() == born
                ):
                    self.manager.close(expected_pid=pid)

    @contextmanager
    def retained_wuthering_login(self, profile, update):
        import psutil
        from apps.wuthering.update import world_rejoin, gift_rejoin

        latest = next(
            reversed(Journal(ROOT / "state" / "field", "wuthering", ACCOUNT).log.values()), {}
        )
        w = WindowManager(profile).get_info()
        proc = psutil.Process(w.pid)
        self.resume_gift = self.resume_wuthering_login and gift_rejoin(
            latest, game_day(OFFSET), w.pid, w.hwnd
        )
        if (
            latest.get("launch_owner") != [w.pid, w.hwnd, w.process_started]
            or not (
                self.resume_daily == (latest.get("run_id"), latest.get("signin"))
                and self.resume_wuthering_daily
                and latest.get("day") == game_day(OFFSET)
                or self.resume_gift
                or self.resume_wuthering_login
                and world_rejoin(latest, game_day(OFFSET), w.pid, w.hwnd)
            )
            or proc.create_time() != w.process_started
            or Path(proc.exe()) != profile.executable
        ):
            raise LaunchError("INSTANCE_CHANGED", "未核实上次登录复核与原窗口")
        self.resume_wuthering_login = False
        self.hold_owned = True
        update(
            "核实本轮鸣潮保留窗口，重新识别行迹"
            if self.resume_daily
            else "核实本轮鸣潮保留窗口，重新识别入场画面"
        )
        self.resume_wuthering_daily = False
        try:
            yield w
        finally:
            if (
                not self.hold_owned
                and proc.is_running()
                and self.manager.status().get("pid") == w.pid
            ):
                self.manager.close(expected_pid=w.pid)

    @contextmanager
    def patched_wuthering(self, profile, update):
        import time

        proc = self.patch_child()
        if not proc:
            raise LaunchError("INSTANCE_CHANGED", "重启后的鸣潮进程不匹配")
        born = proc.create_time()
        self.resume_wuthering_patch = False
        update("已核实鸣潮补丁重启，等待新窗口并重新核对登录状态")
        try:
            deadline = time.monotonic() + profile.timeout_seconds
            while time.monotonic() < deadline:
                self.check()
                state = self.manager.status()
                if not proc.is_running() or state.get("pid") != proc.pid:
                    raise LaunchError("INSTANCE_CHANGED", "更新后的游戏进程已变")
                if state["state"] == "ON_TARGET":
                    w = WindowManager(profile).get_info()
                    if (w.pid, w.process_started) != (proc.pid, born):
                        raise LaunchError("INSTANCE_CHANGED", "更新后的实例与窗口不匹配")
                    yield w
                    return
                self.cancel.wait(0.5)
            raise LaunchError("WAITING_WINDOW", "更新后的窗口未就绪")
        finally:
            if (
                not self.hold_owned
                and proc.is_running()
                and self.manager.status().get("pid") == proc.pid
            ):
                self.manager.close(expected_pid=proc.pid)

    def resume_event_navigation(self):
        """A retained client can resume after a verified non-spending event tab click."""
        from apps.wuthering.menus import verified_event_navigation

        journal = Journal(ROOT / "state" / "field", "wuthering", ACCOUNT)
        latest = next(reversed(journal.log.values()), {})
        if latest.get("pending") == "open_pass":
            from apps.wuthering.radio import resume_panel

            w = WindowManager(self.manager.p).get_info()
            panel = resume_panel(
                latest,
                DATASET / "wuthering" / "daily",
                (w.pid, w.hwnd, w.process_started),
                game_day(OFFSET),
            )
            if not panel or latest.get("run_id") != next(reversed(journal.log)):
                raise LaunchError("UNVERIFIED", "未确认电台导航")
            latest["events"][-1].update(verified=True, navigation_recovery=panel)
            latest.update(
                stop="radio_verified", pending=None, recovered_failure=latest.pop("failure")
            )
            journal.run_id = latest["run_id"]
            journal.save(latest)
            return
        if latest.get("pending") == "challenge":
            from apps.wuthering.tacet_daily import reconcile_guide

            w = WindowManager(self.manager.p).get_info()
            if latest.get("run_id") != next(reversed(journal.log)) or not reconcile_guide(
                latest, DATASET / "wuthering", (w.pid, w.hwnd, w.process_started), game_day(OFFSET)
            ):
                raise LaunchError("UNVERIFIED", "上次挑战结算未核实")
            journal.run_id = latest["run_id"]
            journal.save(latest)
            return
        if latest.get("pending") == "claim_activity":
            from apps.wuthering.menus import reconcile_free_bundle

            w = WindowManager(self.manager.p).get_info()
            if latest.get("run_id") != next(reversed(journal.log)) or not reconcile_free_bundle(
                latest,
                DATASET / "wuthering" / "daily",
                (w.pid, w.hwnd, w.process_started),
                game_day(OFFSET),
            ):
                raise LaunchError("UNVERIFIED", "上次活跃奖励回执未确认")
            journal.run_id = latest["run_id"]
            journal.save(latest)
            return
        if latest.get("pending") != "open_signin":
            return
        w = WindowManager(self.manager.p).get_info()
        identity = (w.pid, w.hwnd, w.process_started)
        previous_id = next(reversed(journal.log))
        if latest.get("run_id") != previous_id or not previous_id.isalnum():
            raise LaunchError("INSTANCE_CHANGED", "缺少原活动记录")
        path = DATASET / "wuthering" / "daily" / previous_id
        if not verified_event_navigation(latest, path, identity, game_day(OFFSET)):
            raise LaunchError("UNVERIFIED", "未确认活动导航回执")
        proc = self.patch_child()
        if not proc or (proc.pid, proc.create_time()) != (w.pid, w.process_started):
            raise LaunchError("INSTANCE_CHANGED", "活动窗口非原更新实例")
        latest.update(
            navigation_recovery=dict(
                previous_pending="open_signin", verified="events_unknown", owner=list(identity)
            ),
            pending=None,
        )
        journal.run_id = previous_id
        journal.save(latest)
        self.resume_events = True

    def patch_child(self):
        from apps.wuthering.update import patch_child

        journal = Journal(ROOT / "state" / "field", "wuthering", ACCOUNT)
        previous = iter(reversed(journal.log.values()))
        report = next(previous, {})
        day = game_day(OFFSET)
        while (
            report.get("node") == "B1.pass"
            and report.get("stop") == "missing_page_evidence"
            and not report.get("pending")
            and report.get("events") == []
            and report.get("spent") == 0
            and report.get("daily")
            and report.get("day") == day
            and (report.get("failure") or {}).get("expected") == "radio_tasks"
            and all(a.get("choice") == "rejoin" for a in report.get("external_reviews", []))
        ):
            prev_id = report.get("resumed_from")
            report = next(previous, {})
            if report.get("run_id") != prev_id:
                return None
        if report.get("stop") == "radio_verified":
            w = WindowManager(self.manager.p).get_info()
            if (
                report["day"] != day
                or report.get("pending")
                or not report.get("daily")
                or report["launch_owner"] != [w.pid, w.hwnd, w.process_started]
                or not report["events"][-1].get("navigation_recovery")
            ):
                return None
            self.resume_daily = (report["run_id"], report["signin"])
            self.resume_radio = report["activity"]
            report = next(previous, {})
        if report.get("stop") == "settlement_verified":
            w = WindowManager(self.manager.p).get_info()
            if (
                report["day"] != day
                or report.get("pending")
                or report["last"]["scene"] != "daily"
                or report["launch_owner"] != [w.pid, w.hwnd, w.process_started]
            ):
                return None
            if self.resume_daily is None:
                self.resume_daily = (report["run_id"], report["signin"])
            self.rewards_only = True
            report = next(previous, {})

        def previous_daily(entry):
            from apps.wuthering.menus import verified_daily_pause

            w = WindowManager(self.manager.p).get_info()
            if not verified_daily_pause(
                entry, DATASET / "wuthering" / "daily", (w.pid, w.hwnd, w.process_started), day
            ):
                raise LaunchError("UNVERIFIED", "无法核实上次日常操作")
            if self.resume_daily is None:
                self.resume_daily = (entry["run_id"], entry["signin"])
            return next(previous, {})

        while report.get("stop") in ("inspect_activity", "daily_changed"):
            report = previous_daily(report)
        if (report.get("failure") or {}).get("detail") == "BALANCE":
            from apps.wuthering.menus import verified_balance_pause

            w = WindowManager(self.manager.p).get_info()
            if not verified_balance_pause(
                report, DATASET / "wuthering" / "daily", (w.pid, w.hwnd, w.process_started), day
            ):
                return None
            if self.resume_daily is None:
                self.resume_balance = True
                self.resume_daily = (report["run_id"], report["signin"])
            report = next(previous, {})
        while report.get("stop") in ("inspect_activity", "daily_changed"):
            report = previous_daily(report)
        while (
            report.get("pending") == "open_signin" or report.get("navigation_recovery")
        ) and report.get("day") == day:
            report = next(previous, {})
        if report.get("stop") == "ROUTE_TIMEOUT":
            # An update child already reached the world. Only the explicit
            # world rejoin verdict can authorize another local observation.
            from apps.wuthering.update import world_rejoin

            prior = next(previous, {})
            proc = patch_child(self.manager, prior, day)
            if proc and world_rejoin(report, day, proc.pid, self.manager.status().get("hwnd")):
                return proc
            return None
        return patch_child(self.manager, report, day)

    @contextmanager
    def retained_genshin(self, profile, update):
        import psutil
        from apps.genshin.live_daily import held_start

        w = WindowManager(profile).get_info()
        identity = (w.pid, w.hwnd, w.process_started)
        journal = Journal(ROOT / "state" / "field", "genshin", ACCOUNT)
        if self.resume_commission:
            from apps.genshin.commission import held_commission

            held_commission(journal, game_day(OFFSET), identity)
        else:
            held_start(journal, game_day(OFFSET), identity, recovery=self.genshin_recovery)
        proc = psutil.Process(w.pid)
        if proc.create_time() != w.process_started or Path(proc.exe()) != profile.executable:
            raise LaunchError("INSTANCE_CHANGED", "保留窗口进程已变化")
        self.hold_owned = True
        update(
            "核实原神保留窗口，复查倒地状态"
            if self.genshin_recovery
            else "核实原神保留窗口，继续当日任务"
        )
        try:
            yield w
        finally:
            if (
                not self.hold_owned
                and proc.is_running()
                and self.manager.status().get("pid") == w.pid
            ):
                self.manager.close(expected_pid=w.pid)

    def rail(self, update):
        from apps.starrail import daily, monitor

        update(
            "默认方案 · 每日实训 · 副本与勋礼" if self.demo else "每日实训 · 培养快照 · 副本与勋礼"
        )
        rid = uuid4().hex
        base = ROOT / "models/starrail"
        result = daily.main(
            [
                "--execute",
                "--launch",
                "--allow-elevation",
                *(["--record"] if self.record else []),
                *(["--demo-default"] if self.demo else []),
                *(["--terra"] if self.terra else []),
                *(["--claude"] if self.claude else []),
                *(["--terra-session", self.terra_session] if self.terra_session else []),
                "--launcher-run",
                rid,
                "--guide-model",
                str(base / "guide-v2.npz"),
                "--relic-model",
                str(base / "relic-v1.npz"),
            ],
            cancel=self.cancel,
        )
        row = monitor.load(monitor.ROOT / "run.json")
        if row.get("run_id") != rid:
            return "failed", "未收到本轮星铁执行记录"
        if row.get("selection", {}).get("source") == "skip":
            return "skipped", "今日已核实完成"
        ok = not result and row.get("status") == "COMPLETE"
        return ("done" if ok else "review"), monitor.progress_text(row)

    def field(self, p, update):
        from apps.field_routine import Review
        from apps.sweep_routes import login
        from scripts.field_daily import live

        game = p.game
        day = game_day(OFFSET)
        args = SimpleNamespace(
            game=game,
            day=day,
            account=ACCOUNT,
            utc_offset=OFFSET,
            budget=BUDGET[game],
            require_points=False,
            single_rewards=game == "wuthering" and self.single_rewards,
        )
        try:
            journal = Journal(ROOT / "state" / "field", game, ACCOUNT)
            args.resume_commission = self.resume_commission
            if self.resume_commission:
                from apps.genshin.commission import held_commission

                held_commission(journal, day)
                remaining = 0
            else:
                remaining, _ = journal.prepare(day, args.budget)
        except Review as exc:
            if str(exc) == "already_verified":
                return "skipped", "今日已核实完成"
            return "review", "上次动作尚未核实"
        planning = None
        args.demo_default = bool(self.demo)
        args.resume_held = self.resume_genshin
        args.genshin_recovery = self.genshin_recovery
        if self.terra or self.claude:
            from apps.terra import live_advisor

            args.advisor = live_advisor(
                game, claude=self.claude, cancel=self.cancel, session=self.terra_session
            )
        if self.genshin_recovery or self.resume_commission:
            from apps.genshin.live_daily import enabled

            if (
                game != "genshin"
                or not self.resume_genshin
                or not enabled(getattr(args, "advisor", None))
            ):
                raise Review("missing_genshin_recovery_session")
        if game == "genshin" and not self.demo and not self.claude and training_only(p):
            from scripts.probe_genshin_training import run as refresh_training

            result = refresh_training(
                account=args.account,
                worker=self,
                advisor=getattr(args, "advisor", None),
                update=update,
            )
            return "review", (
                f"培养已更新 · {result['name']} · 建议 {result['suggestion']['stage'] or '待核实'}"
                " · 当前版本委托和消耗尚未标定，未执行每日"
            )
        if game == "wuthering" and not self.demo and not self.proposal:
            from apps.wuthering.growth import WavePlanning

            planning = WavePlanning(
                ROOT / "state" / game,
                ACCOUNT,
                day,
                remaining,
                provider=getattr(args, "advisor", None),
                local_only=self.rewards_only,
            )
        start = planning.starting() if planning else nullcontext()
        from apps.recovery import Supervisor

        supervisor = args.supervisor = Supervisor(game, getattr(args, "advisor", None), owned=True)
        patch_resumed = self.resume_wuthering_patch
        with start:
            while True:
                try:
                    scope = self.retained_genshin if self.resume_genshin else self.owned
                    if self.resume_wuthering_login or self.resume_wuthering_daily:
                        scope = self.retained_wuthering_login
                    if self.resume_wuthering_patch:
                        scope = self.patched_wuthering
                    with scope(p, update) as w:
                        try:
                            return self._field_run(args, w, update, login, live, planning)
                        except Exception:
                            if game == "genshin" and supervisor.disposition is None:
                                supervisor.disposition = "hold"
                            raise
                        finally:
                            if supervisor:
                                self.hold_owned = supervisor.preserve
                                if planning:
                                    supervisor.archive(planning.startup_record)
                except LaunchError as exc:
                    if (
                        game == "wuthering"
                        and self.claude
                        and not patch_resumed
                        and exc.code
                        in {
                            "WAITING_WINDOW",
                            "INSTANCE_CHANGED",
                            "NO_WINDOW",
                            "UPDATE_RESTART",
                            "FRAME_TIMEOUT",
                        }
                    ):
                        from apps.wuthering.update import patch_child, patch_receipt

                        log = Journal(ROOT / "state" / "field", game, ACCOUNT).log
                        entry = next(reversed(log.values()), {})
                        if patch_receipt(entry, day) and entry.get("launch_owner") == list(
                            getattr(args, "launch_owner", ())
                        ):
                            for _ in range(24):
                                self.check()
                                if patch_child(self.manager, entry, day):
                                    break
                                self.cancel.wait(0.5)
                            else:
                                raise
                            patch_resumed = self.resume_wuthering_patch = True
                            supervisor = args.supervisor = Supervisor(
                                game, args.advisor, owned=True
                            )
                            continue
                    if (
                        not supervisor
                        or supervisor.disposition != "restart"
                        or supervisor.restarts >= 3
                    ):
                        raise
                    self.check()
                    if self.manager.status()["state"] != "NOT_RUNNING" or day != game_day(OFFSET):
                        raise
                    supervisor.restarts += 1
                    supervisor.disposition = None
                    update(f"外部代理确认登录重启 {supervisor.restarts}/3")

    def _field_run(self, args, w, update, login, live, planning):
        from apps.field_routine import Review

        args.launch_owner = (w.pid, w.hwnd, w.process_started)

        def day_spent(r):
            previous = args.budget - r["budget"] if args.game == "wuthering" else 0
            return previous + r["spent"]

        def ready(port, guard):
            if port.owner != (w.pid, w.hwnd, w.process_started):
                raise Review("instance_changed")
            if self.resume_daily and port.game == "wuthering":
                update(
                    "已核实行迹五档，重读电台"
                    if self.resume_radio
                    else "已核实签到与上一轮日常回执，重读行迹"
                )
                port.resume_daily = self.resume_daily
                port.resume_radio = self.resume_radio
                port.resume_terminal = self.resume_terminal
                port.rewards_only = self.rewards_only
                port.resume_balance = self.resume_balance
                self.resume_balance = False
                self.resume_daily = None
                return
            if self.resume_events and port.game == "wuthering":
                update("已核实活动入口，重读活动页面")
                port.resume_events = True
                self.resume_events = False
                return
            if port.game == "wuthering" and getattr(self, "resume_gift", False):
                self.resume_gift = False
                port.resume_gift = True
            update("等待进入世界 · 如有登录确认请处理")
            login(port, guard)

        def progress(r):
            selected = (r.get("selection") or {}).get("stage", "签到与每日")
            action = r.get("pending") or r.get("node") or "复核进度"
            last = (r.get("events") or [{}])[-1]
            multiple = " · 双倍" if last.get("multiplier") == 2 else ""
            if last.get("rounds_total"):
                multiple = f" · 第 {last['round_index']}/{last['rounds_total']} 场" + multiple
            update(f"{selected} · {action}{multiple} · 已消耗 {day_spent(r)}")

        r = live(
            args,
            check=self.check,
            progress=progress,
            ready=ready,
            farm=True,
            proposal=self.proposal,
            planning=planning,
        )
        if r["stop"] == "healed_only" and self.genshin_recovery == "heal":
            self.preserved = True
            return "skipped", "已退出秘境并恢复全队，保留窗口，未继续每日"
        ok = r["stop"] == "finish" and r["daily"] and not r["pending"]
        reason = "每日已核实" if ok else ("每日已领 · " if r["daily"] else "") + str(r["stop"])
        failure = r.get("failure")
        if failure:
            reason += " · " + (failure["action"] or "观察") + " · " + failure["detail"]
            if r["pending"]:
                reason += " · 动作未核实，暂停重发"
        if self.demo and not ok and not r["daily"]:
            self.demo.review(reason)
        return ("done" if ok else "review"), f"{reason} · 已消耗 {day_spent(r)}"

    def discs(self, profile, owner, root, version, guard, update, status):
        """Persist the debit and per-disc evidence before permitting another fight."""
        from apps.zzz import daily, disc_sweep
        from apps.zzz.build import SUNBRINGER
        from apps.zzz.controller import reward_text

        cost = SUNBRINGER.cost
        initial = status["spent"]
        if type(initial) is not int or not 0 <= initial <= 300:
            raise LaunchError("BUDGET", "电量记录无效")
        status["stage"] = SUNBRINGER.stage
        reports = status.setdefault("disc_reports", [])
        offset = len(reports)

        def before_start():
            guard()
            if status.get("farm_pending") or status["spent"] + cost > 300:
                raise LaunchError("BUDGET", "上场未结清或本日预算不足")
            status["farm_pending"] = True
            daily.save(status)

        def settled(row):
            if (
                not status.get("farm_pending")
                or row.get("stage") != SUNBRINGER.stage
                or row.get("index") != len(reports) - offset + 1
                or row.get("verified_cost") != cost
                or not row.get("items")
            ):
                raise LaunchError("RECEIPT", "缺少巡防扣费或筛选回执")
            disc_sweep.verify_power(row.get("power_before"), row.get("power_after"), cost)
            reports.append(row)
            status.update(farm_pending=False, spent=status["spent"] + cost)
            daily.save(status)
            self.demo.record("disc_settlement", **row)

        remaining = 300 - initial
        if remaining >= cost:
            summary = disc_sweep.run(
                profile,
                owner,
                root,
                version,
                guard,
                remaining=remaining,
                update=update,
                before_start=before_start,
                settled=settled,
            )
            if (
                not summary.get("returned")
                or status.get("farm_pending")
                or summary.get("runs") != len(reports) - offset
                or summary.get("spent") != status["spent"] - initial
            ):
                raise LaunchError("RECEIPT", "未核实巡防退出和累计扣费")
            status["disc_summary"] = summary
        else:
            summary = {"reason": "budget"}
        items = [item for row in reports for item in row["items"]]
        choices = [item["choice"] if item.get("verified") else "review" for item in items]
        unverified = choices.count("review")
        review = bool(unverified or summary.get("review") or daily.rewards(status)["review"])
        status.update(farm_finished=True, state="REVIEW" if review else "COMPLETE")
        detail = (
            f"{reward_text(status)} · 扈从与私兵 {len(reports)} 场 · 本日消耗 {status['spent']} 电量"
            f" · 锁定 {choices.count('lock')} · 弃置 {choices.count('discard')} · 待复核 {unverified}"
        )
        if summary.get("reason") == "low_power":
            detail += f" · 剩余 {summary['power_after']} 电量，不足一场"
        if daily.rewards(status)["review"]:
            detail += " · 签到或城募待复核"
        return ("review" if review else "done"), detail

    def zzz(self, p, update):
        from apps.zzz import daily
        from apps.zzz.controller import campaign_result, reward_text
        from apps.zzz.monitor import Monitor, check_entries
        from visual_processing.levels.zzz import VERSION

        day = game_day(OFFSET)
        try:
            if self.resume_zzz_daily:
                # Only the retained daily ledger may contain an outstanding input.
                # experiment() then checks the process, full history and live successor.
                from apps.zzz.live_v2 import LEDGER

                retained = json.loads(LEDGER.read_text(encoding="utf8"))
                old = check_entries(daily.STATE, ledger=LEDGER, retained=retained)
            else:
                old = check_entries(daily.STATE)
        except LaunchError as exc:
            return "review", str(exc)
        if old.get("sweep_day") == day:
            if old.get("daily_verified") is True and old.get("farm_finished") is True:
                detail = reward_text(old, previous=True)
                if old.get("spent"):
                    detail += f" · 已消耗 {old['spent']} 电量"
                elif old.get("disc_summary", {}).get("reason") == "low_power":
                    detail += " · 电量不足，跳过清电"
                else:
                    detail += " · 没有已核实的扣电记录"
                if old.get("state") == "REVIEW":
                    detail += " · 可选项目待复核"
                return "skipped", detail
            if not self.demo and old.get("spent"):
                return "review", "普通队列已有当日扣电，需核实剩余预算后再切换执行器"
        # Standalone and launcher use the same profile. Preserve existing
        # installations whose regular queue used the older 'local' alias.
        legacy = Monitor(daily.STATE, ACCOUNT, VERSION)
        monitor = legacy if legacy.path.is_file() else Monitor(daily.STATE, "default", VERSION)
        current = monitor.view().get("current") or {}
        if current.get("day") == day:
            # An explicitly free-only campaign left battery unchecked.
            free_only = (
                current.get("daily") is True
                and current.get("budget") == 0
                and current.get("farming") == "budget_low"
            )
            if current.get("node") == "A7" and not free_only:
                return campaign_result(current, previous=True)
            if current.get("spent") or current.get("rounds") or current.get("observed"):
                return "review", "当日已有部分清电记录，需先核实余额与预算"
        if not self.demo:
            from apps.terra import live_advisor
            from apps.zzz.live_v2 import experiment

            self.check()
            update("签到与日常 → 养成清电 → 培养档案与城募")
            provider = (
                live_advisor(
                    "zzz", claude=self.claude, cancel=self.cancel, session=self.terra_session
                )
                if self.terra or self.claude
                else None
            )
            result = experiment(
                full=True,
                account=monitor.account,
                provider=provider,
                free_fund=True,
                budget=300,
                cancel_event=self.cancel,
                resume_daily=self.resume_zzz_daily,
            )
            finished = monitor.view().get("current") or {}
            if (
                finished.get("day") != day
                or not finished.get("id")
                or finished["id"] == current.get("id")
            ):
                return "review", "未收到本轮绝区零监督记录"
            return campaign_result(finished, failed=bool(result))
        version = daily.installed(p)
        rules = json.loads((daily.MODEL / "daily.json").read_text(encoding="utf8"))
        if version != rules["version"]:
            raise LaunchError("VERSION_CHANGED", "绝区零版本需复核")
        status = {
            "game": "zzz",
            "sweep_day": day,
            "run_id": uuid4().hex,
            "state": "STARTING",
            "actions": [],
            "spent": old.get("spent", 0) if old.get("sweep_day") == day else 0,
            "disc_reports": old.get("disc_reports", []) if old.get("sweep_day") == day else [],
        }
        root = DATASET / "zzz"

        def guard():
            self.check()
            if game_day(OFFSET) != day:
                raise LaunchError("DAY_CHANGED", "游戏日已变化")

        try:
            with self.owned(p, update) as w:
                update("每日活跃 · 签到与城募")
                status.update(state="ACTIVE", version=version)
                daily.save(status)
                daily.run(
                    p,
                    w,
                    daily.Vision.load(
                        daily.MODEL / "daily.npz", local_region=ROOT / ".local/zzz-region.npz"
                    ),
                    daily.Policy(rules["rules"]),
                    version,
                    status,
                    root / "sweep" / status["run_id"],
                    check=guard,
                )
                guard()
                if not status.get("daily_verified") or status.get("rewards", {}).get("pending"):
                    raise LaunchError("DAILY", "未确认每日奖励")
                owner = w.pid, w.hwnd, w.process_started
                return self.discs(p, owner, root, version, guard, update, status)
        except Exception as exc:  # noqa: BLE001 - checkpoint any failed game adapter
            status.update(state="STOPPED", message=str(exc))
            return "review", (
                reward_text(status) + " · " if status.get("daily_verified") else ""
            ) + str(exc)
        finally:
            daily.save(status)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--execute", action="store_true")
    cli.add_argument(
        "--games", nargs="+", choices=(*GAMES, "nte"), help="按给定顺序组成一个正式批次"
    )
    cli.add_argument("--all-five", action="store_true", help="五款正式接力，整轮结束后再专项补领")
    cli.add_argument(
        "--resume-zzz-daily",
        action="store_true",
        help="以保留的绝区零日常窗口为首项续接，核实原实例和未决回执",
    )
    cli.add_argument("--zzz-only", action="store_true", help="只运行绝区零完整每日")
    cli.add_argument("--wuthering-only", action="store_true", help="只运行鸣潮正式每日")
    cli.add_argument(
        "--resume-wuthering-login", action="store_true", help="核实原窗口后续接鸣潮入场"
    )
    cli.add_argument(
        "--resume-wuthering-trial",
        action="store_true",
        help="原窗口核实保留剧情的暂离，恢复正常编队后接回每日",
    )
    cli.add_argument(
        "--resume-wuthering-seek", action="store_true", help="续接已通关、尚未交互的最后一场无音区"
    )
    cli.add_argument("--resume-wuthering-daily", action="store_true", help="核实原窗口后重读行迹")
    cli.add_argument(
        "--single-rewards", action="store_true", help="鸣潮单次领取一份，保留同本重挑校验"
    )
    cli.add_argument("--genshin-only", action="store_true", help="只运行原神完整每日")
    cli.add_argument("--resume-genshin", action="store_true", help="核实保留的原神窗口后从签到复查")
    cli.add_argument(
        "--resume-genshin-commission",
        action="store_true",
        help="仅续核已提交的原神委托与纪行，禁止重打",
    )
    cli.add_argument(
        "--genshin-recovery",
        choices=("heal", "retry"),
        help="原神未消费倒地现场，恢复后保留窗口或获准重试",
    )
    cli.add_argument(
        "--record",
        action="store_true",
        help="保留星铁决策依据帧、输入回执与监督日志。Terra 联测与 Demo 默认启用",
    )
    cli.add_argument(
        "--demo", action="store_true", help="启用录制采样与可视化，三款接力采用本地默认路线"
    )
    cli.add_argument(
        "--lineup", choices=DEMO_LINEUPS, help="仅用于 Demo，默认三款接力，可选原神单录"
    )
    cli.add_argument("--terra-session", help="常驻 Terra 会话 ID")
    cli.add_argument(
        "--terra", action="store_true", help="普通队列使用本机 Ext Agent 会话，原神仅接入异常复核"
    )
    cli.add_argument("--claude", action="store_true", help="普通队列使用本机绑定的 Claude 会话")
    args = cli.parse_args()
    if args.terra_session and not args.terra:
        cli.error("--terra-session 需要 --terra")
    if args.terra and args.claude:
        cli.error("Claude 与 Terra 不能同时接管")
    if (args.terra or args.claude) and (args.demo or not args.execute):
        cli.error("外部监督仅适用于正式队列")
    if args.lineup and not args.demo:
        cli.error("--lineup 仅用于 --demo")
    if args.zzz_only and args.demo:
        cli.error("--zzz-only 只用于正式每日")
    if args.resume_genshin_commission and args.genshin_recovery:
        cli.error("委托收尾不能与倒地恢复合用")
    if args.genshin_recovery or args.resume_genshin_commission:
        args.resume_genshin = True
    genshin_only = args.genshin_only or args.resume_genshin
    if args.wuthering_only and (args.demo or args.zzz_only or genshin_only):
        cli.error("--wuthering-only 只用于鸣潮单独运行")
    if args.single_rewards and not args.wuthering_only:
        cli.error("--single-rewards 需要 --wuthering-only")
    if args.resume_wuthering_trial:
        if args.resume_wuthering_seek or args.resume_wuthering_daily or args.single_rewards:
            cli.error("剧情暂离只能独立续接")
        args.resume_wuthering_daily = True
    if args.resume_wuthering_seek:
        if args.resume_wuthering_daily:
            cli.error("寻箱和行迹续接不可同时指定")
        args.resume_wuthering_daily = True
    if args.resume_wuthering_login and not (args.wuthering_only and args.claude and args.execute):
        cli.error("--resume-wuthering-login 需要 --wuthering-only --claude --execute")
    trial_batch = args.resume_wuthering_trial and args.games == ["wuthering", "nte"]
    if args.resume_wuthering_daily and (
        args.resume_wuthering_login
        or not ((args.wuthering_only or trial_batch) and args.claude and args.execute)
    ):
        cli.error("--resume-wuthering-daily 只用于独立的鸣潮受监督每日")
    if genshin_only and (args.demo or args.zzz_only or (args.execute and not args.claude)):
        cli.error("原神受监督实测需要单独使用 --execute --claude")
    if args.resume_genshin and not args.execute:
        cli.error("--resume-genshin 需要 --execute --claude")
    games = DEMO_LINEUPS[args.lineup or DEFAULT_LINEUP] if args.demo else tuple(GAMES)
    if args.all_five or args.games:
        if args.games and (args.all_five or len(args.games) != len(set(args.games))):
            cli.error("--games 不得重复或与 --all-five 混用")
        if (
            args.demo
            or args.zzz_only
            or genshin_only
            or args.wuthering_only
            or (args.execute and not args.claude)
        ):
            cli.error("分组实机仅用于 --claude 队列")
        games = tuple(args.games or (*GAMES, "nte"))
    if args.zzz_only:
        games = ("zzz",)
    if genshin_only:
        games = ("genshin",)
    if args.wuthering_only:
        games = ("wuthering",)
    if args.resume_zzz_daily and not (
        args.execute and args.claude and games[0] == "zzz" and (args.games or args.zzz_only)
    ):
        cli.error("--resume-zzz-daily 仅限首项为绝区零的受监督正式队列")
    if not args.execute:
        for game in games:
            print(
                inspect(
                    game,
                    disc_demo=args.demo,
                    supervised=bool(genshin_only or args.all_five or args.games),
                ).name
            )
        return
    cancel = Event()

    if genshin_only or args.wuthering_only or args.all_five or args.games:
        # Independent of the launcher's stdin, including during an external review.
        import time

        started_ns = time.time_ns()

        def stop_requested():
            markers = [ROOT / "state" / game / "STOP" for game in games]
            while not cancel.wait(0.25):
                if any(m.exists() and m.stat().st_mtime_ns >= started_ns for m in markers):
                    cancel.set()
                    return

        Thread(target=stop_requested, daemon=True).start()

    if not (args.zzz_only or genshin_only or args.wuthering_only or args.all_five or args.games):
        Thread(target=watch_launcher, args=(cancel,), daemon=True).start()

    def notify(raw):
        print(PREFIX + raw, flush=True)

    with windows.launch_lock("launcher.sweep"):
        if not args.demo:
            worker = Live(
                cancel,
                terra=args.terra,
                terra_session=args.terra_session,
                claude=args.claude,
                record=args.record,
                resume_genshin=args.resume_genshin,
                single_rewards=args.single_rewards,
            )
            worker.resume_zzz_daily = args.resume_zzz_daily
            worker.resume_wuthering_login = args.resume_wuthering_login
            worker.resume_wuthering_daily = args.resume_wuthering_daily
            worker.resume_wuthering_seek = args.resume_wuthering_seek
            worker.resume_wuthering_trial = args.resume_wuthering_trial
            worker.genshin_recovery = args.genshin_recovery
            worker.resume_commission = args.resume_genshin_commission
            run_id = uuid4().hex

            def finish(run, rows):
                from apps.learning_rechecks import seal, finish_round

                try:
                    seal(run, rows, cancelled=cancel.is_set())
                    if any(r["status"] in ("done", "review") for r in rows.values()):
                        batch = finish_round(run, cancel, locked=True)
                        print("专项复查", batch["state"], flush=True)
                except Exception as exc:
                    print("复盘交接未完成，保留原始记录", type(exc).__name__, flush=True)

            result = run_queue(
                worker,
                cancel,
                notify,
                games=games,
                run_id=run_id,
                on_release=worker.on_release if args.claude else None,
                on_finish=finish if args.claude else None,
            )
            if (args.zzz_only or args.wuthering_only) and result[games[0]]["status"] not in (
                "done",
                "skipped",
            ):
                raise SystemExit(1)
            return
        from apps.demo import Demo
        from visual_processing.inspection import observe_with

        def hud(data):
            print(VISION + json.dumps(data, ensure_ascii=False), flush=True)

        run_id = uuid4().hex
        with Demo(run_id, hud, games=games) as demo, observe_with(demo):

            def progress(raw):
                report = json.loads(raw)
                game = report["current"]
                if game:
                    demo.select(game)
                    row = report["games"][game]
                    if row["status"] == "running":
                        demo.record("phase", **row)
                    else:
                        demo.result(game, row)
                notify(raw)

            finished = Event()

            def watch_external():
                while not finished.wait(0.5):
                    if demo.stop_requested():
                        cancel.set()
                        return

            watcher = Thread(target=watch_external, daemon=True)
            watcher.start()
            try:
                run_queue(Live(cancel, demo), cancel, progress, games=games, run_id=run_id)
            finally:
                finished.set()
                watcher.join()
        if demo.error:
            print(
                PREFIX
                + json.dumps(
                    {"warning": "部分可视化或采样未写入，详见本轮 trace"},
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
