"""ZZZ local IA, explicit full daily + farming runs and isolated experiments."""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from types import SimpleNamespace
from uuid import uuid4

from apps.menu_rewards import MenuRewards, review, rewards
from apps.recovery import Supervisor
from apps.vision_events import VisionEvents
from apps.vision_triage import Assessment, step
from dataset_paths import DATASET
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
from .monitor import check_entries
from .retained_patrol import finish_after_capacity
from .submachines import LocalAgent
from .supervision import RouteWatch, pending

ASSETS = DATASET
BASE = ASSETS / "zzz"
LEDGER = STATE / "live-v2.json"
MAIL_LEDGER = STATE / "mail.json"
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
    check_entries(STATE, ledger=LEDGER)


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
        self.unlogged = self.last_kept = None

    def begin(self, item, loc):
        # Keep one admitted frame until the controller submits its disposition.
        self.unlogged = (item, loc)

    def abort(self, code, pending=None):
        if self.unlogged is not None:
            item, loc = self.unlogged
            detail = {"error": code}
            if pending and pending.get("frame") == item.observation.frame.frame_id:
                detail.update(intent=pending.get("intent"), basis=pending.get("pair"))
            self.record(item, loc, **detail)

    def _write(self, assessment, detail):
        # VisionEvents owns deduplication, including any restored pair basis.
        # Only an actually emitted row can be referenced by the run summary.
        line = self.events.record(assessment, handling=detail)
        if line is not None:
            frame = assessment.observation.frame
            self.last_kept = {
                "events": f"{self.events.folder.name}/events.jsonl",
                "line": line,
                "frame": frame.frame_id,
                "session": frame.session_id,
            }

    def record(self, item, loc, **handling):
        self.unlogged = None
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
        self.jobs.append(self.pool.submit(self._write, assessment, detail))

    def finish(self):
        import numpy as np

        while self.jobs:
            self.jobs.popleft().result()
        self.events.finish()
        return {
            "frames": len(self.times),
            "last_kept": self.last_kept,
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
        self.campaign = None
        self.supervisor = Supervisor("zzz", owned=True, check=self.check)
        self.supervisor.on_change = self.publish_incidents
        self.stop_at = time.monotonic() + 600
        self.after = 0
        self.focused = False
        self.journal = None

    def publish_incidents(self):
        self.persist()
        if self.campaign:
            self.campaign.monitor.update(self.campaign.run)

    def persist(self):
        # The run summary is a final snapshot. Only the interlock needs
        # synchronous updates while a capture session is open.
        self.supervisor.archive(self.status)
        if self.campaign:
            self.supervisor.archive(self.campaign.run)
        save(MAIL_LEDGER if self.status.get("mode") == "mail_only" else LEDGER, self.status)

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
        if self.campaign:
            self.campaign.check_day()
            cancel = getattr(self.campaign, "cancel_event", None) or getattr(
                self.supervisor.advisor, "cancel", None
            )
            if cancel is not None and cancel.is_set():
                raise LaunchError("CANCELLED", "已停止队列")
        if (self.folder / "stop").exists() or time.monotonic() >= self.stop_at:
            raise LaunchError("STOPPED", "人工停止或联测达到时限")

    def run(self, vp, route, ctrl, *, batch=1, index=1):
        key = route if index == 1 else f"{route}-{index}"
        agent = LocalAgent(BASE, route, budget=60 * batch if route == "disc" else None)
        if route == "disc" and self.campaign:
            agent.controller.rules = self.campaign.run.get("screening", {}).get("rules")
            agent.controller.audit = self.campaign.run.setdefault("disc_audit", [])
            from apps.gear_research import enabled

            agent.controller.lookup_enabled = enabled(self.supervisor.advisor, "zzz")
        stats = self.status.setdefault("runs", {}).setdefault(key, {"actions": []})
        self.status["active"] = key
        self.persist()
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            ObservationStream(self.profile, vision_policy, processor=vp) as stream,
        ):
            log = Evidence(self.folder / key, pool)
            try:
                with (self.folder / key / "prepared.jsonl").open("xb", buffering=0) as journal:
                    self.journal = journal
                    self.drive(agent, stats, stream, ctrl, log)
                stats["verified"] = True
            except Exception as exc:
                stats["error"] = getattr(exc, "code", type(exc).__name__)
                log.abort(stats["error"], self.status.get("pending"))
                raise
            finally:
                self.journal = None
                stats.update(log.finish(), replaced=stream.replaced)
                self.persist()
        return stats

    def terminal_power(self, stream, last, stats):
        """Read-only retries for a fading terminal screen. Never repeat the last input."""
        from visual_processing.games.zzz_energy import pair_energy

        from .submachines import stable

        stream.request(vision_policy.DETAIL)
        o, f = last, last.frame
        cutoff = f.captured_ns
        verified_pairs = 1
        window = self.supervisor.window("select" if last.scene == "DONE" else "balance")
        for attempt in range(3):
            if attempt == 2:
                if last.scene == "DONE" and verified_pairs == 3 and not pending(self.status):
                    # No spend has started. Defer optional farming only if
                    # the actual daily page stayed positively identified.
                    stats["meter_exhausted"] = True
                    return None
                # The original terminal pair and two new pairs all failed.
                if not window.ask(
                    f,
                    "exhausted",
                    scene=o.scene,
                    expected=[last.scene],
                    pending=pending(self.status),
                    attempts=3,
                    level="L3",
                    issues=["energy_not_verified"],
                    targets={"retry": {last.scene}},
                ):
                    break
                cutoff = time.perf_counter_ns()
            self.check()
            pair = []
            for _ in range(2):
                item = stream.take(after_ns=cutoff, timeout=6, max_age_ms=700)
                o = item.observation
                f = o.frame
                check_window(self.owner, f)
                if f.captured_ns <= cutoff:
                    raise LaunchError("STALE_FRAME", "电量复核帧未更新")
                if not f.input_ready or not f.window.is_foreground:
                    raise LaunchError("NOT_FOREGROUND", "复核电量时失去焦点")
                cutoff = f.captured_ns
                if (
                    window.fresh(f)
                    and window.agrees(o.scene)
                    and item.decision.kind == "accept"
                    and o.scene == last.scene
                    and not o.issues
                    and o.facts == last.facts
                    and f.session_id == last.frame.session_id
                ):
                    pair.append(o)
            if len(pair) == 2 and stable(*pair, "meter"):
                verified_pairs += 1
                stats.setdefault("meter_rechecks", []).append([o.frame.frame_id for o in pair])
                power = pair_energy(*pair)
                if power is not None:
                    stats["meter_frames"] = [o.frame.frame_id for o in pair]
                    return power
        window.unresolved()
        raise LaunchError("POWER_UNKNOWN", "无法确认结算后电量，停止清电")

    def drive(self, agent, stats, stream, ctrl, log):
        route = agent.route
        actions = stats["actions"]
        locator = agent.workflow.locator
        before = receipt = None
        stale = meter_misses = 0
        last = None
        watch = RouteWatch(self.supervisor, agent)
        from apps.executor_repair import RecoveryLane
        from apps.repair_sites import cafe, allow_cafe
        from dataclasses import replace

        repair = RecoveryLane("zzz")
        capacity_lane = RecoveryLane("zzz", "disc.result")
        cafe_vision = cafe_valid = None

        def audit(kind, **data):
            stats.setdefault("executor_repairs", []).append(dict(kind=kind, **data))

        restoring = route in {"daily", "disc"} and bool(stats.get("inherited"))
        capacity_frame = None
        previous_slots = None
        if restoring:
            from .resume import restore_agent
            from .retained_patrol import restore

            if route == "disc":
                # Reconstruct the cursor only. The inherited audit already holds those receipts.
                saved_audit, agent.controller.audit = agent.controller.audit, []
            end = (
                restore_agent(agent, actions, self.status.get("extras"))
                if route == "daily"
                else restore(agent, actions, RUNS, self.status["resumed_from"])
            )
            if route == "disc":
                agent.controller.audit = saved_audit
                if self.status.get("check_capacity"):
                    from .retained_patrol import events

                    row = actions[-1]
                    rec = events(RUNS, self.status["resumed_from"])[
                        row["command"]["session_id"], row["frame"]
                    ]
                    previous_slots = len(rec["facts"].get("drops", ()))
                    if self.status.get("capacity_ack"):
                        from .retained_patrol import rejected_repeat

                        rejected_repeat(agent.controller, previous_slots)
                        self.campaign.limit = agent.controller.runs
            self.after = max(self.after, end)
            watch.sent(actions[-1]["scene"], actions[-1]["intent"])
            watch.window.node = locator.current
            watch.progress = locator.current
            watch.preflight = route == "daily" and all(
                row["scene"] in {"ENTRY", "READY"} for row in actions
            )
        mail_only = self.status.get("mode") == "mail_only"
        full_daily = (
            route == "daily"
            and self.campaign is not None
            and self.status.get("mode") == "production"
        )
        if mail_only and (route != "daily" or self.campaign):
            raise LaunchError("MAIL_SCOPE", "邮箱专项不可执行其他路线")
        self.supervisor.context.update(route="mail_only" if mail_only else route)
        deadline = time.monotonic() + 130

        def read_menu():
            self.check()
            frame = stream.take(
                after_ns=time.perf_counter_ns(), timeout=6, max_age_ms=750
            ).observation.frame
            check_window(self.owner, frame)
            return frame

        def extras_frame():
            obs = stream.take(
                after_ns=time.perf_counter_ns(), timeout=8, max_age_ms=950
            ).observation
            check_window(self.owner, obs.frame)
            return obs.frame, obs.scene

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
            if route == "daily" and not mail_only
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
            if (
                route == "disc"
                and self.campaign
                and actions
                and (
                    (actions[-1]["intent"] == "DISC_AGAIN" and previous_slots)
                    or (actions[-1]["intent"] == "DISC_TEAM" and not previous_slots)
                )
                and not actions[-1].get("capacity_rejected")
                and not self.status.get("capacity_ack")
            ):
                from .retained_patrol import capacity_dialog, rejected_repeat

                known_capacity = capacity_dialog(f.pixels)
                fallback_pair = None
                if (
                    not known_capacity
                    and self.status.get("check_capacity")
                    and (actions[-1].get("receipt") or {}).get("state") == "SENT"
                ):
                    from apps.repair_sites import capacity_fields, allow_capacity

                    fields = capacity_fields(f.pixels, agent.controller, previous_slots)
                    if (
                        fields["right"] == "确定"
                        and fields["left"] == "前往拆解"
                        and "驱动盘" in fields["body"]
                        and "上限" in fields["body"]
                        and not capacity_lane.attempted
                        and capacity_lane.start(
                            self.supervisor.advisor,
                            f,
                            fields,
                            pending=False,
                            log=audit,
                            recent=[("DISC_AGAIN", "SENT")],
                        )
                    ):
                        self.after = capacity_lane.trial.cutoff
                        deadline = time.monotonic() + 12
                        capacity_frame = None
                        continue
                    prior = capacity_lane.prior
                    if capacity_lane.observe(
                        f, fields, pending=False, authorize=allow_capacity, log=audit
                    ):
                        fallback_pair = prior[0]
                    elif capacity_lane.trial:
                        continue
                if known_capacity or fallback_pair is not None:
                    first, capacity_frame = fallback_pair or capacity_frame, f
                    marker = SimpleNamespace(
                        node="disc.result" if previous_slots else "disc.team",
                        status="capacity",
                        reason="disc_inventory_full",
                        attempts=0,
                    )
                    if (
                        first is None
                        or first.session_id != f.session_id
                        or first.frame_id + 1 != f.frame_id
                        or not 0 < f.captured_ns - first.captured_ns <= 2_500_000_000
                    ):
                        log.record(item, marker, detour="capacity_proof", proof_frame=f.frame_id)
                        continue
                    log.begin(item, marker)
                    # A fallback agent's acknowledgement is not permission to dismantle.
                    # Only the exact double-frame capacity gate can enter this detour.
                    if (
                        self.status.get("mode") == "production"
                        and fallback_pair is None
                        and not self.campaign.run.get("disc_recycle")
                    ):
                        from .recycle import run as recycle

                        recycle(
                            self,
                            stream,
                            ctrl,
                            log,
                            marker,
                            item,
                            actions[-1],
                            agent.controller,
                            previous_slots,
                            check_window,
                        )
                        agent.previous = agent.offer = None
                        capacity_frame = None
                        self.status.pop("check_capacity", None)
                        locator.resume_observation()
                        watch = RouteWatch(self.supervisor, agent)
                        watch.preflight = False
                        deadline = time.monotonic() + 130
                        continue
                    if not previous_slots:
                        raise LaunchError("DISC_FULL", "清理后再次满仓，禁止再次提交")
                    rejected_repeat(agent.controller, previous_slots)
                    cmd = Command.for_frame(f, "click_element", (1127, 623, 1135, 631))
                    cmd.point(f)
                    ack = self.status["capacity_ack"] = dict(
                        pair=first.frame_id, frame=f.frame_id, command=asdict(cmd)
                    )
                    self.persist()
                    self.check()
                    sent = ctrl.perform(f, cmd)
                    ack["receipt"] = asdict(sent)
                    log.record(
                        item,
                        marker,
                        detour="capacity_ack",
                        basis=first.frame_id,
                        command=ack["command"],
                        receipt=ack["receipt"],
                    )
                    if sent.state != "SENT":
                        self.persist()
                        raise LaunchError("UNCONFIRMED", "容量提示未确认，不重发或再次挑战")
                    self.campaign.limit = agent.controller.runs
                    self.campaign.run["stop_reason"] = "disc_inventory_full"
                    self.after = sent.completed_ns
                    agent.previous = None
                    self.persist()
                    print("disc inventory full, verifying prior result", flush=True)
                    continue
                capacity_frame = None
                if self.status.get("check_capacity"):
                    raise LaunchError("RESUME_UNVERIFIED", "未匹配驱动盘上限提示")
            if (
                route == "disc"
                and self.status.get("capacity_ack")
                and finish_after_capacity(o, agent.controller, self.status["capacity_ack"])
            ):
                # All marks and the full-inventory acknowledgement have receipts.
                # This observation permits exit only, with the original drops and no debit.
                from visual_processing.levels.confidence import Confidence

                o = replace(
                    o,
                    issues=[],
                    confidence=Confidence(),
                    facts={**o.facts, "drops": o.facts["finish_only_drops"]},
                )
                o.confidence.finish(o)
                item = replace(item, observation=o, decision=vision_policy.decide(o))
            if watch.window.gate.delegation is None:
                watch.window.enable(ctrl)
            window = watch.window
            delegation = window.gate.delegation
            control = (
                delegation
                and not delegation.used
                and (window.gate.result or {}).get("choice") == "control"
                and window.fresh(f)
            )
            try:
                admitted = window.admit(f)
            finally:
                # The two proof frames are consumed before the locator sees them.
                # Keep both, including a local veto or a missing input receipt.
                if control:
                    audit = delegation.audit
                    marker = SimpleNamespace(
                        node=window.node,
                        status="control",
                        reason="control_proof",
                        attempts=window.watch.attempts,
                    )
                    log.record(
                        item,
                        marker,
                        detour="control_proof",
                        trigger_frame=audit.get("trigger_frame"),
                        delivery=audit.get("delivery", "checking"),
                        operation=audit.get("operation"),
                    )
            if not admitted:
                continue
            if (
                route == "daily"
                and not self.status.get("farm_pending")
                and not self.status.get("rewards", {}).get("pending")
            ):
                agent.controller.resolve_shortcut(o)
            if (
                route == "daily"
                and cafe_vision
                and receipt
                and actions[-1]["intent"] == "next_dialog"
                and not self.status.get("farm_pending")
                and not self.status.get("rewards", {}).get("pending")
                and o.scene == "UNKNOWN"
                and not o.issues
                and o.detail == "L3"
                and not set(o.confidence.reasons) - {"unrecognized_layout"}
            ):
                row = cafe(f.pixels, cafe_vision, agent.controller.cafe_clicks)
                if repair.trial:
                    candidate = repair.trial
                    if repair.observe(f, row, pending=False, authorize=allow_cafe, log=audit):
                        cafe_valid = (candidate, f, row)
                    elif repair.trial:
                        continue
                if cafe_valid:
                    trial, approved, prior_row = cafe_valid
                    if (
                        f.session_id == approved.session_id
                        and f.frame_id in (approved.frame_id, approved.frame_id + 1)
                        and trial.matches([prior_row, row])
                        and allow_cafe(trial.scene, trial.operation, [prior_row, row])
                    ):
                        from visual_processing.levels.confidence import Confidence

                        o = replace(
                            o,
                            scene=trial.scene,
                            facts={"cafe_continue": True},
                            evidence={**o.evidence, "repair_ref": trial.ref},
                            confidence=Confidence(),
                        )
                        o.confidence.finish(o)
                        item = replace(item, observation=o, decision=vision_policy.decide(o))
                    if approved is not f:
                        cafe_valid = None
            loc = locator.observe(o, item.decision)
            from apps.learning import observe_vp

            if loc.node != "disc.detail":
                observe_vp(loc.node, o)
            log.begin(item, loc)
            stats["last"] = {
                "scene": o.scene,
                "level": o.detail,
                "session": f.session_id,
                "frame": f.frame_id,
                "node": loc.node,
                "status": loc.status,
                "reason": loc.reason,
                "attempts": loc.attempts,
            }
            # Hold the detailed request during unresolved pages. Drop the
            # override when a reliable scene determines the next rate again.
            stream.request(
                vision_policy.DETAIL
                if loc.status in ("retry", "watch")
                or (o.scene == "UNKNOWN" and o.detail == "L3")
                or o.scene in {"ENTRY", "READY"}
                or (
                    route == "disc"
                    and o.scene == "DISC_TRAINING"
                    and agent.controller.phase == "LIST"
                )
                else None
            )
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
            if (
                full_daily
                and watch.preflight
                and not pending(self.status)
                and o.scene == "UNKNOWN"
                and "login_gift" not in self.status
                and not o.facts.get("dialog")
            ):
                from apps.recheck_calendar import zzz_calendar

                page = zzz_calendar(f.pixels)
                if page.kind in ("claimable", "claimed"):
                    from apps.daily_extras import Visit

                    started = time.monotonic()
                    stream.request(vision_policy.DETAIL)
                    gift = self.status.setdefault("login_gift", {})
                    visitor = Visit(
                        "zzz",
                        extras_frame,
                        ctrl,
                        self.supervisor.advisor,
                        self.check,
                        gift,
                        self.persist,
                        f,
                    )
                    ok = visitor.automatic_gift(page)
                    if not ok:
                        self.status.pop("login_gift", None)
                    log.record(item, loc, detour="login_calendar", day=page.day)
                    self.after = time.perf_counter_ns()
                    deadline += time.monotonic() - started
                    watch = RouteWatch(self.supervisor, agent)
                    agent.previous = agent.offer = None
                    locator.resume_observation()
                    continue
            pause = watch.interrupt(o, self.status)
            if pause:
                log.record(item, loc, trigger="network", recovery=pause)
                if pause == "stop":
                    raise LaunchError("NETWORK_REVIEW", "连接或版本异常，等待复核")
                agent.previous = agent.offer = None
                locator.resume_observation()
                stream.request(vision_policy.DETAIL)
                if pause == "extend":
                    self.after = time.perf_counter_ns()
                    watch.extended = time.monotonic() + watch.window.duration
                    deadline = watch.extended
                continue
            overlay = watch.overlay(o, self.status)
            if overlay == "observe":
                log.record(item, loc, detour="optional_reward")
                agent.previous = agent.offer = None
                locator.resume_observation()
                stream.request(vision_policy.DETAIL)
                continue
            trigger = overlay or watch.inspect(o, loc, time.monotonic())
            if trigger:
                if (
                    route == "daily"
                    and menu
                    and o.scene in ("UNKNOWN", "EVENTS_LIST", "DAILY_REWARD", "BOX_REWARD")
                    and menu.report.get("signin") in ("unchecked", "unverified")
                ):
                    from apps.learning import calendar_gap

                    calendar_gap(f, o.scene)
                stats["last"]["trigger"] = trigger
                log.record(item, loc, trigger=trigger)
                if (
                    route == "daily"
                    and not repair.attempted
                    and self.supervisor.advisor
                    and not restoring
                    and not watch.window.attempted
                    and actions
                    and receipt
                    and receipt.state == "SENT"
                    and actions[-1]["intent"] == "next_dialog"
                    and actions[-1]["scene"] == "CAFE_DIALOG"
                    and o.scene == "UNKNOWN"
                    and not self.status.get("farm_pending")
                    and not self.status.get("rewards", {}).get("pending")
                    and 0 < agent.controller.cafe_clicks < 3
                ):
                    from visual_processing.games.zzz import Vision

                    cafe_vision = Vision.load(BASE / "model-v1/vision.npz", keycaps=True)
                    if repair.start(
                        self.supervisor.advisor,
                        f,
                        cafe(f.pixels, cafe_vision, agent.controller.cafe_clicks),
                        recent=[("next_dialog", receipt.state)],
                        pending=False,
                        log=audit,
                    ):
                        self.after = repair.trial.cutoff
                        locator.resume_observation()
                        agent.previous = agent.offer = None
                        stream.request(vision_policy.DETAIL)
                        deadline = time.monotonic() + 12
                        continue
                if not watch.recover(o, loc, trigger, self.status):
                    raise LaunchError("LOCAL_REVIEW", trigger + " / " + loc.reason)
                self.persist()
                stream.request(vision_policy.DETAIL)
                self.after = time.perf_counter_ns()
                watch.extended = time.monotonic() + watch.window.duration
                deadline = watch.extended + 8
                continue
            if (
                watch.window.attempted
                and loc.status in ("enter", "tick", "hold", "partial")
                and not watch.agrees(o)
            ):
                log.record(item, loc, error="external_review_disagreement")
                watch.window.unresolved()
                raise LaunchError("LOCAL_REVIEW", "复核结果与新帧不符")
            checked = time.perf_counter_ns()
            menu_scene = "WORLD" if loc.node == "daily.WORLD" else o.scene
            if menu and not watch.window.attempted and menu.signin(f, menu_scene):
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
            expected_at_read = watch.expected if self.supervisor.incidents else ()
            proposal = agent.observe(o, loc)
            if route == "disc" and agent.controller.lookup_needed:
                from apps.gear_research import lookup
                from .build import SUNBRINGER

                patrol = agent.controller
                farm, patrol.lookup_needed = patrol.lookup_needed, None
                run = self.campaign.run
                # A pending navigation to this exact slot is expected. No mark or payment may be pending.
                inspection = self.status.get("pending") or {}
                if (
                    not restoring
                    and receipt
                    and inspection.get("intent") == f"inspect_{patrol.index}"
                    and inspection.get("frame") == receipt.frame_id
                    and receipt.state == "SENT"
                    and self.campaign.selection.plan == SUNBRINGER
                    and not patrol.mark
                ):
                    lookup(
                        self.supervisor.advisor,
                        "zzz",
                        farm,
                        patrol.rules,
                        run.setdefault("gear_lookups", {}),
                        self.publish_incidents,
                        current=lambda: (
                            self.campaign.selection.plan == SUNBRINGER
                            and run["screening"]["rules"] is patrol.rules
                            and self.status.get("pending") is inspection
                        ),
                    )
                # Keep Patrol.verified as the identity anchor. LocalAgent must confirm a new pair.
                log.record(item, loc, detour="disc_criteria_lookup")
                agent.previous = agent.offer = None
                self.after = time.perf_counter_ns()
                deadline = time.monotonic() + 12
                continue
            if (
                route == "daily"
                and proposal
                and proposal.operation == "interact"
                and o.scene in agent.controller.interactions
                and (
                    restoring
                    or self.status.get("farm_pending")
                    or self.status.get("rewards", {}).get("pending")
                )
            ):
                log.record(item, loc, error="retry_during_unresolved_action")
                raise LaunchError("UNCONFIRMED", "续跑或未决操作不能重发柜台交互")
            done = agent.workflow.current == "A7"
            if self.campaign and route == "disc":
                self.campaign.observe_patrol(agent.controller.rounds, agent.controller.history)
                if (
                    proposal
                    and proposal.intent == "back_to_rewards"
                    and not agent.controller.mark
                    and agent.controller.slots
                ):
                    from apps.screening_feedback import gap, publish

                    if (
                        agent.controller.audit
                        and agent.controller.audit[-1].get("reason") == "unreadable"
                    ):
                        row = gap(
                            self.supervisor.incidents,
                            "zzz",
                            "disc.detail",
                            agent.controller.runs,
                            "驱动盘属性不完整",
                            o.frame,
                            o.scene,
                            item=agent.controller.index + 1,
                            expected=len(agent.controller.slots),
                        )
                        publish([row])
                        self.supervisor.changed()
            handling = {"proposal": asdict(proposal) if proposal else None}
            if (
                route == "disc"
                and proposal
                and proposal.intent == "back_to_rewards"
                and agent.controller.keep
            ):
                handling["intentional_keep"] = True
            if route == "daily" and getattr(agent.controller, "feedback", None):
                feedback = agent.controller.feedback
                agent.controller.feedback = None
                handling["action_feedback"] = feedback
                if feedback["decision"] == "retry":
                    from apps.incidents import begin

                    begin(
                        self.supervisor.incidents,
                        loc.node,
                        f,
                        o.scene,
                        "retry",
                        "action_retry",
                        attempts=feedback.get("failures", 1),
                        action=feedback.get("intent"),
                    )
                if feedback["decision"] == "exhausted":
                    log.record(item, loc, **handling)
                    self.supervisor.context["action_feedback"] = feedback
                    watch.exhausted = True
                    agent.previous = None
                    continue
            if route == "disc" and agent.controller.unreadable and o.scene == "DISC_DETAIL":
                handling["unreadable_pairs"] = len(agent.controller.unreadable)
                if proposal:
                    handling["deferred"] = "disc_attributes_unreadable"
            if route == "disc" and agent.controller.item and agent.controller.mark_waits:
                handling["mark_rechecks"] = len(agent.controller.mark_waits)
            if prior is not None and (proposal or done):
                handling["basis"] = prior.frame.frame_id
                if restoring:
                    # Only a new, accepted successor pair can reconcile the
                    # existing receipt. Never bind an action from the old session.
                    if (
                        self.status.get("pending") != actions[-1]
                        or actions[-1]["command"]["session_id"] == f.session_id
                    ):
                        raise LaunchError("RESUME_UNVERIFIED", "续跑需要新会话和原回执")
                    actions[-1].update(
                        result=o.scene,
                        result_frame=f.frame_id,
                        result_session=f.session_id,
                    )
                    handling["resume_from"] = self.status["resumed_from"]
                    handling["after_input"] = actions[-1]["frame"]
                    self.status.pop("pending")
                    restoring = False
                    self.persist()
            if agent.reason:
                # A hard veto (e.g. a different disc after marking) remains
                # binding. A reviewer may record it but cannot lift it.
                if self.supervisor.advisor:
                    watch.window.ask(
                        f,
                        "invariant",
                        scene=o.scene,
                        pending=True,
                        level=o.detail,
                        issues=[agent.reason],
                    )
                    watch.window.unresolved()
                log.record(item, loc, error=agent.reason)
                raise LaunchError("LOCAL_REVIEW", agent.reason + " / " + loc.reason)
            if not (proposal or done):
                log.record(item, loc, **handling)
                continue
            if o.scene in expected_at_read and not o.issues and loc.status != "partial":
                trial = watch.window.gate.adaptation
                self.supervisor.confirm(
                    f, o.scene, loc.node, recovery_node=trial.pattern.node if trial else None
                )
            if done and route == "daily":
                # Four checks are a receipt for the free task. Meter OCR,
                # planning and an optional dungeon must not delay this commit.
                if receipt:
                    actions[-1].update(result=o.scene, result_frame=f.frame_id)
                    handling["after_input"] = receipt.frame_id
                    self.status.pop("pending", None)
                    receipt = before = None
                self.status.update(
                    daily_verified=True, activity_reward_source=reward_source(actions)
                )
                if self.campaign:
                    self.campaign.run["activity_reward_source"] = self.status[
                        "activity_reward_source"
                    ]
                    self.campaign.verify_daily(
                        daily=True,
                        pending=bool(self.status.get("pending") or pending(self.status)),
                    )
                self.persist()
            if self.campaign and (
                (route == "daily" and done and self.campaign.can_farm)
                or (route == "material" and (done or o.scene in ("EXP_4", "YIXUAN_TEAM")))
            ):
                from visual_processing.games.zzz_energy import pair_energy

                from .disc_sweep import verify_power

                value = pair_energy(prior, o)
                if value is None and done:
                    value = self.terminal_power(stream, o, stats)
                    handling["meter_rechecks"] = stats.get("meter_rechecks", [])
                    handling["meter_exhausted"] = stats.get("meter_exhausted", False)
                if value is None and not done:
                    meter_misses += 1
                    log.record(item, loc, error="meter_unconfirmed", **handling)
                    if meter_misses >= 3:
                        if self.supervisor.advisor and not watch.window.attempted:
                            watch.exhausted = True
                            agent.offer = agent.previous = None
                            stream.request(vision_policy.DETAIL)
                            self.after = time.perf_counter_ns()
                            continue
                        watch.window.unresolved()
                        raise LaunchError("POWER_UNKNOWN", "出战电量无法确认")
                    agent.previous = None
                    continue
                meter_misses = 0
                if route == "material" and not done:
                    verify_power(self.campaign.run["power"], value, 0)
                    if value < self.campaign.run["cost"]:
                        raise LaunchError("POWER_LOW", "素材本出战前电量不足")
                    stats["power_before"] = value
                else:
                    stats["power_after"] = value
                handling["energy"] = value
            if self.campaign and route == "disc" and proposal and proposal.intent == "DISC_STAGE":
                from .disc_sweep import verify_power

                verify_power(self.campaign.run["power"], o.facts["power"], 0)
            # Reaching a subsequent admitted proposal requires two fresh
            # matching observations. A receipt alone is never completion.
            if receipt:
                actions[-1].update(result=o.scene, result_frame=f.frame_id)
                handling["after_input"] = receipt.frame_id
                self.status.pop("pending", None)
                receipt = before = None
            if mail_only and o.scene not in ("ENTRY", "READY"):
                # Stop the ordinary controller before it can emit F2 or any daily action.
                if done or o.scene != "WORLD" or proposal.operation != "f2" or pending(self.status):
                    raise LaunchError("MAIL_SCOPE", "未到达已核实的城市入口")
                from apps.daily_extras import Visit

                log.record(item, loc, detour="mail_only", **handling)
                stream.request(vision_policy.DETAIL)
                visitor = Visit(
                    "zzz",
                    extras_frame,
                    ctrl,
                    self.supervisor.advisor,
                    self.check,
                    self.status,
                    self.persist,
                    f,
                )
                visitor.visit("mail")
                if visitor.log["mail"] not in ("empty", "claimed"):
                    raise LaunchError("MAIL_UNVERIFIED", "邮箱本轮未能核验")
                return
            if (
                full_daily
                and not done
                and proposal.operation == "f2"
                and o.scene == "WORLD"
                and "extras" not in self.status
                and not pending(self.status)
            ):
                # A verified city pair is the first safe fork. Discard the outstanding
                # F2 offer, since the desk will be different when the visit returns.
                from apps.daily_extras import Visit

                started = time.monotonic()
                log.record(item, loc, detour="benefits_and_mail", **handling)
                agent.previous = agent.offer = None
                stream.request(vision_policy.DETAIL)

                visitor = Visit(
                    "zzz",
                    extras_frame,
                    ctrl,
                    self.supervisor.advisor,
                    self.check,
                    self.status,
                    self.persist,
                    f,
                )
                visitor.visit("signin")
                result = visitor.log["signin"]
                if result in ("claimed", "already_claimed", "absent"):
                    menu.report.update(
                        signin="claimed" if result != "absent" else result, signin_evidence="O"
                    )
                    menu.report["review"] = [
                        x for x in menu.report["review"] if x != "needs_calibration_open_signin"
                    ]
                visitor.visit("mail")
                self.campaign.run["extras"] = {
                    k: visitor.log[k] for k in ("mail", "signin", "trace")
                }
                self.persist()
                print("daily extras", result, visitor.log["mail"], flush=True)
                deadline += time.monotonic() - started
                self.after = time.perf_counter_ns()
                locator.resume_observation()
                watch = RouteWatch(self.supervisor, agent)
                continue
            if done:
                log.record(item, loc, terminal=True, **handling)
                if menu:
                    if menu.report["signin"] == "unchecked":
                        menu.report["signin"] = "unverified"
                        review(menu.report, "signin_not_observed")
                    self.persist()
                    if not self.campaign:
                        menu.city_fund(f)
                    if self.status.get("probe_menus"):
                        from .menu_probe import probe

                        probe(self, stream, ctrl, menu.hud, log, check_window)
                elif route == "disc":
                    stats.update(
                        settlements=agent.controller.rounds,
                        marks=agent.controller.history,
                        review=agent.controller.needs_review,
                        returned_power=o.facts["power"],
                    )
                else:
                    stats["materials"] = agent.controller.rewards
                if not self.campaign or route == "daily":
                    self.status["farm_pending"] = False
                self.persist()
                return
            cap = LIMIT[route] * (self.campaign.limit if self.campaign and route == "disc" else 1)
            if len(actions) >= cap:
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
            if o.scene in {"ENTRY", "READY"} and o.facts.get("login_prompt"):
                row["login_prompt"] = o.facts["login_prompt"]
            if o.scene == "CAFE_DIALOG" and o.facts.get("cafe_continue") is True:
                row["cafe_continue"] = True
            if (
                route == "daily"
                and proposal.operation == "interact"
                and o.scene in agent.controller.interactions
            ):
                row["counter_retry"] = True
                handling["counter_retry"] = True
            self.status["pending"] = row
            if proposal.intent in ("DISC_TEAM", "DISC_AGAIN", "YIXUAN_TEAM"):
                self.status["farm_pending"] = True
            if proposal.intent == "DISC_AGAIN":
                previous_slots = len(o.facts["drops"])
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
                    if stale == 3 and self.supervisor.advisor and not watch.window.attempted:
                        # Pre-emit expiration is known. Ask on a new frame,
                        # never on the expired frame and never replay its command.
                        watch.exhausted = True
                    if stale <= 2 or watch.exhausted:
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
            watch.sent(o.scene, proposal.intent, o)
            deadline = time.monotonic() + 130
            print("  SENT", proposal.intent, receipt.action, flush=True)
        raise LaunchError("NO_PROGRESS", "未看到核准的下一步，未重发")


