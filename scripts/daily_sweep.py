"""Live launcher worker. Dry inventory without --execute. Closing stdin requests cleanup."""

from __future__ import annotations

import argparse
import json
from contextlib import contextmanager, nullcontext
from datetime import date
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


def inspect(game, *, disc_demo=False):
    """No launch, capture, network, or state writes."""
    p = load_profile(game)
    if game == "genshin":
        from scripts.check_daily import check_genshin
        from scripts.run_field import installed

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
    else:
        required = [base / game / "field-calibration"]
    if any(not f.exists() for f in required):
        raise LaunchError("MISSING_MODEL", "缺少本地模型或训练样本")
    return p


class Live:
    def __init__(self, cancel, demo=None, *, terra=False, terra_session=None, record=False):
        self.terra_session = terra_session
        self.terra = terra and not demo
        self.demo = demo
        # Recording is independent of planning. Never select the demo policy
        # merely to retain supervision evidence from a regular run.
        self.record = bool(record or self.terra or demo)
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
        profile = inspect(game, disc_demo=bool(self.demo))
        self.manager = Manager(profile, advance_wuthering=True)
        state = self.manager.status()
        if state["state"] != "NOT_RUNNING":
            if not state.get("pid"):
                raise LaunchError("STATUS", state.get("message") or state["state"])
            self.preserved = True
            return "skipped", "已在运行，保留原窗口"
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
        )
        try:
            remaining, _ = Journal(ROOT / "state" / "field", game, ACCOUNT).prepare(
                day, args.budget
            )
        except Review as exc:
            if str(exc) == "already_verified":
                return "skipped", "今日已核实完成"
            return "review", "上次动作尚未核实"
        planning = None
        args.demo_default = bool(self.demo)
        if game == "wuthering" and not self.demo and not self.proposal:
            from apps.wuthering.growth import WavePlanning

            if self.terra:
                from apps.terra import Terra

                args.advisor = Terra.configured(
                    "live", cancel=self.cancel, session=self.terra_session
                )
            planning = WavePlanning(
                ROOT / "state" / game,
                ACCOUNT,
                day,
                remaining,
                provider=getattr(args, "advisor", None),
            )
        start = planning.starting() if planning else nullcontext()
        supervisor = None
        if game == "wuthering":
            from apps.recovery import Supervisor

            supervisor = args.supervisor = Supervisor(
                game, getattr(args, "advisor", None), owned=True
            )
        with start:
            while True:
                try:
                    with self.owned(p, update) as w:
                        try:
                            return self._field_run(args, w, update, login, live, planning)
                        finally:
                            if supervisor:
                                self.hold_owned = supervisor.preserve
                                if planning:
                                    supervisor.archive(planning.startup_record)
                except LaunchError:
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
                    update(f"Terra 确认登录重启 {supervisor.restarts}/3")

    def _field_run(self, args, w, update, login, live, planning):
        from apps.field_routine import Review

        def ready(port, guard):
            if port.owner != (w.pid, w.hwnd, w.process_started):
                raise Review("instance_changed")
            update("等待进入世界 · 如有登录确认请处理")
            login(port, guard)

        def progress(r):
            selected = (r.get("selection") or {}).get("stage", "签到与每日")
            action = r.get("pending") or "复核进度"
            last = (r.get("events") or [{}])[-1]
            multiple = " · 双倍" if last.get("multiplier") == 2 else ""
            update(f"{selected} · {action}{multiple} · 已消耗 {r['spent']}")

        r = live(
            args,
            check=self.check,
            progress=progress,
            ready=ready,
            farm=True,
            proposal=self.proposal,
            planning=planning,
        )
        ok = r["stop"] == "finish" and r["daily"] and not r["pending"]
        reason = "每日已核实" if ok else ("每日已领 · " if r["daily"] else "") + str(r["stop"])
        failure = r.get("failure")
        if failure:
            reason += " · " + (failure["action"] or "观察") + " · " + failure["detail"]
            if r["pending"]:
                reason += " · 动作未核实，暂停重发"
        if self.demo and not ok and not r["daily"]:
            self.demo.review(reason)
        return ("done" if ok else "review"), f"{reason} · 已消耗 {r['spent']}"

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
        from apps.sweep_routes import restore_preset, training
        from apps.zzz import daily, simulator
        from apps.zzz.controller import campaign_result, reward_text
        from apps.zzz.monitor import Monitor, check_entries
        from apps.zzz.strategy import EXPERIENCE
        from visual_processing.levels.zzz import VERSION

        day = game_day(OFFSET)
        try:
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
            if self.terra and old.get("spent"):
                return "review", "普通队列已有当日扣电，需核实剩余预算后再切换执行器"
        monitor = Monitor(daily.STATE, ACCOUNT, VERSION)
        current = monitor.view().get("current") or {}
        if current.get("day") == day:
            if current.get("node") == "A7":
                return campaign_result(current, previous=True)
            if current.get("spent") or current.get("rounds") or current.get("observed"):
                return "review", "当日已有部分清电记录，需先核实余额与预算"
        if self.terra:
            from apps.terra import Terra
            from apps.zzz.live_v2 import experiment

            self.check()
            update("Terra 并行规划 · 日常、清电与训练目标复核")
            provider = Terra.configured("live", cancel=self.cancel, session=self.terra_session)
            result = experiment(full=True, account=ACCOUNT, provider=provider)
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
                if self.demo:
                    return self.discs(p, owner, root, version, guard, update, status)
                update("选择调查专项 · 核对四波预设与电量")

                def toggled():
                    status["restore_random"] = True
                    daily.save(status)

                temporary = self.proposal and self.proposal.get("temporary_preset")
                try:
                    training(
                        p,
                        owner,
                        root,
                        version,
                        guard,
                        toggled=toggled if temporary else None,
                    )
                    while status["spent"] + 100 <= 300:
                        guard()
                        update(f"调查专项 · 第 {1 + status['spent'] // 100} 场")

                        def before_start():
                            guard()
                            status["farm_pending"] = True
                            daily.save(status)

                        r = simulator.run(
                            p,
                            owner,
                            daily.MODEL / "team.json",
                            root / "sweep" / uuid4().hex,
                            context={
                                "farm": True,
                                "external": EXPERIENCE if self.proposal else None,
                                "account": ACCOUNT,
                                "target": None,
                                "day": date.fromisoformat(day),
                                "budget": 100,
                            },
                            mode="production",
                            check=guard,
                            before_start=before_start,
                        )
                        if not (r.get("settled") and r.get("returned") and r.get("rewards")):
                            raise LaunchError("RECEIPT", "结算待确认")
                        status.update(farm_pending=False, spent=status["spent"] + 100)
                        daily.save(status)
                        if not r.get("next_ready"):
                            break
                finally:
                    if status.get("restore_random") and not self.cancel.is_set():
                        update("核对并恢复原有随机预设")
                        try:
                            restore_preset(p, owner, root, version, guard)
                        except LaunchError as exc:
                            raise LaunchError(
                                "PRESET_REVIEW", "随机预设尚未确认恢复，请复核"
                            ) from exc
                        status["restore_random"] = False
                        daily.save(status)
                status["farm_finished"] = True
                review = daily.rewards(status)["review"]
                status["state"] = "REVIEW" if review else "COMPLETE"
                detail = f"{reward_text(status)} · 调查专项已消耗 {status['spent']} 电量"
                return ("review" if review else "done"), detail + (
                    " · 签到或城募待复核" if review else ""
                )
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
        "--terra", action="store_true", help="普通队列内的星铁、鸣潮、绝区零使用本机 Terra 会话"
    )
    args = cli.parse_args()
    if args.terra_session and not args.terra:
        cli.error("--terra-session 需要 --terra")
    if args.terra and (args.demo or not args.execute):
        cli.error("--terra 仅适用于正式队列")
    if args.lineup and not args.demo:
        cli.error("--lineup 仅用于 --demo")
    games = DEMO_LINEUPS[args.lineup or DEFAULT_LINEUP] if args.demo else tuple(GAMES)
    if not args.execute:
        for game in games:
            print(inspect(game, disc_demo=args.demo).name)
        return
    cancel = Event()

    Thread(target=watch_launcher, args=(cancel,), daemon=True).start()

    def notify(raw):
        print(PREFIX + raw, flush=True)

    with windows.launch_lock("launcher.sweep"):
        if not args.demo:
            worker = Live(
                cancel, terra=args.terra, terra_session=args.terra_session, record=args.record
            )
            run_queue(worker, cancel, notify, games=games)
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
