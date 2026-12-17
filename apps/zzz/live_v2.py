"""ZZZ VP v2 -> local IA -> single-frame input. Opt-in experiment only."""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from uuid import uuid4

from dataset_paths import DATASET
from apps.menu_rewards import MenuRewards, review, rewards
from apps.vision_events import VisionEvents
from apps.vision_triage import Assessment, step
from ext_intf import LaunchError, Manager, WindowManager, load_profile, windows
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.frame_capture import _geometry, _identity
from ext_intf.reference import model_view, target_matches
from visual_processing import VisualProcessor
from visual_processing.levels.zzz import VERSION
from visual_processing.stream import ObservationStream

from . import vision_policy
from .controller import reward_source
from .daily import STATE, installed
from .submachines import LocalAgent

ASSETS = DATASET
BASE = ASSETS / "zzz"
LEDGER = STATE / "live-v2.json"
RUNS = ASSETS / "zzz-v2"
LIMIT = {"daily": 38, "material": 36, "disc": 42}


def check_window(owner, f):
    w = f.window
    if f.origin != "WGC" or w.game != "zzz" or _identity(w) != _identity(owner):
        raise LaunchError("INSTANCE_CHANGED", "只允许当前绝区零实机实例")
    if (
        w.monitor != owner.monitor
        or not model_view(f)
        or w.window_mode != "fullscreen_like"
        or w.is_minimized
        or _geometry(w) != _geometry(owner)
        or w.display_key != owner.display_key
    ):
        raise LaunchError("LAYOUT_CHANGED", "全屏布局已变化")


def bind(agent, owner, o, proposal):
    """Never deserialize an action. The only authority is this live IA offer."""
    f = o.frame
    check_window(owner, f)
    offer = agent.offer
    if (
        not offer
        or offer[0] is not o
        or offer[1] is not proposal
        or agent.workflow.current != agent.route
        or agent.reason
        or not f.input_ready
        or not f.window.is_foreground
    ):
        raise LaunchError("INVALID_OFFER", "提案已失效或窗口不可操作")
    loc = agent.workflow.locator
    if (
        loc.blocked
        or loc.session != ("WGC", f.session_id)
        or (loc.frame_id, loc.at) != (f.frame_id, f.captured_ns)
        or loc.after >= loc.at
    ):
        raise LaunchError("STALE_FRAME", "控制提案与最新观测不符")
    cmd = Command.for_frame(f, proposal.operation, proposal.box)
    cmd.point(f)
    return cmd


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def check_pending():
    for p in (LEDGER, STATE / "latest.json", STATE / "sweep.json"):
        if not p.exists():
            continue
        row = json.loads(p.read_text(encoding="utf8"))
        if (
            (p == LEDGER and row.get("state") == "running")
            or row.get("farm_pending")
            or row.get("pending")
            or row.get("rewards", {}).get("pending")
        ):
            raise LaunchError("PENDING", "上次动作未复核，禁止重发")


class Evidence:
    """A bounded queue keeps compression off the control path."""

    def __init__(self, folder, pool):
        self.events = VisionEvents(folder)
        self.pool = pool
        self.jobs = deque()
        self.levels = Counter()
        self.scenes = Counter()
        self.times = []
        self.pipeline = []

    def record(self, item, loc, **handling):
        while self.jobs and (len(self.jobs) >= 5 or self.jobs[0].done()):
            self.jobs.popleft().result()
        o = item.observation
        d = item.decision
        detail = dict(
            node=loc.node,
            status=loc.status,
            reason=loc.reason,
            fps=item.request.fps,
            attempts=loc.attempts,
            **handling,
        )
        self.levels[o.detail] += 1
        self.scenes[o.scene] += 1
        self.times.append((o.detail, o.elapsed_ms))
        f = o.frame
        self.pipeline.append(
            (
                (f.ready_ns - item.started_ns) / 1e6,
                f.resize_ns / 1e6,
                (item.ready_ns - item.started_ns) / 1e6,
                (f.captured_ns - item.started_ns) / 1e6,
                (f.ready_ns - f.captured_ns) / 1e6,
                (item.ready_ns - f.captured_ns) / 1e6,
            )
        )
        assessment = Assessment(o, (step(o, d),), d)
        self.jobs.append(self.pool.submit(self.events.record, assessment, handling=detail))

    def finish(self):
        import numpy as np

        while self.jobs:
            self.jobs.popleft().result()
        self.events.finish()
        return {
            "frames": len(self.times),
            "levels": dict(self.levels),
            "scenes": dict(self.scenes),
            "kept": self.events.kept,
            "merged": self.events.repeated,
            "pipeline_ms": {
                label: np.round(np.percentile(values, [50, 95]), 3).tolist()
                for label, values in zip(
                    (
                        "capture",
                        "resize",
                        "capture_through_vp",
                        "wait_for_source",
                        "source_to_raw",
                        "source_through_vp",
                    ),
                    zip(*self.pipeline),
                )
            },
            "latency_ms": {
                level: np.round(
                    np.percentile([ms for k, ms in self.times if k == level], [50, 95]),
                    2,
                ).tolist()
                for level in self.levels
            },
        }