def full_task(live, vp, ctrl, campaign):
    from apps.sweep_routes import training

    from .closing import close_tasks

    live.campaign = campaign
    status = live.status
    if not status.get("resume_patrol"):
        if status.get("resume_meter"):
            from .closing import resume_meter

            daily = resume_meter(live, vp, ctrl, campaign, check_window)
        else:
            daily = live.run(vp, "daily", ctrl)
        campaign.authorize(
            daily=status.get("daily_verified"),
            pending=bool(
                status.get("pending") or status.get("farm_pending") or rewards(status)["pending"]
            ),
            power=daily.get("power_after"),
            meter_exhausted=daily.get("meter_exhausted", False),
        )
    if campaign.selection:
        status["plan"] = asdict(campaign.selection)
    status["campaign"] = campaign.run
    live.persist()
    while campaign.workflow.current in ("hia", "patrol"):
        live.check()
        if campaign.workflow.current == "hia":
            if campaign.run["rounds"] == 0:
                w = live.owner
                training(
                    live.profile,
                    (w.pid, w.hwnd, w.process_started),
                    BASE,
                    VERSION,
                    live.check,
                )
            stats = live.run(vp, "material", ctrl, index=campaign.run["rounds"] + 1)
            campaign.settle(
                [(stats["power_before"], stats["power_after"])],
                rewards=stats["materials"],
            )
        else:
            stats = live.run(vp, "disc", ctrl, batch=campaign.limit)
            if "returned_power" in stats:
                campaign.run["returned_power"] = stats["returned_power"]
            if (
                stats["review"] is True
                and stats.get("verified") is True
                and not status.get("pending")
                and not rewards(status)["pending"]
            ):
                campaign.defer_patrol(stats["settlements"], stats["marks"])
            else:
                campaign.settle(
                    stats["settlements"],
                    rewards=stats["marks"],
                    marks=stats["marks"],
                    review=stats["review"],
                )
        status["farm_pending"] = False
        live.persist()
    snapshot = close_tasks(live, vp, ctrl, campaign, check_window)
    campaign.run["rewards"] = {
        k: rewards(status)[k] for k in ("signin", "battle_pass", "pass_rewards")
    }
    campaign.run["reward_review"] = list(rewards(status)["review"])
    live.supervisor.finish()
    live.supervisor.archive(campaign.run)
    campaign.finish(snapshot)


