"""Opt-in daily route. Run with --execute only on the configured game instance."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread
import time
from uuid import UUID, uuid4

import psutil

from ext_intf import LaunchError, Manager, VisualInterface, load_profile, windows
from ext_intf.control import InputController
from visual_processing import VisualProcessor, inspection
from visual_processing.trace import TRACE_ROOT, record_frame

from apps.launcher_pipe import watch_launcher
from apps.menu_rewards import MenuRewards, rewards, review as flag_reward
from . import _with_feedback
from .live import run_task
from .monitor import ROOT, publish, read, load
from .planning import choose, skip_today
from .policy import game_day
from .route import DailyRoute, completed_runs

WAITS = {
    None: (
        160,
        {
            "ENTRY",
            "WORLD",
            "DAILY_TRAINING",
            "BUILD_PLAN",
            "CHARACTER",
            "EQUIPPED_RELIC",
            "NAMELESS_HONOR",
            "PHONE",
            "LOGIN_NETWORK_ERROR",
            "ECHO_LIST",
            "GUIDE_CATEGORIES",
        },
    ),
    "BACK_TO_GUIDE": (12, {"BUILD_PLAN"}),
    "BACK_TO_CHARACTER": (12, {"CHARACTER"}),
    "ENTER": (120, {"WORLD", "LOGIN_NETWORK_ERROR"}),
    "ACK_NETWORK": (120, {"ENTRY", "WORLD"}),
    "OPEN_CAVERN": (55, {"STAGE"}),
    "OPEN_ECHO": (55, {"STAGE"}),
    "INCREASE_RUNS": (8, {"STAGE"}),
    "DECREASE_RUNS": (8, {"STAGE"}),
    "OPEN_TEAM": (15, {"TEAM"}),
    "START_BATTLE": (240, {"BATTLE_RESULT"}),
    "EXIT_STAGE": (55, {"STAGE", "WORLD"}),
    "CONFIRM_SWAP": (10, {"TEAM"}),
    "CLOSE_EQUIPPED": (10, {"CHARACTER"}),
    "CLOSE_CHARACTER": (10, {"BUILD_PLAN"}),
}


def output(**info):
    print(json.dumps(info, ensure_ascii=False), flush=True)


def identity(profile, pid):
    proc = psutil.Process(pid)
    exe = Path(proc.exe())
    if exe != profile.executable:
        raise LaunchError("STALE_WINDOW", "进程路径不一致")
    return dict(pid=pid, started=proc.create_time(), executable=str(exe))


def resume_result(task, snapshot, log, instance, hwnd):
    """Recover only a recent, confirmed start. Never recover a pending click."""
    error = ValueError("缺少同一实例、本游戏日、相同策略和已发起挑战的回执")
    if len(log) < 3 or log[0].get("instance") != instance:
        raise error
    if log[-1].get("intent") == "TIMEOUT":
        log = log[:-1]
    start, receipt = log[-2], log[-1].get("receipt", {})
    battle = snapshot.get("pending_battle") or {}
    revision = task.strategy.get("revision")
    start_frame = receipt.get("frame_id")
    session = receipt.get("session_id", "")
    if (
        not revision
        or revision != snapshot.get("revision")
        or revision != log[0].get("revision")
        or snapshot.get("status") != "STOPPED"
        or snapshot.get("game_day") != task.day.isoformat()
        or snapshot.get("build", {}).get("target") != task.strategy["target"]
        or not snapshot.get("build_verified_at")
        or battle.get("stage") != task.strategy["stage"]
        or battle.get("difficulty") != task.strategy["difficulty"]
        or "after" in battle
        or start.get("intent") != "START_BATTLE"
        or start.get("scene") != "TEAM"
        or start.get("facts", {}).get("support") is not True
        or start["facts"].get("support_slot") != battle.get("support_slot")
        or start.get("frame") != start_frame
        or type(start_frame) is not int
        or len(session) != 32
        or not session.isalnum()
        or receipt.get("state") != "SENT"
        or receipt.get("action") != "reviewed_click"
        or not 0 < time.perf_counter_ns() - receipt.get("completed_ns", 0) < 900_000_000_000
    ):
        raise error
    source_path = TRACE_ROOT / "starrail" / session / f"{start_frame:06d}" / "sample.json"
    source = json.loads(source_path.read_text(encoding="utf8"))["source"]
    if (
        source["hwnd"] != hwnd
        or source["pid"] != instance["pid"]
        or source["process_started"] != instance["started"]
        or source["source"] != "WGC"
        or source["session_id"] != session
        or source["frame_id"] != start_frame
        or source["ready_ns"] > receipt["completed_ns"]
    ):
        raise error
    stage = next((row["facts"] for row in reversed(log) if row.get("intent") == "OPEN_TEAM"), {})
    runs = battle.get("runs", 1)
    done = completed_runs(snapshot["battles"])
    if (
        stage.get("stage") != battle["stage"]
        or stage.get("power") != battle.get("before")
        or type(runs) is not int
        or not 1 <= runs <= 5
        or done + runs > task.limit
        or stage.get("cost") != 40 * runs
        or stage.get("runs") != runs
        or battle.get("cost", 40) != stage.get("cost")
        or (runs > 1 and done + runs > snapshot.get("planned_runs", 0))
    ):
        raise error
    task.snapshot = {
        k: v for k, v in snapshot.items() if k not in ("updated_at", "status", "message")
    }
    task.runs = done + runs
    task.snapshot.update(
        resume_only=True,
        events=snapshot.get("events", []),
        restarts=snapshot.get("restarts", 0),
        decisions=snapshot.get("decisions", []),
    )
    task.origin = battle.get("origin", "侵蚀隧洞")
    task.phase = "battle"


async def execute(profile, task, processor, instance, args, check_stop):
    journal = TRACE_ROOT.parent / f"route-{uuid4().hex}.jsonl"

    def event(**fields):
        if args.record:
            with journal.open("a", encoding="utf8") as out:
                print(json.dumps(fields, ensure_ascii=False), file=out)

    def sent(receipt):
        task.snapshot["last_receipt"] = asdict(receipt)
        event(receipt=task.snapshot["last_receipt"])
        inspection.emit("receipt", data=task.snapshot["last_receipt"])

    def report(obs, step=None):
        intent = step.intent if step else "TIMEOUT"
        if step and step.command:
            task.snapshot["pending_action"] = intent
        elif step and step.intent == "COMPLETE":
            task.snapshot.pop("pending_action", None)
        task.snapshot["last_observation"] = dict(
            scene=obs.scene,
            issues=obs.issues,
            frame_id=obs.frame.frame_id,
            session_id=obs.frame.session_id,
        )
        path = record_frame(obs.frame) if args.record else None
        info = dict(
            frame=obs.frame.frame_id,
            phase=task.phase,
            scene=obs.scene,
            intent=intent,
            issues=obs.issues,
            reason=step.reason if step else "",
        )
        if path:
            info["sample"] = str(path.parent.relative_to(TRACE_ROOT.parent))
        event(
            **info, facts=obs.facts, box=step.command.box_client if step and step.command else None
        )
        inspection.emit("step", obs.frame, info=info, command=step.command if step else None)
        output(**info)
        publish(task.snapshot, "RUNNING", intent)

    if args.record:
        journal.parent.mkdir(parents=True, exist_ok=True)
        inspection.emit("journal", path=journal, selection=task.snapshot.get("selection", {}))
        output(journal=str(journal))
        event(
            instance=instance,
            revision=task.strategy.get("revision"),
            trial=task.trial,
            max_runs=task.limit,
            build_first=task.build_first,
            inspect_build=task.inspect_build,
            batch_cavern=task.batch_cavern,
        )
    check_stop()
    with (
        VisualInterface(
            profile,
            fps=5 if inspection.enabled() else 2,
            reference_1080=True,
        ) as camera,
        InputController(profile, allow_elevation=args.allow_elevation) as control,
    ):
        first = camera.capture()
        if (
            first.window.pid != instance["pid"]
            or identity(profile, first.window.pid) != instance
            or first.window.monitor != profile.monitor
            and profile.monitor.startswith("DISPLAY")
        ):
            raise LaunchError("STALE_WINDOW", "采集实例或目标显示器不一致")
        # Let loading finish in the background. Request focus only on an expected scene.
        waits = dict(WAITS)
        if inspection.enabled():
            waits.update(
                {k: (max(seconds, 35), expected) for k, (seconds, expected) in WAITS.items()}
            )
        if task.phase == "battle":
            waits[None] = (60, {"BATTLE_RESULT"})
        intercept = None
        if not (task.refresh_only or task.trial or args.resume_battle):
            from version_manager.starrail import installed

            def guard():
                check_stop()
                if game_day(task.clock()) != task.day:
                    raise LaunchError("DAY_CHANGED", "签到时游戏日已变更")

            def checkpoint():
                publish(task.snapshot, "RUNNING", "CHECK_SIGNIN")

            version = None
            if args.record or (TRACE_ROOT.parent / "starrail" / "daily-v1.json").is_file():
                version = installed(profile.executable)
            menu = MenuRewards(
                "starrail",
                version,
                task.snapshot,
                camera.capture,
                control,
                checkpoint,
                guard,
                record=args.record,
            )

            def intercept(frame, scene):
                if task.phase not in ("entry", "world"):
                    return False
                return menu.signin(frame, scene)

        return await run_task(
            task,
            camera,
            processor,
            control,
            timeout=35 if inspection.enabled() else 12,
            max_steps=320,
            intercept=intercept,
            waits=waits,
            report=report,
            failure=report,
            check_stop=check_stop,
            sent=sent,
            focus_result=lambda f: control.request_foreground(f, via_helper=args.allow_elevation),
        )


def main(argv=None, *, cancel=None, provider=None):
    # Tiny glyph matrices do not warrant a thread pool per CPU core.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OPENCV_FOR_THREADS_NUM", "1")
    parser = argparse.ArgumentParser(
        description="星铁每日实训、培养快照、隧洞、好友和新遗器、勋礼核对"
    )
    parser.add_argument("--strategy", type=Path, help="手动覆盖自动选本")
    parser.add_argument(
        "--primary", action="store_true", help="本次使用主屏，4K 全屏按 1080p 识别，保留原配置"
    )
    parser.add_argument(
        "--demo-default", action="store_true", help="录制使用默认策略，不重读培养档案"
    )
    parser.add_argument(
        "--local-only", action="store_true", help="忽略外部方案，按成功历史与本地默认选本"
    )
    parser.add_argument("--account", default="starrail", help="本地账号别名，切换账号时应更换")
    parser.add_argument(
        "--force-check", action="store_true", help="即使缓存已完成也重新核实，不强制挑战"
    )
    parser.add_argument(
        "--relic-model",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "models/starrail/relic-v1.npz",
    )
    parser.add_argument(
        "--guide-model",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "models/starrail/guide-v2.npz",
    )
    parser.add_argument("--execute", action="store_true", help="允许前台输入和按计划消耗开拓力")
    launch = parser.add_mutually_exclusive_group()
    launch.add_argument("--launch", action="store_true", help="启动新游戏实例并在本次结束时关闭")
    launch.add_argument(
        "--launch-if-needed", action="store_true", help="复用现有实例，只关闭本轮新开的游戏"
    )
    parser.add_argument(
        "--launcher-run", type=UUID, help="由 Launcher 管理，输入管道关闭时停止操作"
    )
    parser.add_argument("--refresh-build", action="store_true", help="只读取培养目标、面板和装备")
    parser.add_argument("--allow-elevation", action="store_true")
    parser.add_argument("--record", action="store_true", help="本地记录依据帧及输入回执")
    parser.add_argument(
        "--resume-battle", type=Path, help="用同一实例最近的开战回执续接结算，不允许再次开战"
    )
    parser.add_argument("--trial", action="store_true", help="明确执行一次专项测试，即使活跃度已满")
    parser.add_argument("--max-runs", type=int, default=5, choices=range(6))
    args = parser.parse_args(argv)
    args.queue_cancel = cancel
    if (args.launch or args.launch_if_needed or args.launcher_run) and not args.execute:
        parser.error("启动游戏或连接 Launcher 需要 --execute")
    if args.refresh_build and args.trial:
        parser.error("更新培养不能和专项挑战同时使用")
    if args.resume_battle and (
        not args.execute or args.launch or args.launch_if_needed or args.trial or args.refresh_build
    ):
        parser.error("结算续接只用于已在运行的游戏，需要 --execute 且不允许 --trial")
    if not args.execute:
        task = prepare(args)
        profile = load_profile("starrail")
        if args.primary:
            profile = profile.manual()
        processor = VisualProcessor(model=args.relic_model, guide=args.guide_model)
        with VisualInterface(profile, fps=2, reference_1080=True) as camera:
            obs = asyncio.run(processor.process(camera.capture()))
            output(
                scene=obs.scene, facts=obs.facts, issues=obs.issues, preview=task.step(obs).intent
            )
            return 0
    try:
        with windows.launch_lock("starrail.daily"):
            return start_daily(args, provider=provider)
    except LaunchError as exc:
        output(
            state="STOPPED", error="已有星铁任务在运行" if exc.code == "LAUNCH_BUSY" else str(exc)
        )
        return 1


def prepare(args, root=ROOT, clock=None, provider=None, *, version=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    quick_demo = getattr(args, "demo_default", False) and not (
        args.refresh_build or args.trial or args.resume_battle or args.strategy
    )
    full = version is not None and not (
        quick_demo or args.trial or args.refresh_build or args.resume_battle
    )
    strategy, selection = choose(
        root,
        clock(),
        args.account,
        override=args.strategy,
        local_only=args.local_only or full or args.refresh_build,
        provider=None if full else provider,
        default_only=quick_demo,
    )
    if args.trial or args.refresh_build:
        selection["source"] = "trial" if args.trial else "build"
        selection["reason"] = "专项联测" if args.trial else "只更新培养，不挑战"
    task = DailyRoute(
        strategy,
        max_runs=args.max_runs,
        trial=args.trial,
        refresh_only=args.refresh_build,
        now=clock,
        build_first=not args.resume_battle,
        feedback_dir=root / "feedback",
    )
    if quick_demo:
        task.inspect_build = False
        task.snapshot["build_skipped"] = "demo_default"
    task.snapshot.update(selection=selection, account=args.account)
    if full:
        from .growth import RailPlanning

        task.inspect_build = False
        task.planning = RailPlanning(
            root,
            args.account,
            version,
            task,
            provider,
            local_only=args.local_only,
            override=args.strategy,
        )
        if task.planning.job:
            selection.update(source="planning", reason="启动时并行制定养成方案")
    return task


def start_daily(args, root=ROOT, clock=None, provider=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    day = game_day(clock())
    snapshot = dict(
        run_id=(args.launcher_run or uuid4()).hex,
        game_day=day.isoformat(),
        mode="build" if args.refresh_build else "daily",
        trial=args.trial,
        selection=dict(source="manual", reason="启动检查", account=args.account),
    )
    previous = load(root / "daily.json")
    if (
        previous.get("account") == args.account
        and previous.get("game_day") == day.isoformat()
        and previous.get("rewards", {}).get("pending")
        and not args.refresh_build
    ):
        message = "上一轮奖励操作未核实，请先复核当日记录"
        publish(snapshot, "STOPPED", message, root, run_only=True)
        output(state="STOPPED", error=message)
        return 1
    if not (
        args.force_check or args.refresh_build or args.trial or args.resume_battle
    ) and skip_today(load(root / "history.json"), day, args.account):
        snapshot["selection"].update(source="skip", reason="本游戏日实训及勋礼已核实")
        publish(snapshot, "COMPLETE", "今日已完成，未启动游戏", root, run_only=True)
        output(state="COMPLETE", skipped=True)
        return 0
    try:
        from version_manager.starrail import installed

        profile = load_profile("starrail")
        version = (
            None
            if (args.trial or args.resume_battle or getattr(args, "demo_default", False))
            else installed(profile.executable)
        )
        task = prepare(args, root, clock, provider, version=version)
        if args.refresh_build and version:
            task.snapshot["version"] = {"installed_version": version}
        task.snapshot["run_id"] = snapshot["run_id"]
        snapshot = task.snapshot
    except (LaunchError, OSError, ValueError) as exc:
        publish(snapshot, "STOPPED", str(exc), root, run_only=True)
        output(state="STOPPED", error=str(exc))
        return 1
    use_primary = getattr(args, "primary", False) or profile.monitor == "primary"
    manager = Manager.for_display(profile) if use_primary else Manager(profile)
    return run_session(args, task, manager.p, manager)


def run_session(args, task, profile, manager):
    cancel = getattr(args, "queue_cancel", None) or Event()
    worker = psutil.Process()
    if args.launcher_run and getattr(args, "queue_cancel", None) is None:
        Thread(target=watch_launcher, args=(cancel,), daemon=True).start()

    def check_stop():
        if cancel.is_set():
            raise LaunchError("CANCELLED", "启动器已请求停止")

    def launch_checked():
        result = manager.launch(cancel=cancel)
        if result.get("version"):
            task.snapshot["version"] = result["version"]
        return result

    instance = None
    owned = running = False
    task.snapshot.update(
        run_id=task.snapshot.get("run_id") or (args.launcher_run or uuid4()).hex,
        worker_pid=worker.pid,
        worker_started=worker.create_time(),
    )
    error_code = None
    try:
        publish(task.snapshot, "RUNNING", "STARTING", run_only=True)
        check_stop()
        processor = VisualProcessor(model=args.relic_model, guide=args.guide_model)
        check_stop()
        current = manager.status()
        if args.launch and current["state"] != "NOT_RUNNING":
            raise LaunchError("ALREADY_RUNNING", "请单独使用关联模式，保留当前游戏")
        if args.launch or (
            args.launch_if_needed and current["state"] in ("NOT_RUNNING", "WAITING_WINDOW")
        ):
            publish(task.snapshot, "RUNNING", "LAUNCH", run_only=True)
            check_stop()
            current = launch_checked()
            owned = current.get("action") == "launched"
            if args.launch and not owned:
                raise LaunchError("NOT_LAUNCHED", "未启动专属测试实例")
        if current.get("pid"):
            instance = identity(profile, current["pid"])
            output(instance=instance)
        check_stop()
        if current["state"] != "ON_TARGET" or not instance:
            raise LaunchError("NOT_READY", "星铁未在目标屏幕就绪  ·  " + current["state"])
        if args.resume_battle:
            log = [
                json.loads(line)
                for line in args.resume_battle.read_text(encoding="utf8").splitlines()
            ]
            worker_info = {k: task.snapshot[k] for k in ("run_id", "worker_pid", "worker_started")}
            resume_result(task, read()[0], log, instance, current["hwnd"])
            task.snapshot.update(worker_info)
        publish(task.snapshot, "RUNNING", "READY", run_only=True)
        running = True
        while True:
            if task.planning:
                from version_manager.starrail import installed

                if installed(profile.executable) != task.planning.store.version:
                    raise LaunchError("VERSION_CHANGED", "启动后版本已变化，请重新规划")
            done = asyncio.run(execute(profile, task, processor, instance, args, check_stop))
            if done.intent != "NETWORK_FAILURE":
                break
            check_stop()
            task.event("NETWORK_ERROR", done.reason)
            if inspection.enabled():
                raise LaunchError("NETWORK_FAILURE", done.reason)
            if not owned:
                raise LaunchError("NOT_OWNED", "保留手动启动的实例，请检查网络")
            if task.snapshot["restarts"] >= 3:
                raise LaunchError("RETRIES_EXHAUSTED", "网络重启三次仍失败，请检查网络")
            if (
                task.closing_build
                or task.phase in ("battle", "drops")
                or task.snapshot.get("resume_only")
                or task.snapshot.get("pending_action")
                in ("VACATE_LAST", "PICK_FRIEND", "SWAP_FRIEND", "CONFIRM_SWAP")
                or task.pending
            ):
                raise LaunchError("UNCONFIRMED", "断网前的领取、编队或战斗结果未核实，禁止自动重发")
            task.snapshot["restarts"] += 1
            task.event("RESTART", f"网络重启第 {task.snapshot['restarts']} / 3 次")
            publish(task.snapshot, "RUNNING", "RESTART")
            if (
                manager.status().get("pid") != instance["pid"]
                or identity(profile, instance["pid"]) != instance
            ):
                raise LaunchError("STALE_WINDOW", "重启前实例身份已变化")
            manager.close(expected_pid=instance["pid"])
            owned, instance = False, None
            if cancel.wait(2 ** (task.snapshot["restarts"] - 1)):
                check_stop()
            if game_day(task.clock()) != task.day or manager.status()["state"] != "NOT_RUNNING":
                raise LaunchError("RESTART_BLOCKED", "游戏日已变化或存在新实例，停止重启")
            check_stop()
            current = launch_checked()
            owned = current.get("action") == "launched"
            if owned and current.get("pid"):
                instance = identity(profile, current["pid"])
            check_stop()
            if not instance or current["state"] != "ON_TARGET":
                raise LaunchError("NOT_READY", "重启时未核实专属窗口")
            task.reenter()
            check_stop()
        if task.snapshot["restarts"] and done.intent == "COMPLETE":
            task.event("RECOVERED", "网络恢复，已核实结果")
        status, reason = done.intent, done.reason
        if status == "COMPLETE" and "rewards" in task.snapshot:
            extra = rewards(task.snapshot)
            if extra["signin"] == "unchecked":
                extra["signin"] = "unverified"
                flag_reward(extra, "signin_not_observed")
            task.snapshot["core_verified"] = True
            if extra["review"]:
                status, reason = "REVIEW", "已核实实训及勋礼，活动签到待复核"
    except (Exception, KeyboardInterrupt) as exc:
        error_code = getattr(exc, "code", None) or type(exc).__name__
        status = "CANCELLED" if getattr(exc, "code", None) == "CANCELLED" else "STOPPED"
        reason = str(exc) or type(exc).__name__
    try:
        if (
            owned
            and instance
            and inspection.enabled()
            and not task.snapshot.get("core_verified")
            and status != "COMPLETE"
        ):
            if cancel.is_set() or inspection.review(reason) != "next":
                owned = False
        if owned and instance:
            current = manager.status()
            if (
                current.get("pid") == instance["pid"]
                and identity(profile, instance["pid"]) == instance
            ):
                manager.close(expected_pid=instance["pid"])
            final = manager.status()
            output(final_status=final["state"])
            if final.get("pid"):
                raise LaunchError("STILL_RUNNING", "游戏实例已变化或尚未退出")
    except Exception as exc:
        status, reason = "STOPPED", (reason + "  " if reason else "") + "收尾失败  " + str(exc)
    target = task.snapshot.get("build", {}).get("target")
    if task.snapshot.get("rewards", {}).get("pending"):
        flag_reward(task.snapshot["rewards"], "pending_reward")
    if running and "agent_review" not in task.snapshot:
        review = reason if status in ("STOPPED", "REVIEW") else ""
        if status == "COMPLETE" and task.refresh_only and target != task.strategy["target"]:
            review = "目标已更新，等待 AI 制定新策略"
        if review:
            facts = dict(
                task.snapshot.get("last_observation", {}),
                target=target,
                mode=task.snapshot["mode"],
                phase=task.phase,
                game_day=task.snapshot["game_day"],
            )
            try:
                task.snapshot["agent_review"] = _with_feedback(
                    dict(decision="REVIEW", feedback=review),
                    "route",
                    task.strategy,
                    facts,
                    task.clock(),
                    task.feedback_dir,
                )
            except OSError:
                task.snapshot["agent_review"] = dict(decision="REVIEW", feedback=review)
    if status in ("STOPPED", "REVIEW"):
        task.event(error_code or status, reason)
    publish(task.snapshot, status, reason, run_only=not running)
    output(
        state=status,
        reason=reason,
        claims=task.snapshot["claims"],
        battles=task.snapshot["battles"],
        rewards=task.snapshot.get("rewards"),
    )
    return 0 if status == "COMPLETE" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    sys.exit(main())