class Live:
    def __init__(self, profile, owner, folder, status):
        self.profile, self.owner, self.folder, self.status = (
            profile,
            owner,
            folder,
            status,
        )
        self.stop_at = time.monotonic() + 600
        self.after = 0
        self.focused = False
        self.journal = None

    def persist(self):
        # The run summary is a final snapshot. Only the interlock needs
        # synchronous updates while a capture session is open.
        save(LEDGER, self.status)

    def prepare(self, row):
        """Record before emit. A crashed running ledger always blocks restart."""
        start = time.perf_counter_ns()
        if self.journal is None:
            self.persist()
        else:
            data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf8")
            if self.journal.write(data) != len(data):
                raise LaunchError("JOURNAL_FAILED", "未能完整保存动作记录，停止输入")
        row["write_ms"] = round((time.perf_counter_ns() - start) / 1e6, 3)
        self.check()
        row["age_at_dispatch_ms"] = round(
            (time.perf_counter_ns() - row["command"]["captured_ns"]) / 1e6, 3
        )

    def check(self):
        if (self.folder / "stop").exists() or time.monotonic() >= self.stop_at:
            raise LaunchError("STOPPED", "人工停止或联测达到时限")

    def run(self, vp, route, ctrl):
        # Farming is never inferred from daily completion. The caller chooses
        # one separate experiment, at most one paid stage per invocation.
        agent = LocalAgent(BASE, route, budget=60 if route == "disc" else None)
        stats = self.status.setdefault("runs", {}).setdefault(route, {"actions": []})
        self.status["active"] = route
        self.persist()
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            ObservationStream(self.profile, vision_policy, processor=vp) as stream,
        ):
            log = Evidence(self.folder / route, pool)
            try:
                with (self.folder / route / "prepared.jsonl").open("xb", buffering=0) as journal:
                    self.journal = journal
                    self.drive(agent, stats, stream, ctrl, log)
                stats["verified"] = True
            finally:
                self.journal = None
                stats.update(log.finish(), replaced=stream.replaced)
                self.persist()

    def drive(self, agent, stats, stream, ctrl, log):
        route = agent.route
        actions = stats["actions"]
        locator = agent.workflow.locator
        before = receipt = None
        stale = 0
        last = None
        deadline = time.monotonic() + 130

        def read_menu():
            self.check()
            frame = stream.take(
                after_ns=time.perf_counter_ns(), timeout=6, max_age_ms=750
            ).observation.frame
            check_window(self.owner, frame)
            return frame

        menu = (
            MenuRewards(
                "zzz",
                VERSION,
                self.status,
                read_menu,
                ctrl,
                self.persist,
                self.check,
                record=False,  # The v2 event writer already owns these images.
            )
            if route == "daily"
            else None
        )
        while time.monotonic() < deadline:
            self.check()
            item = stream.take(after_ns=self.after, timeout=8, max_age_ms=700)
            o = item.observation
            f = o.frame
            check_window(self.owner, f)
            if not f.input_ready:
                agent.previous = None
                continue
            if not f.window.is_foreground:
                agent.previous = None
                if self.focused or receipt:
                    raise LaunchError("NOT_FOREGROUND", "目标已失去焦点")
                ctrl.request_foreground(f, via_helper=True)
                self.focused = True
                self.after = time.perf_counter_ns()
                continue
            if receipt:
                validate_after(receipt, before, f)
            loc = locator.observe(o, item.decision)
            # Hold the detailed request during unresolved pages. Drop the
            # override when a reliable scene determines the next rate again.
            stream.request(
                vision_policy.DETAIL
                if loc.status in ("retry", "watch") or (o.scene == "UNKNOWN" and o.detail == "L3")
                else None
            )
            stats["last"] = {
                "scene": o.scene,
                "frame": f.frame_id,
                "node": loc.node,
                "status": loc.status,
                "reason": loc.reason,
                "attempts": loc.attempts,
            }
            if (loc.node, o.scene, loc.attempts) != last:
                last = (loc.node, o.scene, loc.attempts)
                print(
                    route,
                    f.frame_id,
                    o.detail,
                    o.scene,
                    loc.status,
                    loc.reason,
                    flush=True,
                )
            checked = time.perf_counter_ns()
            if menu and menu.signin(f, o.scene):
                log.record(item, loc, detour="signin")
                agent.previous = None
                self.after = time.perf_counter_ns()
                continue
            if time.perf_counter_ns() - checked > 500_000_000:
                log.record(item, loc, detour="slow_menu_check")
                agent.previous = None
                self.after = time.perf_counter_ns()
                continue
            prior = agent.previous
            proposal = agent.observe(o, loc)
            done = agent.workflow.current == "A7"
            handling = {"proposal": asdict(proposal) if proposal else None}
            if prior is not None and (proposal or done):
                handling["basis"] = prior.frame.frame_id
            if agent.reason:
                log.record(item, loc, error=agent.reason)
                raise LaunchError("LOCAL_REVIEW", agent.reason + " / " + loc.reason)
            if not (proposal or done):
                log.record(item, loc, **handling)
                continue
            # Reaching a subsequent admitted proposal requires two fresh
            # matching observations. A receipt alone is never completion.
            if receipt:
                actions[-1].update(result=o.scene, result_frame=f.frame_id)
                handling["after_input"] = receipt.frame_id
                self.status.pop("pending", None)
                receipt = before = None
            if done:
                log.record(item, loc, terminal=True, **handling)
                if menu:
                    self.status.update(
                        daily_verified=True,
                        activity_reward_source=reward_source(actions),
                    )
                    if menu.report["signin"] == "unchecked":
                        menu.report["signin"] = "unverified"
                        review(menu.report, "signin_not_observed")
                    self.persist()
                    menu.city_fund(f)
                    if self.status.get("probe_menus"):
                        from .menu_probe import probe

                        probe(self, stream, ctrl, menu.hud, log, check_window)
                elif route == "disc":
                    stats.update(
                        settlements=agent.controller.rounds,
                        marks=agent.controller.history,
                        review=agent.controller.needs_review,
                    )
                else:
                    stats["materials"] = agent.controller.rewards
                self.status["farm_pending"] = False
                self.persist()
                return
            if len(actions) >= LIMIT[route]:
                raise LaunchError("ACTION_LIMIT", "动作超过联测上限")
            if route == "disc" and proposal.intent == "DISC_TRAINING":
                from .build import SUNBRINGER

                training = o.facts.get("training") or {}
                if (
                    training.get("target") != SUNBRINGER.target
                    or training.get("stage") != SUNBRINGER.stage
                ):
                    log.record(item, loc, error="target_mismatch", **handling)
                    raise LaunchError("TARGET_CHANGED", "培养目标或副本未确认")
            command = bind(agent, self.owner, o, proposal)
            row = {
                "scene": o.scene,
                "intent": proposal.intent,
                "frame": f.frame_id,
                "pair": prior.frame.frame_id,
                "command": asdict(command),
            }
            self.status["pending"] = row
            if proposal.intent in ("DISC_TEAM", "DISC_AGAIN", "YIXUAN_TEAM"):
                self.status["farm_pending"] = True
            self.prepare(row)
            try:
                receipt = ctrl.perform(f, command)
            except LaunchError as exc:
                # STALE_FRAME is pre-emit for InputOnce.Gesture only. Never
                # retry uncertain submissions, partial inputs or battle keys.
                if (
                    exc.code == "STALE_FRAME"
                    and route == "daily"
                    and proposal.operation in ("f2", "click_element", "interact", "escape")
                ):
                    stale += 1
                    self.status.pop("pending")
                    stats.setdefault("expired", []).append(row)
                    log.record(
                        item,
                        loc,
                        error=exc.code,
                        before_input=True,
                        count=stale,
                        **handling,
                    )
                    self.persist()
                    if stale <= 2:
                        agent.offer = agent.previous = None
                        self.after = time.perf_counter_ns()
                        continue
                else:
                    log.record(item, loc, error=exc.code, **handling)
                raise
            stale = 0
            row["receipt"] = asdict(receipt)
            agent.confirm(row["receipt"])
            actions.append(row)
            log.record(
                item,
                loc,
                command=asdict(command),
                receipt=asdict(receipt),
                **handling,
            )
            self.persist()
            before = f
            self.after = receipt.completed_ns
            deadline = time.monotonic() + max(35, locator.config.views[loc.node].recovery.timeout)
            print("  SENT", proposal.intent, receipt.action, flush=True)
        raise LaunchError("NO_PROGRESS", "未看到核准的下一步，未重发")