def prepare_recording(account="default", budget=300):
    """Explicit restart between recordings. Leave the new game untouched until start."""
    from .monitor import Monitor
    from .resume import retained, entry_only, ticket, require

    with windows.launch_lock("zzz.daily"):
        manager = Manager(load_profile("zzz"))
        p = manager.p
        require(installed(p) == VERSION and manager.status()["state"] == "ON_TARGET")
        window = WindowManager(p).get_info()
        retained(LEDGER, RUNS, Monitor(STATE, account, VERSION), BASE, p, window, budget)
        old = json.loads(LEDGER.read_text("utf8"))
        entry_only(old)
        manager.close(expected_pid=window.pid)
        require(manager.status()["state"] == "NOT_RUNNING")
        result = manager.launch()
        require(result.get("action") == "launched" and result.get("state") == "ON_TARGET")
        new = WindowManager(p).get_info()
        require(
            (result["pid"], result["hwnd"]) == (new.pid, new.hwnd)
            and target_matches(new, p.monitor)
        )
        save(STATE / "recording.json", ticket(old, new))
        return dict(state="READY", foreground=new.is_foreground, size=new.client_size)


def experiment(
    extra=None,
    *,
    probe_menus=False,
    monitor=None,
    full=False,
    account="default",
    budget=300,
    provider=None,
    resume_daily=False,
    from_recording=False,
    free_fund=None,
    resume_patrol=False,
    cancel_event=None,
):
    if free_fund is None:
        free_fund = full
    if from_recording:
        if not full or not provider or resume_patrol or resume_daily:
            raise ValueError("recording requires a supervised fresh daily")
        resume_daily = True
    if resume_patrol:
        from .retained_patrol import supervised

        if resume_daily or not full or not supervised(provider):
            raise ValueError("retained patrol requires a supervised full run")
    if free_fund and not full:
        raise ValueError("free fund requires a full campaign")
    if full and (extra or probe_menus):
        raise ValueError("full task and standalone experiment are mutually exclusive")
    if probe_menus and extra:
        raise ValueError("menu calibration cannot farm")
    import cv2

    cv2.setNumThreads(1)
    p = load_profile("zzz")
    manager = Manager.for_display(p, monitor) if monitor else Manager(p)
    p = manager.p
    if installed(p) != VERSION:
        raise LaunchError("VERSION_CHANGED", "请重新校准绝区零版本")
    prior = {}
    if resume_daily or resume_patrol:
        from .monitor import Monitor
        from .resume import retained
        from .retained_patrol import retained as held_patrol

        if not (full or probe_menus) or not provider or manager.status()["state"] != "ON_TARGET":
            raise LaunchError("RESUME_UNVERIFIED", "只允许原实例的受监督日常续跑")
        prior = (held_patrol if resume_patrol else retained)(
            LEDGER,
            RUNS,
            Monitor(STATE, account, VERSION),
            BASE,
            p,
            WindowManager(p).get_info(),
            budget,
            **({} if resume_patrol else {"probe": probe_menus, "recording": from_recording}),
        )
    elif manager.status()["state"] != "NOT_RUNNING":
        raise LaunchError("EXISTING", "不接管已打开的游戏")
    else:
        try:
            check_pending()
        except LaunchError as exc:
            if not (full and provider and exc.code == "PENDING" and LEDGER.is_file()):
                raise
            from .monitor import Monitor
            from .resume import after_closed_navigation

            prior = after_closed_navigation(LEDGER, RUNS, Monitor(STATE, account, VERSION), BASE, p)
    vp = VisualProcessor(assets=ASSETS)
    vp.prepare("zzz")
    run_id = uuid4().hex
    folder = RUNS / run_id
    status = {
        "run_id": run_id,
        "game": "zzz",
        "version": VERSION,
        "mode": "production" if full else "experiment",
        "extra": extra,
        "probe_menus": probe_menus,
        "free_fund": free_fund,
        "executable": str(p.executable),
        "state": "starting",
    }
    print("run", run_id, flush=True)
    status.update(prior)
    # Build the scoped helper before the game starts loading its assets.
    with InputController(p, allow_elevation=True) as ctrl:
        if full:
            from .campaign import Campaign
            from .monitor import Monitor

            campaign = Campaign(Monitor(STATE, account, VERSION), budget=budget, production=True)
            campaign.cancel_event = cancel_event
            if resume_patrol:
                from .retained_patrol import resume_campaign

                resume_campaign(campaign, provider, status)
            else:
                campaign.start(provider, saved_plan=status.get("saved_plan"))
            for attempt in range(4):
                campaign.check_day()
                cancel = cancel_event or getattr(provider, "cancel", None)
                if cancel is not None and cancel.is_set():
                    raise LaunchError("CANCELLED", "已停止队列")
                status["restarts"] = attempt
                code = _run_owned(manager, vp, ctrl, folder, status, campaign)
                if status.get("disposition") != "restart":
                    return code
                if (
                    not status.get("closed")
                    or attempt >= 3
                    or manager.status()["state"] != "NOT_RUNNING"
                    or installed(p) != VERSION
                ):
                    campaign.stop("RESTART_BLOCKED")
                    return 1
                campaign.run.pop("disposition", None)
                # Every attempt has its own evidence folder and window identity.
                run_id = uuid4().hex
                folder = RUNS / run_id
                # Do not repeat an optional claim when the main route restarts.
                visits = {k: status[k] for k in ("extras", "login_gift") if k in status}
                status = {
                    k: status[k]
                    for k in (
                        "game",
                        "version",
                        "mode",
                        "extra",
                        "probe_menus",
                        "free_fund",
                        "executable",
                        "external_reviews",
                        "incidents",
                    )
                }
                status.update(run_id=run_id, state="starting", **visits)
        return _run_owned(manager, vp, ctrl, folder, status, advisor=provider)


def _run_owned(manager, vp, ctrl, folder, status, campaign=None, *, advisor=None):
    from datetime import datetime, timedelta, timezone

    from . import strategy

    p, extra = manager.p, status["extra"]
    owner = live = None
    try:
        save(LEDGER, status)
        if status.get("resumed_from"):
            current = WindowManager(p).get_info()
            if any(getattr(current, k) != status[k] for k in ("pid", "hwnd", "process_started")):
                raise LaunchError("INSTANCE_CHANGED", "续跑前窗口已变化")
            result = {
                "action": "resumed",
                "pid": current.pid,
                "hwnd": current.hwnd,
                "state": manager.status()["state"],
            }
        else:
            result = manager.launch()
        if result.get("action") != (
            "resumed" if status.get("resumed_from") else "launched"
        ) or not result.get("pid"):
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
        live.supervisor.advisor = advisor
        if campaign:
            live.supervisor.restarts = status.get("restarts", 0)
            live.supervisor.incidents = list(status.get("incidents", ()))
            live.supervisor.reviews = list(status.get("external_reviews", []))
            live.supervisor.advisor = campaign.advisor
            live.supervisor.context.update(day=str(campaign.day), budget=campaign.cap)
            full_task(live, vp, ctrl, campaign)
        else:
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
        live.supervisor.finish()
        live.supervisor.archive(status)
    except Exception as exc:  # noqa: BLE001 - persist the run even on a driver failure
        status.update(
            state="review",
            code=getattr(exc, "code", type(exc).__name__),
            message=str(exc),
        )
        route = status.get("active")
        stats = status.get("runs", {}).get(route, {})
        # A timeout can follow a merged hold. Keep the last observation and
        # the last durable event distinct, and never synthesize a missing frame.
        failure = {
            "code": status["code"],
            "phase": campaign.workflow.current if campaign else route,
            "route": route,
            "last_observation": stats.get("last"),
            "last_kept": stats.get("last_kept"),
        }
        status["failure"] = failure
        if live:
            if live.supervisor.advisor and status["code"] not in {
                "CANCELLED",
                "STOPPED",
            }:
                # An uncaught driver failure is not approval to close or retry.
                live.supervisor.disposition = live.supervisor.disposition or "hold"
            if live.supervisor.disposition != "restart":
                if not any(i["status"] == "open" for i in live.supervisor.incidents):
                    from apps.incidents import begin

                    last = stats.get("last") or {}
                    issue = begin(
                        live.supervisor.incidents,
                        last.get("node") or route or "launch",
                        None,
                        None,
                        "invariant" if pending(status) else "unknown",
                        status["code"],
                        reason=status["code"],
                    )
                    if last.get("session") and last.get("frame") is not None:
                        issue["frame"] = {
                            "session_id": last["session"],
                            "frame_id": last["frame"],
                            "scene": last.get("scene"),
                        }
                live.supervisor.finish()
            live.supervisor.archive(status)
        if campaign:
            if live:
                live.supervisor.archive(campaign.run)
            if (
                route == "daily"
                and not status.get("daily_verified")
                and campaign.future
                and campaign.future.done()
                and not campaign.future.exception()
            ):
                status["saved_plan"] = {
                    "request": campaign.request,
                    "answer": campaign.future.result(),
                }
            if status.get("disposition") != "restart":
                campaign.run["failure"] = failure
                campaign.stop(status["code"])
        print("review", status["code"], str(exc), flush=True)
        if not isinstance(exc, LaunchError):
            import traceback

            traceback.print_exc()
    finally:
        if owner and live and live.supervisor.preserve:
            status.update(closed=False, retained=True)
        elif owner:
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
    parser.add_argument("--account", default="default", help="Local profile alias, never a UID")
    parser.add_argument("--budget", type=int, default=300, help="Local energy ceiling for --full")
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--full", action="store_true", help="Daily, planned farming and F2 refresh"
    )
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
    parser.add_argument("--terra", action="store_true", help="由 Terra 规划养成和复核异常")
    parser.add_argument("--terra-session", help="常驻 Terra 私有会话 ID")
    parser.add_argument("--claude", action="store_true", help="用 Claude 进行养成规划和异常复核")
    parser.add_argument(
        "--from-recording", action="store_true", help="从本轮重录准备的登录窗口开始"
    )
    parser.add_argument("--resume-daily", action="store_true", help="复核同一实例中保留的日常回执")
    parser.add_argument(
        "--resume-patrol", action="store_true", help="核对保留现场的巡防回执后继续观察"
    )
    parser.add_argument(
        "--free-fund",
        action=argparse.BooleanOptionalAction,
        help="--full 结束时复核免费城募任务和等级奖励",
    )
    args = parser.parse_args()
    if args.terra and args.claude:
        parser.error("Claude 与 Terra 不能同时接管")
    if ((args.terra or args.claude) and not (args.full or args.probe_menus)) or (
        args.terra_session and not args.terra
    ):
        parser.error("--terra-session 需要 --terra，外部监督仅用于 --full 或 --probe-menus")
    provider = None
    if args.terra or args.claude:
        from apps.terra import live_advisor

        provider = live_advisor("zzz", claude=args.claude, session=args.terra_session)
    with windows.launch_lock("zzz.daily"):
        raise SystemExit(
            experiment(
                args.extra,
                probe_menus=args.probe_menus,
                monitor=args.monitor,
                full=args.full,
                account=args.account,
                budget=args.budget,
                provider=provider,
                resume_daily=args.resume_daily,
                from_recording=args.from_recording,
                resume_patrol=args.resume_patrol,
                free_fund=args.free_fund,
            )
        )