def experiment(extra=None, *, probe_menus=False, monitor=None):
    if probe_menus and extra:
        raise ValueError("menu calibration cannot farm")
    import cv2

    cv2.setNumThreads(1)
    p = load_profile("zzz")
    manager = Manager.for_display(p, monitor) if monitor else Manager(p)
    p = manager.p
    if installed(p) != VERSION:
        raise LaunchError("VERSION_CHANGED", "请重新校准绝区零版本")
    if manager.status()["state"] != "NOT_RUNNING":
        raise LaunchError("EXISTING", "不接管已打开的游戏")
    check_pending()
    vp = VisualProcessor(assets=ASSETS)
    vp.prepare("zzz")
    run_id = uuid4().hex
    folder = RUNS / run_id
    status = {
        "run_id": run_id,
        "game": "zzz",
        "version": VERSION,
        "mode": "experiment",
        "extra": extra,
        "probe_menus": probe_menus,
        "executable": str(p.executable),
        "state": "starting",
    }
    print("run", run_id, flush=True)
    # Build the scoped helper before the game starts loading its assets.
    with InputController(p, allow_elevation=True) as ctrl:
        return _run_owned(manager, vp, ctrl, folder, status)


def _run_owned(manager, vp, ctrl, folder, status):
    from datetime import datetime, timedelta, timezone

    from . import strategy

    p, extra = manager.p, status["extra"]
    owner = None
    try:
        save(LEDGER, status)
        result = manager.launch()
        if result.get("action") != "launched" or not result.get("pid"):
            raise LaunchError("NOT_OWNED", "实例不属于本轮")
        w = WindowManager(p).get_info()
        if (w.pid, w.hwnd) != (result["pid"], result["hwnd"]):
            raise LaunchError("INSTANCE_CHANGED", "启动后进程或窗口不符")
        owner = w
        if (
            result["state"] != "ON_TARGET"
            or not target_matches(w, p.monitor)
            or installed(p) != VERSION
        ):
            raise LaunchError("WRONG_DISPLAY", "未确认版本或目标全屏布局")
        status.update(
            state="running",
            pid=w.pid,
            hwnd=w.hwnd,
            process_started=w.process_started,
            monitor=w.monitor,
            selector=p.monitor,
            client_size=w.client_size,
            dpi=w.dpi,
        )
        live = Live(p, w, folder, status)
        live.run(vp, "daily", ctrl)
        if extra:
            if rewards(status)["pending"]:
                raise LaunchError("PENDING", "有未决奖励")
            if extra == "material":
                from apps.sweep_routes import training

                day = (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date()
                s = strategy.resolve(
                    farm=True,
                    target=None,
                    account="experiment",
                    version=VERSION,
                    day=day,
                    budget=100,
                    available=(strategy.EXPERIENCE,),
                )
                if not s or s.plan != strategy.EXPERIENCE:
                    raise LaunchError("NO_PLAN", "训练入口未校准")
                status["plan"] = asdict(s)
                live.persist()
                training(p, (w.pid, w.hwnd, w.process_started), BASE, VERSION, live.check)
            live.run(vp, extra, ctrl)
        status["state"] = "verified"
    except Exception as exc:  # noqa: BLE001 - persist the run even on a driver failure
        status.update(
            state="review",
            code=getattr(exc, "code", type(exc).__name__),
            message=str(exc),
        )
        print("review", status["code"], str(exc), flush=True)
        if not isinstance(exc, LaunchError):
            import traceback

            traceback.print_exc()
    finally:
        if owner:
            try:
                if manager.status()["state"] != "NOT_RUNNING":
                    current = WindowManager(p).get_info()
                    if _identity(current) != _identity(owner):
                        raise LaunchError("INSTANCE_CHANGED", "保留新窗口")
                    manager.close(expected_pid=owner.pid)
                status["closed"] = manager.status()["state"] == "NOT_RUNNING"
            except Exception as exc:  # noqa: BLE001 - keep the original error and record cleanup
                status.update(closed=False, cleanup_error=str(exc))
        save(LEDGER, status)
        save(folder / "summary.json", status)
        print(
            status["state"],
            status.get("activity_reward_source"),
            "closed",
            status.get("closed"),
            flush=True,
        )
    return 0 if status["state"] == "verified" and status.get("closed") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--monitor", choices=("primary", "secondary"))
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--probe-menus",
        action="store_true",
        help="Record F1 and F3 menus after verified daily, no reward clicks",
    )
    options.add_argument(
        "--extra",
        choices=("material", "disc"),
        help="Explicitly allow one additional 100 or 60 energy stage",
    )
    args = parser.parse_args()
    with windows.launch_lock("zzz.daily"):
        raise SystemExit(experiment(args.extra, probe_menus=args.probe_menus, monitor=args.monitor))
