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
from .evidence import RouteEvidence
from . import incidents
from .supervision import ATTACH_TIMEOUT, LOGIN_TIMEOUT, RISK
from .monitor import ROOT, publish, read, load
from .planning import choose, skip_today
from .policy import game_day
from .route import DailyRoute, completed_runs

WAITS = {
    None: (
        LOGIN_TIMEOUT,
        {
            "TRAIN_SUPPLY",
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
    "ENTER": (120, {"ENTRY", "WORLD", "LOGIN_NETWORK_ERROR", "TRAIN_SUPPLY"}),
    "RECOVER_WORLD": (30, {"WORLD", "TRAIN_SUPPLY"}),
    "CLAIM_SUPPLY": (30, {"TRAIN_SUPPLY", "REWARDS", "WORLD"}),
    "CONFIRM_SUPPLY": (30, {"REWARDS", "WORLD"}),
    "CLOSE_SUPPLY": (30, {"WORLD"}),
    "ACK_NETWORK": (120, {"ENTRY", "WORLD", "TRAIN_SUPPLY", "LOGIN_NETWORK_ERROR"}),
    "ACK_DISCONNECT": (120, {"ENTRY", "WORLD", "TRAIN_SUPPLY", "LOGIN_NETWORK_ERROR"}),
    "OPEN_GUIDE": (60, None),
    "OPEN_EVENTS": (15, {"TRAVEL_LOG", "WORLD", "PHONE"}),
    "OPEN_GIFT_EVENT": (15, {"TRAVEL_LOG", "WORLD", "PHONE"}),
    "CLAIM_SIGNIN": (15, {"REWARDS", "TRAVEL_LOG"}),
    "DISMISS_SIGNIN": (15, {"TRAVEL_LOG"}),
    "CLOSE_EVENTS": (15, {"WORLD", "PHONE"}),
    "OPEN_DAILY_TAB": (60, None),
    "OPEN_CAVERN": (60, {"STAGE"}),
    "OPEN_ECHO": (60, {"STAGE"}),
    "INCREASE_RUNS": (8, {"STAGE"}),
    "DECREASE_RUNS": (8, {"STAGE"}),
    "OPEN_TEAM": (15, {"TEAM"}),
    "START_BATTLE": (240, {"BATTLE_RESULT"}),
    "REPEAT_ECHO": (240, {"BATTLE_RESULT"}),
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


def resume_phone(task, saved, log, instance):
    """Continue after a verified daily and a timed-out menu transition, never replay Esc."""
    from .route import complete

    if len(log) < 4:
        raise ValueError("缺少手机菜单转移记录")
    click, sent, stop = log[-3:]
    receipt = sent.get("receipt") or {}
    if not (
        instance
        and log[0].get("instance") == instance
        and saved.get("status") in ("STOPPED", "REVIEW")
        and saved.get("mode") == "daily"
        and not saved.get("trial")
        and saved.get("account") == task.snapshot["account"]
        and saved.get("game_day") == str(task.day)
        and complete(saved.get("daily", {}))
        and not saved.get("pending_battle")
        and not saved.get("rewards", {}).get("pending")
        and saved.get("growth", {}).get("version") == task.planning.store.version
        and saved.get("strategy") == task.strategy
        and all(b.get("after") for b in saved.get("battles", []))
        and click.get("scene") == "WORLD"
        and saved.get("pending_action") == click.get("intent") == "OPEN_PHONE"
        and receipt == saved.get("last_receipt")
        and receipt.get("state") == "SENT"
        and receipt["action"] == "escape"
        and receipt["frame_id"] == click["frame"]
        and receipt["session_id"] == click["session_id"] == stop["session_id"]
        and stop.get("intent") == "TIMEOUT"
        and stop.get("follows") == click["action_id"]
        and 0 < time.perf_counter_ns() - receipt["completed_ns"] < 900_000_000_000
    ):
        raise ValueError("无法核实原窗口、每日五档和手机菜单回执")
    task.phase, task.final, task.planning.frozen = "phone", True, True
    task.runs = saved.get("planned_runs", 0)
    for k in (
        "selection",
        "daily",
        "daily_before",
        "growth",
        "rewards",
        "allocation",
        "supply",
        "power_allocation",
        "planned_runs",
        "run_limit",
        "claims",
        "incidents",
        "events",
        "external_reviews",
        "decisions",
        "battles",
        "unresolved_drops",
    ):
        if k in saved:
            task.snapshot[k] = saved[k]
    task.snapshot["resumed_from"] = saved["run_id"]
    task.event("PHONE_RESUME", "从已核实五档接续收尾，重新读取手机菜单")


def resume_support(task, saved, log, instance):
    """Rebuild a verified same-character selection, never issue another swap."""
    from types import SimpleNamespace
    from .agent import FriendSupport
    from .route import check_stage

    if len(log) < 8 or not instance or log[0].get("instance") != instance:
        raise ValueError("支援原实例或记录不完整")
    stage, _, team, _, pick, sent, stop = log[-7:]
    receipt = sent.get("receipt") or {}
    battle = saved.get("pending_battle") or {}
    before, after = pick.get("facts", {}), stop.get("facts", {})
    original = team.get("facts", {})
    members = original.get("members") or []
    slot, row = after.get("support_slot"), after.get("selected_row")
    stage_facts = stage.get("facts", {})
    count = battle.get("runs")
    if not (
        saved.get("status") == "REVIEW"
        and saved.get("preserved_for_review")
        and saved.get("account") == task.snapshot["account"]
        and saved.get("game_day") == str(task.day)
        and saved.get("mode") == "daily"
        and saved.get("trial") is False
        and saved.get("growth", {}).get("version") == task.planning.store.version
        and saved.get("strategy") == task.strategy
        and saved.get("run_limit") == task.limit
        and not saved.get("battles")
        and not saved.get("rewards", {}).get("pending")
        and type(count) is int
        and count == saved.get("planned_runs")
        and 0 < count <= task.limit
        and battle.get("origin") == task.origin == "侵蚀隧洞"
        and "after" not in battle
        and all(
            stage_facts.get(k) == battle[k]
            for k in ("origin", "stage", "difficulty", "cost", "runs")
        )
        and stage_facts.get("power") == battle["before"]
        and battle.get("payment")
        and check_stage(
            task.strategy,
            SimpleNamespace(scene=stage["scene"], status="ok", facts=stage_facts),
            runs=count,
        )
        == battle["payment"]
        and stage["intent"] == "OPEN_TEAM"
        and team["scene"] == "TEAM"
        and team["intent"] == "OPEN_SUPPORT"
        and pick["intent"] == saved["pending_action"] == "SWAP_FRIEND"
        and pick["scene"] == "SUPPORT"
        and stop["intent"] == "TIMEOUT"
        and stop["scene"] == "SUPPORT"
        and team["follows"] == stage["action_id"]
        and pick["follows"] == team["action_id"]
        and stop["follows"] == pick["action_id"]
        and receipt == saved["last_receipt"]
        and receipt["session_id"] == pick["session_id"] == stop["session_id"]
        and receipt["state"] == "SENT"
        and receipt["action"] == "reviewed_click"
        and receipt["frame_id"] == pick["frame"] < stop["frame"]
        and 0 < time.perf_counter_ns() - receipt["completed_ns"] < 900_000_000_000
        and len(members) == len(set(members)) == 4
        and all(members)
        and original.get("support") is before.get("support") is False
        and members == before.get("members") == after.get("members")
        and type(row) is int
        and row == min(set(before["friend_rows"]) & set(before["swap_rows"]), default=None)
        and after.get("support") is True
        and type(slot) is int
        and 1 <= slot <= 4
        and after.get("support_name") == members[slot - 1]
    ):
        raise ValueError("无法核实同一实例、开战预算、好友互换和原编队")
    task.phase, task.runs, task.planning.frozen = "friend", count, True
    task.friend = FriendSupport()
    task.friend.members, task.friend.team = list(members), original["team"]
    task.friend.row = task.friend.verified_swap_row = row
    task.friend.phase = "confirm"
    task.friend.selected_slot = slot
    for k in (
        "selection",
        "daily",
        "daily_before",
        "growth",
        "rewards",
        "restarts",
        "supply",
        "power_allocation",
        "planned_runs",
        "run_limit",
        "claims",
        "incidents",
        "events",
        "external_reviews",
        "decisions",
        "pending_battle",
        "last_receipt",
        "pending_action",
    ):
        if k in saved:
            task.snapshot[k] = saved[k]
    task.snapshot["resumed_from"] = saved["run_id"]
    task.event("SUPPORT_RESUME", "复核原队和已选支援，禁止重发换人")


def resume_selector(task, saved, log, instance):
    """Resume a stopped cavern preview. A new live pair must still verify the final count."""
    from types import SimpleNamespace
    from .planning import valid
    from .route import check_stage

    if len(log) < 4 or not task.planning or not saved.get("incidents"):
        raise ValueError("缺少原副本预览或外部调次记录")
    click, sent, stop = log[-3:]
    receipt = sent.get("receipt") or {}
    facts = stop.get("facts") or {}
    runs = facts.get("runs")
    before = click.get("facts") or {}
    last = saved["incidents"][-1].get("delegation", {})
    completed = last.get("completed_ns") or 0
    point = saved.get("trace_point", {}).get("frame", {})
    ledger = saved.get("battles", [])
    confirmed = completed_runs(ledger)
    selection = saved.get("run_selector", {})
    if not (
        saved.get("mode") == "daily"
        and saved.get("status") == "STOPPED"
        and saved.get("preserved_for_review")
        and not saved.get("trial")
        and log[0].get("instance") == instance
        and instance
        and task.snapshot["account"] == saved.get("account")
        and str(task.day) == saved.get("game_day")
        and valid(saved.get("strategy"))
        and task.strategy == saved["strategy"]
        and saved.get("growth", {}).get("version") == task.planning.store.version
        and not saved.get("pending_battle")
        and not saved.get("rewards", {}).get("pending")
        and all(b.get("after") is not None for b in ledger)
        and len(ledger) == len(saved.get("decisions", []))
        and confirmed < saved["planned_runs"] <= saved["run_limit"] == task.limit
        and type(runs) is int
        and runs == selection.get("target") == min(5, saved["planned_runs"] - confirmed)
        and stop.get("intent") == "TIMEOUT"
        and stop.get("phase") == click.get("phase") == "stage"
        and stop.get("scene") == click.get("scene") == "STAGE"
        and not stop.get("issues")
        and stop.get("follows") == click.get("action_id")
        and stop["frame"] == point.get("frame_id")
        and click.get("intent") == saved.get("pending_action") == last.get("intent")
        and click.get("intent") in ("INCREASE_RUNS", "DECREASE_RUNS")
        and receipt == saved.get("last_receipt")
        and receipt.get("state") == "SENT"
        and receipt.get("frame_id") == click["frame"]
        and receipt.get("action") == "reviewed_click"
        and receipt["session_id"]
        == click["session_id"]
        == stop["session_id"]
        == point.get("session_id")
        and receipt["completed_ns"] < completed < point.get("captured_ns", 0)
        and 0 < time.perf_counter_ns() - completed < 900_000_000_000
        and before.get("runs") == selection.get("current")
        and all(before.get(k) == facts.get(k) for k in ("stage", "difficulty", "origin", "power"))
        and check_stage(
            task.strategy, SimpleNamespace(scene="STAGE", status="ok", facts=facts), runs=runs
        )
    ):
        raise ValueError("原副本、预算、实例或调次回执无法核实")
    task.origin, task.phase = "侵蚀隧洞", "stage"
    task.runs = saved["planned_runs"]
    task.expected_count = selection["expected"]
    for key in (
        "selection",
        "daily",
        "daily_before",
        "growth",
        "rewards",
        "allocation",
        "supply_check",
        "planned_runs",
        "run_limit",
        "claims",
        "incidents",
        "external_reviews",
        "decisions",
        "battles",
        "restarts",
        "events",
        "unresolved_drops",
        "run_selector",
        "power_allocation",
        "version",
    ):
        if key in saved:
            task.snapshot[key] = saved[key]
    if not task.reconcile_selector(
        SimpleNamespace(
            scene="STAGE", status="ok", facts=facts, issues=[], frame=SimpleNamespace(**point)
        )
    ):
        raise ValueError("外部调次未达到原方案，不重发")
    task.planning.frozen = True
    task.snapshot["resumed_from"] = saved["run_id"]
    task.snapshot["selector_resume"] = True
    task.snapshot["incidents"][-1].update(status="open")
    task.event("SELECTOR_RESUME", "保留原预算与结算，等待原副本次数和总价新双帧")


def resume_echo_preview(task, saved, log, instance):
    """Resume only the outstanding preview or settlement from this instance."""
    from .planning import valid
    from .policy import ECHO, weekly_step

    if len(log) < 4:
        raise ValueError("缺少完整周本日志")
    click, sent, stop = log[-3:]
    repeat = saved.get("pending_action") == "REPEAT_ECHO"
    settling = repeat or saved.get("pending_action") == "START_BATTLE"
    receipt = sent.get("receipt") or {}
    if not (
        log[0].get("instance") == instance
        and saved.get("status") in ("STOPPED", "REVIEW")
        and saved.get("mode") == "daily"
        and not saved.get("trial")
        and saved.get("account") == task.snapshot["account"]
        and saved.get("game_day") == str(task.day)
        and task.day.weekday() == 0
        and saved.get("pending_action") in ("START_BATTLE", "REPEAT_ECHO", "OPEN_ECHO")
        and not saved.get("rewards", {}).get("pending")
        and saved.get("growth", {}).get("version") == task.planning.store.version
        and saved.get("selection", {}).get("source") == "external_plan"
        and valid(saved["strategy"])
        and saved["strategy"] == task.strategy
        and 0 < saved["planned_runs"] <= saved["run_limit"] == task.limit
        and click.get("scene")
        == ("BATTLE_RESULT" if repeat else "TEAM" if settling else "ECHO_LIST")
        and click.get("intent") == saved["pending_action"]
        and receipt == saved.get("last_receipt")
        and receipt.get("state") == "SENT"
        and receipt["action"] == "reviewed_click"
        and receipt["frame_id"] == click["frame"]
        and receipt["session_id"] == click["session_id"] == stop["session_id"]
        and stop.get("scene")
        in (("BATTLE_RESULT", "UNKNOWN", "LOADING") if settling else ("STAGE",))
        and stop.get("intent") == "TIMEOUT"
        and stop.get("follows") == click["action_id"]
        and 0 < time.perf_counter_ns() - receipt["completed_ns"] < 900_000_000_000
    ):
        raise ValueError("周本续接缺少同一实例、策略、预算或未开战的导航证据")
    if settling:
        battle = saved.get("pending_battle") or {}
        stages = [r["facts"] for r in log if r.get("intent") == "OPEN_TEAM"]
        stage = stages[-1] if stages else {}
        if repeat:
            settled = saved.get("battles") or []
            prev = settled[-1] if settled else {}
            proof = click.get("facts") or {}
            if not (
                saved.get("allocation") == "weekly_then_cavern"
                and battle.get("repeat") is True
                and proof.get("success") is True
                and proof.get("echo_price") == 30
                and proof.get("echo_after") in (1, 2)
                and prev.get("origin") == ECHO
                and prev.get("echo_after") == proof["echo_after"] == battle.get("echo_before")
                and prev.get("after") == proof.get("power") == battle.get("before")
                and all(
                    stage.get(k) == battle[k] == prev.get(k)
                    for k in ("stage", "difficulty", "origin", "cost", "runs")
                )
                and battle["cost"] == 30
                and battle["runs"] == 1
                and "after" not in battle
                and completed_runs(settled) < saved["planned_runs"]
            ):
                raise ValueError("周本续战缺少同关扣费和剩余次数依据")
        elif not (
            battle.get("origin") == ECHO
            and battle.get("cost") == 30
            and battle.get("runs") == 1
            and battle.get("echo_before") in (1, 2, 3)
            and "after" not in battle
            and stage.get("remaining") == battle["echo_before"]
            and stage.get("power") == battle["before"]
            and all(
                stage.get(k) == battle[k] for k in ("stage", "difficulty", "origin", "cost", "runs")
            )
            and click["facts"].get("support") is True
            and click["facts"].get("support_slot") == battle["support_slot"]
            and completed_runs(saved["battles"]) < saved["planned_runs"]
        ):
            raise ValueError("周本开战回执缺少原关卡或助战依据")
        task.phase, task.origin = "battle", ECHO
        task.echo_remaining, task.echo_stage = battle["echo_before"], battle["stage"]
        task.snapshot["pending_battle"] = battle
        task.snapshot["echo_source"] = saved.get("echo_source") or saved["trace_point"]["journal"]
        task.snapshot["last_receipt"] = receipt
        task.snapshot["pending_action"] = saved["pending_action"]
        task.snapshot["echo_readback"] = True
    else:
        settled = saved.get("battles", [])
        if (
            saved.get("pending_battle")
            or len(settled) != len(saved.get("decisions", []))
            or completed_runs(settled) >= saved["planned_runs"]
            or any(
                b.get("origin") != ECHO
                or b.get("after") is None
                or b.get("echo_after") != b["echo_before"] - 1
                for b in settled
            )
            or (settled and settled[-1]["echo_after"] != click["facts"].get("remaining"))
        ):
            raise ValueError("周本预览与已核实的前序挑战不一致")
        view = dict(
            click["facts"], origin=ECHO, target=task.strategy["target"], game_day=str(task.day)
        )
        choice = weekly_step(task.strategy, view, task.clock())
        if choice.get("decision") != "SELECT_ECHO":
            raise ValueError("周本列表无法复核原关卡")
        task.phase, task.origin = "stage", ECHO
        task.echo_remaining, task.echo_stage = view["remaining"], choice["stage"]
    task.runs = saved["planned_runs"]
    task.planning.frozen = True
    for k in (
        "selection",
        "daily",
        "daily_before",
        "growth",
        "rewards",
        "allocation",
        "planned_runs",
        "run_limit",
        "claims",
        "incidents",
        "external_reviews",
        "decisions",
        "battles",
    ):
        if k in saved:
            task.snapshot[k] = saved[k]
    task.snapshot["resumed_from"] = saved["run_id"]
    task.event(
        "ECHO_RESUME", "恢复周本结算，禁止再次开战" if settling else "原周本预览等待新双帧核对"
    )


def resume_result(
    task,
    snapshot,
    log,
    instance,
    hwnd,
    *,
    prior=None,
    plan_request=None,
    plan_answer=None,
    historical=False,
):
    """Recover only a recent, confirmed start. Never recover a pending click."""
    error = ValueError("缺少同一实例、本游戏日、相同策略和已发起挑战的回执")
    if len(log) < 3 or log[0].get("instance") != instance:
        raise error
    if log[-1].get("intent") == "TIMEOUT":
        log = log[:-1]
    start, receipt = log[-2], log[-1].get("receipt", {})
    battle = snapshot.get("pending_battle") or {}
    revision = task.strategy.get("revision")
    modern = False
    if prior is not None and plan_request is not None and plan_answer is not None:
        from apps.terra import validate

        validate(plan_request, plan_answer)
        ident = plan_request.get("identity", {})
        evidence = plan_request.get("snapshot", {})
        target = task.strategy.get("target")
        selection = snapshot.get("selection", {})
        growth = snapshot.get("growth", {})
        modern = bool(
            plan_request.get("kind") == "plan"
            and plan_request.get("mode") == "live"
            and plan_request.get("game") == "starrail"
            and plan_answer.get("choice") == "adopt"
            and ident.get("game") == "starrail"
            and ident.get("day") == snapshot.get("game_day")
            and ident.get("version") == growth.get("version")
            and ident.get("target") == target
            and growth.get("target") == target
            and growth.get("planner") == "ready"
            and growth.get("analysis") == plan_answer.get("reason")
            and selection.get("source") == "external_plan"
            and selection.get("selected_for") == target
            and prior.get("target") == target
            and prior.get("checked_at")
            and evidence
            and all(prior.get(k) == v for k, v in evidence.items())
            and plan_request.get("candidate", {}).get("strategy")
            == task.strategy
            == snapshot.get("strategy")
            and snapshot.get("account") == selection.get("account")
            and snapshot.get("run_limit") == task.limit
        )
    start_frame = receipt.get("frame_id")
    session = receipt.get("session_id", "")
    if (
        not revision
        or revision != snapshot.get("revision")
        or revision != log[0].get("revision")
        or snapshot.get("status") != "STOPPED"
        or snapshot.get("game_day") != task.day.isoformat()
        or not (
            modern
            or (
                snapshot.get("build", {}).get("target") == task.strategy["target"]
                and snapshot.get("build_verified_at")
            )
        )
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
        or not 0 < time.perf_counter_ns() - receipt.get("completed_ns", 0)
        or (
            not historical
            and time.perf_counter_ns() - receipt.get("completed_ns", 0) >= 900_000_000_000
        )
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
    return modern


def historical_result(log, instance, hwnd, processor, battle):
    """Re-read the original result as history, never as an input-capable frame."""
    from visual_processing.trace import load_sample
    from .route import verified_cost

    row = log[-1]
    receipt = log[-2].get("receipt", {})
    if row.get("intent") != "TIMEOUT" or row.get("scene") != "BATTLE_RESULT":
        raise ValueError("原始日志没有结算帧")
    manifest = (TRACE_ROOT.parent / row["sample"] / "sample.json").resolve()
    if not manifest.is_relative_to(TRACE_ROOT.resolve()):
        raise ValueError("结算帧不在采集目录")
    sample, frame = load_sample(manifest)
    source = sample["source"]
    if (
        source["pid"] != instance["pid"]
        or source["process_started"] != instance["started"]
        or source["hwnd"] != hwnd
        or source["session_id"] != receipt.get("session_id")
        or source["frame_id"] != row["frame"]
        or source["captured_ns"] <= receipt.get("completed_ns", 0)
    ):
        raise ValueError("结算帧与原开战回执不属于同一实例")
    obs = asyncio.run(processor.process(frame))
    facts = obs.facts
    if (
        obs.scene != "BATTLE_RESULT"
        or facts.get("success") is not True
        or facts.get("runs") != battle.get("runs")
        or not verified_cost(
            battle["before"], facts.get("power") or {}, battle["payment"], battle["cost"]
        )
    ):
        raise ValueError("原结算与次数或余额不一致")
    return dict(
        after=facts["power"],
        runs=facts["runs"],
        hwnd=hwnd,
        sample=str(manifest),
        sha256=sample["trace"]["sha256"],
        captured_ns=source["captured_ns"],
    )


def blocked_honor_result(saved, log, instance, hwnd, *, navigation=None, relogin=None, entry=None):
    """Accept only a helper rejection known to precede button-down."""
    from visual_processing.trace import load_sample

    error = ValueError("未证明勋礼输入在按下前被拒")
    events = saved.get("events") or []
    row = log[-1] if log else {}
    blocked = [i for i, event in enumerate(events) if event.get("code") == "POINT_BLOCKED"]
    later = events[blocked[-1] + 1 :] if blocked else []
    previous = events[blocked[-1]].get("last_receipt", {}) if blocked else {}
    if navigation is not None:
        nav = (
            navigation[:-1]
            if navigation and navigation[-1].get("intent") == "TIMEOUT"
            else navigation
        )
        if (
            len(nav) != 5
            or nav[0].get("instance") != instance
            or [nav[1].get("intent"), nav[3].get("intent")] != ["OPEN_PHONE", "OPEN_HONOR"]
            or nav[1].get("scene") != "WORLD"
            or nav[3].get("scene") != "PHONE"
            or nav[2].get("receipt", {}).get("state") != "SENT"
            or nav[4].get("receipt", {}).get("state") != "SENT"
            or nav[2].get("receipt", {}).get("action") != "escape"
            or nav[4].get("receipt", {}).get("action") != "reviewed_click"
            or (relogin is None and nav[4].get("receipt") != saved.get("last_receipt"))
            or any(
                e.get("last_receipt")
                not in (
                    previous,
                    nav[2].get("receipt"),
                    nav[4].get("receipt"),
                    saved.get("last_receipt"),
                    relogin[2].get("receipt") if relogin and len(relogin) > 2 else None,
                )
                for e in later
            )
            or saved.get("pending_action")
            != (
                "ENTER"
                if entry is not None
                else "ACK_DISCONNECT"
                if relogin is not None
                else "OPEN_HONOR"
            )
        ):
            raise error
        for item, receipt in ((nav[1], nav[2]["receipt"]), (nav[3], nav[4]["receipt"])):
            path = (TRACE_ROOT.parent / item["sample"] / "sample.json").resolve()
            if not path.is_relative_to(TRACE_ROOT.resolve()):
                raise error
            sample, _ = load_sample(path)
            src = sample["source"]
            if (
                src["pid"] != instance["pid"]
                or src["process_started"] != instance["started"]
                or src["hwnd"] != hwnd
                or src["frame_id"] != item["frame"]
                or receipt.get("frame_id") != item["frame"]
                or receipt.get("session_id") != src["session_id"]
                or src["ready_ns"] > receipt.get("completed_ns", 0)
            ):
                raise error
        if relogin is not None:
            seq = relogin[:-1] if relogin and relogin[-1].get("intent") == "TIMEOUT" else relogin
            if (
                len(seq) != 3
                or seq[0].get("instance") != instance
                or seq[1].get("scene") != "NETWORK_ERROR"
                or seq[1].get("intent") != "ACK_DISCONNECT"
                or seq[1].get("facts", {}).get("network_verified") is not True
                or (entry is None and seq[2].get("receipt") != saved.get("last_receipt"))
                or seq[2].get("receipt", {}).get("state") != "SENT"
            ):
                raise error
            path = (TRACE_ROOT.parent / seq[1]["sample"] / "sample.json").resolve()
            if not path.is_relative_to(TRACE_ROOT.resolve()):
                raise error
            sample, _ = load_sample(path)
            src, receipt = sample["source"], seq[2]["receipt"]
            if (
                src["pid"] != instance["pid"]
                or src["process_started"] != instance["started"]
                or src["hwnd"] != hwnd
                or src["frame_id"] != seq[1]["frame"]
                or receipt.get("frame_id") != src["frame_id"]
                or receipt.get("session_id") != src["session_id"]
                or src["ready_ns"] > receipt.get("completed_ns", 0)
            ):
                raise error
        if entry is not None:
            seq = entry[:-1] if entry and entry[-1].get("intent") == "TIMEOUT" else entry
            if (
                len(seq) != 3
                or seq[0].get("instance") != instance
                or seq[1].get("scene") != "ENTRY"
                or seq[1].get("intent") != "ENTER"
                or seq[2].get("receipt") != saved.get("last_receipt")
                or seq[2].get("receipt", {}).get("state") != "SENT"
            ):
                raise error
            path = (TRACE_ROOT.parent / seq[1]["sample"] / "sample.json").resolve()
            if not path.is_relative_to(TRACE_ROOT.resolve()):
                raise error
            sample, _ = load_sample(path)
            src, receipt = sample["source"], seq[2]["receipt"]
            if (
                src["pid"] != instance["pid"]
                or src["process_started"] != instance["started"]
                or src["hwnd"] != hwnd
                or src["frame_id"] != seq[1]["frame"]
                or receipt.get("frame_id") != src["frame_id"]
                or receipt.get("session_id") != src["session_id"]
                or src["ready_ns"] > receipt.get("completed_ns", 0)
            ):
                raise error
    if (
        not log
        or log[0].get("instance") != instance
        or saved.get("status") != "STOPPED"
        or not blocked
        or any(e.get("code") not in ("UNVERIFIED", "FRAME_TIMEOUT") for e in later)
        or (
            navigation is None
            and (
                saved.get("pending_action") != "CLAIM_HONOR"
                or saved.get("last_receipt") != previous
            )
        )
        or saved.get("rewards", {}).get("pending") != "claim_battle_pass"
        or row.get("intent") != "CLAIM_HONOR"
        or row.get("scene") != "NAMELESS_HONOR"
        or row.get("facts") != saved.get("missions")
        or row.get("phase") != "missions"
        or row.get("facts", {}).get("tab") != "任务"
        or row.get("facts", {}).get("claim_all") is not True
        or not saved.get("resume_only")
        or saved.get("pending_battle")
        or len(saved.get("battles", [])) != 1
        or saved["battles"][0].get("drops_status") != "unknown"
    ):
        raise error
    source_code = Path(__file__).resolve().parents[2] / "ext_intf" / "native" / "InputOnce.cs"
    if source_code.stat().st_mtime >= saved.get("worker_started", 0):
        raise error
    manifest = (TRACE_ROOT.parent / row["sample"] / "sample.json").resolve()
    if not manifest.is_relative_to(TRACE_ROOT.resolve()):
        raise error
    sample, _ = load_sample(manifest)
    source = sample["source"]
    if (
        source["pid"] != instance["pid"]
        or source["process_started"] != instance["started"]
        or source["hwnd"] != hwnd
        or source["frame_id"] != row["frame"]
        or source["session_id"] != previous.get("session_id")
        or previous.get("frame_id", 0) >= source["frame_id"]
        or previous.get("state") != "SENT"
        or source["captured_ns"] <= previous.get("completed_ns", 0)
    ):
        raise error
    return dict(
        hwnd=hwnd,
        captured_ns=source["captured_ns"],
        facts=row["facts"],
        sample=str(manifest),
        sha256=sample["trace"]["sha256"],
    )


def sent_honor_result(saved, log, instance, hwnd):
    """Prove the actual sent claim and its independent post-action observation."""
    from visual_processing.trace import load_sample
    from .honor import confirmed_gain
    from .route import complete

    error = ValueError("勋礼领取回执或结果证据不完整")
    if (
        len(log) < 4
        or log[0].get("instance") != instance
        or saved.get("status") != "REVIEW"
        or saved.get("pending_action") != "CLAIM_HONOR"
        or not complete(saved.get("daily", {}))
        or saved.get("rewards", {}).get("pending") != "claim_battle_pass"
        or saved.get("blocked_input_recheck", {}).get("state") != "not_sent"
    ):
        raise error
    before, receipt_row, after = log[-3:]
    receipt = receipt_row.get("receipt", {})
    if (
        before.get("intent") != "CLAIM_HONOR"
        or before.get("scene") != "NAMELESS_HONOR"
        or before.get("facts") != saved.get("missions")
        or receipt != saved.get("last_receipt")
        or receipt.get("state") != "SENT"
        or receipt.get("action") != "reviewed_click"
        or receipt.get("frame_id") != before.get("frame")
        or after.get("intent") != "REVIEW"
        or after.get("scene") != "NAMELESS_HONOR"
        or after.get("facts", {}).get("tab") != "任务"
        or after.get("facts", {}).get("claim_all") is not False
        or after.get("facts", {}).get("missions_badge") is not False
    ):
        raise error
    try:
        gain = confirmed_gain(before["facts"], after["facts"])
    except (KeyError, TypeError, ValueError) as exc:
        raise error from exc
    for row in (before, after):
        path = (TRACE_ROOT.parent / row["sample"] / "sample.json").resolve()
        if not path.is_relative_to(TRACE_ROOT.resolve()):
            raise error
        sample, _ = load_sample(path)
        source = sample["source"]
        if (
            source["pid"] != instance["pid"]
            or source["process_started"] != instance["started"]
            or source["hwnd"] != hwnd
            or source["frame_id"] != row["frame"]
            or source["session_id"] != receipt["session_id"]
            or (row is before and source["ready_ns"] > receipt["completed_ns"])
            or (row is after and source["captured_ns"] <= receipt["completed_ns"])
        ):
            raise error
    return dict(
        hwnd=hwnd,
        captured_ns=source["captured_ns"],
        facts=after["facts"],
        gain=gain,
        sample=str(path),
        sha256=sample["trace"]["sha256"],
    )


def resume_supply(saved, log, instance):
    """Bind a stopped first-step receipt to its original, still running client."""
    if len(log) < 4 or not instance or log[0].get("instance") != instance:
        raise ValueError("补给日志与游戏实例不符")
    click, receipt, end = log[-3], log[-2].get("receipt") or {}, log[-1]
    card = saved.get("supply") or {}
    days = card.get("days")
    last = saved.get("last_observation") or {}
    if (
        saved.get("pending_action") != "CLAIM_SUPPLY"
        or saved.get("trial") is not False
        or saved.get("mode") != "daily"
        or not saved.get("preserved_for_review")
        or saved.get("battles")
        or saved.get("claims")
        or saved.get("pending_battle")
        or saved.get("rewards", {}).get("pending")
        or card.get("confirmed")
        or type(days) is not int
        or not 1 <= days <= 999
        or card.get("status") != "pending"
        or click.get("intent") != "CLAIM_SUPPLY"
        or end.get("intent") != "TIMEOUT"
        or not click.get("action_id")
        or end.get("follows") != click["action_id"]
        or any(
            r.get("scene") != "TRAIN_SUPPLY"
            or r.get("issues")
            or r.get("facts", {}).get("supply_days") != days
            for r in (end, click)
        )
        or receipt != saved.get("last_receipt")
        or receipt.get("state") != "SENT"
        or receipt.get("action") != "reviewed_click"
        or not receipt.get("completed_ns")
        or not receipt.get("session_id")
        or receipt["session_id"] != click.get("session_id")
        or end.get("session_id") != receipt["session_id"]
        or last.get("session_id") != receipt["session_id"]
        or receipt.get("frame_id") != click.get("frame")
        or end.get("frame") != last.get("frame_id")
    ):
        raise ValueError("不能核实上次列车补给的第一步，保留原记录")
    return days, receipt["completed_ns"]


def reviewed_prefix(rows, decisions, count):
    """Reconstruct only confirmed item transitions. A mark alone is never a receipt."""
    from .agent import _identity

    if (
        type(count) is not int
        or not 1 <= count <= 20
        or not isinstance(decisions, list)
        or len(decisions) >= count
    ):
        raise ValueError("遗器批次长度不符")
    expected = ["none"] * count
    intents = {"MARK_LOCK": "lock", "MARK_DISCARD": "discard", "KEEP": "none"}
    actions = [("OPEN_DROPS", "BATTLE_RESULT", None)]
    for index, choice in enumerate(decisions):
        if choice not in intents:
            raise ValueError("遗器判定未完成")
        if choice != "KEEP":
            actions.append((choice, "RELIC", "none"))
        expected[index] = intents[choice]
        actions.append(("NEXT_DROP", "RELIC", expected[index]))
    if len(rows) != 2 * len(actions):
        raise ValueError("详情点击或回执数不符")
    previous = None
    session = rows[0].get("session_id")
    for (intent, scene, mark), action, item in zip(actions, rows[::2], rows[1::2]):
        receipt, f = item.get("receipt", {}), action.get("facts", {})
        if (
            not session
            or action.get("intent") != intent
            or action.get("scene") != scene
            or action.get("session_id") != session
            or receipt.get("session_id") != session
            or receipt.get("frame_id") != action.get("frame")
            or receipt.get("state") != "SENT"
            or receipt.get("action") != "reviewed_click"
            or type(action.get("frame")) is not int
            or action.get("action_id") != f"{session}/{action['frame']}"
            or (
                previous
                and (
                    action.get("follows") != previous["action_id"]
                    or action["frame"] <= previous["frame"]
                )
            )
            or (mark is not None and f.get("mark") != mark)
            or (mark in ("discard", "lock") and _identity(f) != _identity(previous["facts"]))
        ):
            raise ValueError("详情标记、翻页或动作身份未核实")
        previous = action
    return expected


def resume_unmarked(task, saved, log, instance):
    """Resume read-only reconciliation of a partial batch. Never mark or battle again."""
    from .agent import ReviewDrops
    from .route import verified_cost

    if not instance or len(log) < 4 or log[0].get("instance") != instance:
        raise ValueError("遗器日志与游戏实例不匹配")
    click, receipt, end = log[-3], log[-2].get("receipt", {}), log[-1]
    starts = [i for i, row in enumerate(log) if row.get("intent") == "OPEN_DROPS"]
    if len(starts) != 1:
        raise ValueError("结算入口不唯一")
    facts, battle = log[starts[0]].get("facts", {}), saved.get("pending_battle") or {}
    count = battle.get("gold_drops")
    expected = reviewed_prefix(log[starts[0] : -1], battle.get("decisions"), count)
    if (
        saved.get("pending_action") != click.get("intent")
        or saved.get("battles")
        or saved.get("trial") is not False
        or saved.get("mode") != "daily"
        or saved.get("rewards", {}).get("pending")
        or not click.get("action_id")
        or end.get("follows") != click["action_id"]
        or end.get("intent") != "TIMEOUT"
        or end.get("issues") != ["unsupported_relic_layout"]
        or type(end.get("frame")) is not int
        or end["frame"] <= click["frame"]
        or receipt != saved.get("last_receipt")
        or receipt.get("state") != "SENT"
        or receipt.get("action") != "reviewed_click"
        or receipt.get("frame_id") != click.get("frame")
        or not receipt.get("session_id")
        or receipt["session_id"] != click.get("session_id")
        or end.get("session_id") != receipt["session_id"]
        or facts.get("success") is not True
        or facts.get("power") != battle.get("after")
        or battle.get("origin") != "侵蚀隧洞"
        or facts.get("runs") != battle.get("runs")
        or type(count) is not int
        or not 1 <= count <= 20
        or facts.get("gold_drops") != count
        or facts.get("marks") != ["none"] * count
        or not verified_cost(battle["before"], battle["after"], battle["payment"], battle["cost"])
    ):
        raise ValueError("缺少同批未标记的结算、详情和回执，禁止续接")
    keep = (
        "battles",
        "claims",
        "selection",
        "strategy",
        "growth",
        "supply",
        "supply_check",
        "daily",
        "daily_before",
        "planned_runs",
        "pending_battle",
        "rewards",
        "pending_action",
        "last_receipt",
        "login_retries",
        "resource_retries",
        "external_reviews",
        "restarts",
        "events",
        "incidents",
    )
    task.snapshot.update({k: saved[k] for k in keep if k in saved})
    task.snapshot.update(resume_only=True, detail_origin=click["action_id"])
    task.strategy = saved["strategy"]
    task.runs, task.origin = battle["runs"], battle["origin"]
    task.phase = "drops"
    task.drops = ReviewDrops(task.strategy, target=task.strategy["target"], origin=task.origin)
    task.drops.phase, task.drops.expected = "item", expected


async def execute(profile, task, processor, instance, args, check_stop):
    journal = TRACE_ROOT.parent / f"route-{uuid4().hex}.jsonl"

    def event(**fields):
        if args.record:
            with journal.open("a", encoding="utf8") as out:
                print(json.dumps(fields, ensure_ascii=False), file=out)

    def sent(receipt):
        task.snapshot["last_receipt"] = asdict(receipt)
        event(receipt=task.snapshot["last_receipt"])
        evidence.dispatch(receipt.state, receipt=task.snapshot["last_receipt"])
        inspection.emit("receipt", data=task.snapshot["last_receipt"])

    samples = {}

    def save(frame):
        if not args.record:
            return None
        key = frame.session_id, frame.frame_id
        if key not in samples:
            samples[key] = record_frame(frame)
        return samples[key]

    evidence = RouteEvidence(task, journal if args.record else None, save)

    def checkpoint(event_name, obs, payload):
        # Keep the original input/receipt journal replayable. State evidence lives
        # alongside it and reuses the same sample when the frame is also an action.
        row = dict(
            event=event_name, phase=task.phase, at=datetime.now(timezone.utc).isoformat(), **payload
        )
        if obs:
            path = save(obs.frame)
            row.update(
                observed=obs.scene,
                frame_id=obs.frame.frame_id,
                issues=obs.issues,
                session_id=obs.frame.session_id,
                action_id=evidence.action.get("action_id"),
            )
            if path:
                row["sample"] = str(path.parent.relative_to(TRACE_ROOT.parent))
        if args.record:
            side = journal.parent / "supervision" / journal.name
            side.parent.mkdir(exist_ok=True)
            with side.open("a", encoding="utf8") as stream:
                print(json.dumps(row, ensure_ascii=False), file=stream)
        if event_name == "BOUNDARY":
            return
        if event_name == "NOT_SENT":
            event(not_sent=payload["intent"], frame=obs.frame.frame_id, reason=payload["reason"])
        task.snapshot["self_check"] = row
        publish(task.snapshot, "RUNNING", event_name)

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
        path = save(obs.frame)
        info = dict(
            frame=obs.frame.frame_id,
            phase=task.phase,
            scene=obs.scene,
            intent=intent,
            session_id=obs.frame.session_id,
            issues=obs.issues,
            reason=step.reason if step else "",
        )
        if step:
            info.update(evidence.decision(step))
        else:
            info["follows"] = evidence.action.get("action_id")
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
        evidence,
        VisualInterface(
            profile,
            fps=5 if inspection.enabled() else 2,
            reference_1080=True,
            shared=getattr(args, "advisor", None) is not None,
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
        if getattr(task, "historical_settlement", None):
            # Old evidence can account for a settlement, never authorize input.
            # Require two independent fresh frames of the same instance and stage.
            pair = []
            for _ in range(2):
                frame = camera.capture()
                if (
                    frame.origin != "WGC"
                    or not frame.input_ready
                    or not frame.window.is_foreground
                    or frame.window.pid != instance["pid"]
                    or frame.window.hwnd != task.historical_settlement["hwnd"]
                    or frame.captured_ns <= task.historical_settlement["captured_ns"]
                    or identity(profile, frame.window.pid) != instance
                ):
                    raise LaunchError("STALE_WINDOW", "对账时窗口身份或焦点不符")
                observation = await evidence.recheck(processor, frame)
                if (
                    observation.scene != "STAGE"
                    or observation.facts.get("stage") != task.strategy["stage"]
                    or observation.facts.get("difficulty") != task.strategy["difficulty"]
                ):
                    raise LaunchError("UNVERIFIED", "对账时未确认原关卡页面")
                pair.append(observation)
            a, b = (o.frame for o in pair)
            if (
                a.session_id != b.session_id
                or b.frame_id != a.frame_id + 1
                or not 0 < b.captured_ns - a.captured_ns <= 1_300_000_000
            ):
                raise LaunchError("UNVERIFIED", "对账需要连续新帧")
            settlement = task.historical_settlement
            battle = task.snapshot.pop("pending_battle")
            battle.update(
                after=settlement["after"], drops_status="unknown", result_evidence=settlement
            )
            task.snapshot["battles"].append(battle)
            task.snapshot["unresolved_drops"] = dict(
                stage=battle["stage"], status="unknown", reason="结算页已离开，未逐件核验"
            )
            incidents.record(
                task,
                pair[-1],
                "drops",
                "left_settlement",
                unresolved=True,
                reason=task.snapshot["unresolved_drops"]["reason"],
            )
            task.snapshot.pop("pending_action", None)
            task.phase = "exited"
            task.event("RECONCILED", "原结算和余额已核对；遗器未知，禁止本轮再战")
            checkpoint("RECONCILED", pair[-1], dict(drops="unknown", runs=battle["runs"]))
        if getattr(task, "claimed_honor", None):
            gate, pair = task.claimed_honor, []
            keys = (
                "tab",
                "level",
                "xp",
                "weekly_xp",
                "claim_all",
                "claim_active",
                "missions_badge",
            )
            for _ in range(2):
                frame = camera.capture()
                if (
                    frame.origin != "WGC"
                    or not frame.input_ready
                    or not frame.window.is_foreground
                    or frame.window.pid != instance["pid"]
                    or frame.window.hwnd != gate["hwnd"]
                    or frame.captured_ns <= gate["captured_ns"]
                    or identity(profile, frame.window.pid) != instance
                ):
                    raise LaunchError("STALE_WINDOW", "勋礼结果复核时窗口身份或焦点不符")
                observation = await evidence.recheck(processor, frame)
                if (
                    observation.scene != "NAMELESS_HONOR"
                    or observation.status != "ok"
                    or any(observation.facts.get(k) != gate["facts"].get(k) for k in keys)
                ):
                    raise LaunchError("UNVERIFIED", "勋礼结果未能用新帧确认")
                pair.append(observation)
            a, b = (o.frame for o in pair)
            if (
                a.session_id != b.session_id
                or b.frame_id != a.frame_id + 1
                or not 0 < b.captured_ns - a.captured_ns <= 1_300_000_000
            ):
                raise LaunchError("UNVERIFIED", "勋礼结果需要连续新帧")
            checkpoint(
                "HONOR_RESULT_RECHECKED", pair[-1], dict(gain=gate["gain"], source=gate["sample"])
            )
        if getattr(task, "blocked_honor", None):
            from .supervision import world_evidence

            gate, pair = task.blocked_honor, []
            for _ in range(2):
                frame = camera.capture()
                if (
                    frame.origin != "WGC"
                    or not frame.input_ready
                    or not frame.window.is_foreground
                    or frame.window.pid != instance["pid"]
                    or frame.window.hwnd != gate["hwnd"]
                    or frame.captured_ns <= gate["captured_ns"]
                    or identity(profile, frame.window.pid) != instance
                ):
                    raise LaunchError("STALE_WINDOW", "勋礼复核时窗口身份或焦点不符")
                observation = await evidence.recheck(processor, frame)
                keys = (
                    "tab",
                    "level",
                    "xp",
                    "weekly_xp",
                    "claim_all",
                    "claim_active",
                    "missions_badge",
                )
                same_honor = (
                    observation.scene == "NAMELESS_HONOR"
                    and observation.status == "ok"
                    and all(observation.facts.get(k) == gate["facts"].get(k) for k in keys)
                )
                login = getattr(args, "resume_login", None) and (
                    (
                        observation.scene == "ENTRY"
                        and observation.status == "ok"
                        and sum(
                            e.get("id") == "enter"
                            and (
                                not getattr(args, "resume_entry", None)
                                or e.get("label") == "点击进入"
                            )
                            for e in observation.elements
                        )
                        == 1
                    )
                    or world_evidence(observation)
                )
                network = (
                    getattr(args, "resume_network", None)
                    and not getattr(args, "resume_login", None)
                    and observation.scene == "NETWORK_ERROR"
                    and observation.facts.get("network_verified") is True
                    and sum(e.get("id") == "network_ack" for e in observation.elements) == 1
                )
                if not (
                    login
                    or network
                    or (
                        not getattr(args, "resume_network", None)
                        and (same_honor or world_evidence(observation))
                    )
                ):
                    raise LaunchError("UNVERIFIED", "勋礼状态已变化，保留未决")
                pair.append(observation)
            a, b = (o.frame for o in pair)
            if (
                pair[0].scene != pair[1].scene
                or a.session_id != b.session_id
                or b.frame_id != a.frame_id + 1
                or not 0 < b.captured_ns - a.captured_ns <= 1_300_000_000
            ):
                raise LaunchError("UNVERIFIED", "勋礼复核需要连续新帧")
            task.snapshot["blocked_input_recheck"] = dict(
                code="POINT_BLOCKED",
                source=gate["sample"],
                source_sha256=gate["sha256"],
                state="awaiting_honor",
            )
            if getattr(args, "resume_login", None):
                task.phase = "entry"
            elif pair[-1].scene == "NETWORK_ERROR":
                task.phase = "network_relogin"
            elif pair[-1].scene == "WORLD":
                task.phase = "blocked_world"
            else:
                task.confirm_blocked_honor(pair[-1])
            checkpoint("BLOCKED_INPUT_RECHECKED", pair[-1], dict(result="awaiting_honor"))
        # Let loading finish in the background. Request focus only on an expected scene.
        waits = dict(WAITS)
        if inspection.enabled():
            waits.update(
                {k: (max(seconds, 35), expected) for k, (seconds, expected) in WAITS.items()}
            )
        if not getattr(args, "owned", False):
            waits[None] = (ATTACH_TIMEOUT, waits[None][1])
        if task.phase == "friend" and task.snapshot.get("resumed_from"):
            waits[None] = (15, {"SUPPORT"})
        elif task.phase == "stage" and task.snapshot.get("resumed_from"):
            waits[None] = (15, {"STAGE"})
        elif task.phase == "drops":
            # An already-settled instance can return to its stage on a timer.
            resumed = task.snapshot.get("resume_only") and task.snapshot.get("detail_origin")
            waits[None] = (20, {"RELIC", "STAGE"} if resumed else {"RELIC"})
        elif task.phase == "supply_result":
            waits[None] = WAITS["CLAIM_SUPPLY"]
        elif task.phase == "battle":
            waits[None] = (60, {"BATTLE_RESULT"})
        elif getattr(task, "historical_settlement", None):
            waits[None] = (30, {"STAGE"})
        elif getattr(task, "claimed_honor", None):
            waits[None] = (30, {"NAMELESS_HONOR"})
        elif getattr(task, "blocked_honor", None):
            waits[None] = (
                (120, {"ENTRY", "WORLD", "TRAIN_SUPPLY"})
                if getattr(args, "resume_login", None)
                else (
                    30,
                    {"NETWORK_ERROR"}
                    if getattr(args, "resume_network", None)
                    else {"NAMELESS_HONOR", "WORLD"},
                )
            )
        intercept = None
        if not (task.refresh_only or task.trial or args.resume_battle):
            from version_manager.starrail import installed

            def guard():
                check_stop()
                if game_day(task.clock()) != task.day:
                    raise LaunchError("DAY_CHANGED", "签到时游戏日已变更")

            def signin_checkpoint():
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
                signin_checkpoint,
                guard,
                record=args.record,
            )

            def intercept(frame, scene):
                # The event SM owns the named activity and its pending receipt.
                if task.phase not in ("entry", "world", "after_supply", "supply_result"):
                    return False
                return menu.signin(frame, scene)

        return await run_task(
            task,
            camera,
            processor,
            control,
            timeout=35 if inspection.enabled() else 30,
            max_steps=320,
            intercept=intercept,
            waits=waits,
            report=report,
            failure=report,
            check_stop=check_stop,
            sent=sent,
            advisor=getattr(args, "advisor", None),
            owned=getattr(args, "owned", False),
            checkpoint=checkpoint,
            evidence=evidence,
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
        "--keep-on-review",
        action="store_true",
        help="有人监控时在未解决的异常处保留本轮窗口，便于现场核查",
    )
    parser.add_argument(
        "--terra-session", help="常驻 Terra 正在监听的本轮私有会话 ID，配合 --terra"
    )
    parser.add_argument("--terra", action="store_true", help="由本机指定的 Terra 会话规划和复核")
    parser.add_argument(
        "--claude", action="store_true", help="使用本机绑定的 Claude 会话规划和复核"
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
        "--resume-echo", action="store_true", help="接续原实例的周本预览或结算，不重发开战操作"
    )
    parser.add_argument(
        "--resume-selector", action="store_true", help="在原实例核实外部调整后的次数，不再加次"
    )
    parser.add_argument("--resume-phone", action="store_true", help="接续每日五档已核实的手机菜单")
    parser.add_argument(
        "--resume-support", action="store_true", help="核对同一实例已换入的好友，不重发换人"
    )
    parser.add_argument("--echo-source", type=Path, help="只读复核停止后引用原开战记录")
    parser.add_argument(
        "--resume-battle", type=Path, help="用同一实例最近的开战回执续接结算，不允许再次开战"
    )
    parser.add_argument("--resume-plan", type=Path, help="正式规划续接所用的本轮原始请求目录")
    parser.add_argument(
        "--reconcile-exited", action="store_true", help="只读对账已离开结算页的原场，禁止再次挑战"
    )
    parser.add_argument("--resume-blocked", type=Path, help="按下前受阻的本轮免费勋礼原日志")
    parser.add_argument("--resume-original", type=Path, help="本轮战斗停止时的原始快照")
    parser.add_argument(
        "--resume-network", type=Path, help="受阻后的安全导航日志；仅从断网提示重登并禁止再战"
    )
    parser.add_argument("--resume-login", type=Path, help="断网提示已确认后的原始回执日志")
    parser.add_argument("--resume-entry", type=Path, help="开始游戏已发送后的原始回执日志")
    parser.add_argument("--resume-honor", type=Path, help="勋礼领取已发送后需要核验的原日志")
    parser.add_argument(
        "--resume-supply", type=Path, help="从原实例的列车补给第一步回执继续，只允许一次确认"
    )
    parser.add_argument(
        "--resume-drops", type=Path, help="从已核实结算的未标记详情继续，仅对账和领奖"
    )
    parser.add_argument("--trial", action="store_true", help="明确执行一次专项测试，即使活跃度已满")
    parser.add_argument("--max-runs", type=int, choices=range(6), help="显式总次数上限，包含周本")
    args = parser.parse_args(argv)
    args.implicit_budget = args.max_runs is None
    if args.implicit_budget:
        args.max_runs = 5
    args.queue_cancel = cancel
    if args.resume_drops and (
        args.resume_supply
        or args.launch
        or args.launch_if_needed
        or args.trial
        or args.refresh_build
        or args.resume_battle
        or not args.execute
        or not args.record
    ):
        parser.error("--resume-drops 只用于原窗口的 --execute --record")
    if args.resume_supply and (
        not args.execute
        or args.launch
        or args.launch_if_needed
        or args.trial
        or args.refresh_build
        or args.resume_battle
        or not args.record
    ):
        parser.error("--resume-supply 只用于原窗口的 --execute --record")
    args.advisor = None
    if args.resume_selector and (
        not args.claude
        or not args.execute
        or not args.implicit_budget
        or args.resume_phone
        or args.resume_support
        or args.resume_echo
        or args.launch
        or args.launch_if_needed
        or args.resume_supply
        or args.resume_drops
        or args.resume_battle
        or args.refresh_build
        or args.trial
    ):
        parser.error("--resume-selector 仅用于原窗口受监督的正式每日，沿用原预算")
    if args.resume_phone and args.resume_support:
        parser.error("请选择一个续接节点")
    if (args.resume_phone or args.resume_support) and (
        not args.execute
        or not args.record
        or args.trial
        or args.resume_echo
        or not (args.terra_session or args.claude)
        or args.launch
        or args.launch_if_needed
        or args.resume_supply
        or args.resume_drops
        or args.resume_battle
        or args.refresh_build
    ):
        parser.error("--resume-phone 只用于原实例的受监督正式每日")
    if args.echo_source and not args.resume_echo:
        parser.error("--echo-source 仅适用于 --resume-echo")
    if args.resume_echo and (
        not (args.terra_session or args.claude)
        or args.launch
        or args.launch_if_needed
        or args.resume_supply
        or args.resume_drops
        or args.resume_battle
        or args.refresh_build
    ):
        parser.error("--resume-echo 只用于原实例的受监督正式每日")
    if args.terra_session and not args.terra:
        parser.error("--terra-session 需要 --terra")
    if args.claude and args.terra:
        parser.error("Claude 与 Terra 不能同时接管")
    if args.terra or args.claude:
        if (
            not args.execute
            or provider
            or args.local_only
            or args.demo_default
            or args.strategy
            or args.trial
            or args.refresh_build
            or args.resume_battle
        ):
            parser.error("外部监督仅用于普通每日，不与其他策略来源并用")
        from apps.terra import live_advisor

        args.record = True
        args.advisor = provider = live_advisor(
            "starrail", claude=args.claude, cancel=cancel, session=args.terra_session
        )
    if (args.launch or args.launch_if_needed or args.launcher_run) and not args.execute:
        parser.error("启动游戏或连接 Launcher 需要 --execute")
    if args.refresh_build and args.trial:
        parser.error("更新培养不能和专项挑战同时使用")
    if args.resume_battle and (
        not args.execute or args.launch or args.launch_if_needed or args.trial or args.refresh_build
    ):
        parser.error("结算续接只用于已在运行的游戏，需要 --execute 且不允许 --trial")
    if args.resume_plan and not args.resume_battle:
        parser.error("--resume-plan 仅用于核验本轮正式规划的结算续接")
    if args.reconcile_exited and not (args.resume_battle and args.resume_plan):
        parser.error("对账需要原战斗日志和本轮规划请求")
    if bool(args.resume_blocked) != bool(args.resume_original) or (
        args.resume_blocked and not (args.resume_battle and args.resume_plan)
    ):
        parser.error("受阻收尾需要原始战斗、快照、规划及受阻日志")
    if args.resume_network and not args.resume_blocked:
        parser.error("断网重登需要受阻日志和原始证据")
    if args.resume_login and not args.resume_network:
        parser.error("登录续接需要断网前的导航日志")
    if args.resume_entry and not args.resume_login:
        parser.error("入口续接需要断网提示的确认日志")
    if args.resume_honor and not args.resume_blocked:
        parser.error("勋礼结果续接需要原始规划和战斗证据")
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
    if (
        full
        and getattr(args, "implicit_budget", False)
        and (getattr(args, "terra_session", None) or getattr(args, "claude", False))
        and task.day.weekday() == 0
        and not args.strategy
        and not args.local_only
    ):
        # Three weekly rewards plus five ordinary runs. Only a frozen
        # weekly allocation can actually enable this capacity.
        task.weekly_capacity = 8
    if full:
        from .growth import RailPlanning

        task.inspect_build = False
        task.planning = RailPlanning(
            root,
            args.account,
            version,
            task,
            provider,
            local_only=args.local_only
            or getattr(args, "resume_echo", False)
            or getattr(args, "resume_phone", False)
            or getattr(args, "resume_support", False)
            or getattr(args, "resume_selector", False),
            override=args.strategy,
        )
        if task.planning.job:
            selection.update(source="planning", reason="启动时并行制定养成方案")
    return task


def login_claim_proof(previous, folder):
    """Return a read-back obligation, never a command to replay a click."""
    if (
        previous.get("mode") != "daily"
        or previous.get("trial") is not False
        or previous.get("pending_action") != "CLAIM_TASK"
        or previous.get("battles")
        or previous.get("claims")
        or previous.get("pending_battle")
        or previous.get("rewards", {}).get("pending")
    ):
        return None
    point = previous.get("trace_point") or {}
    name = point.get("journal") or ""
    if (
        not name.startswith("route-")
        or not name.endswith(".jsonl")
        or Path(name).name != name
        or point.get("dispatch") != "SENT"
        or point.get("intent") != "CLAIM_TASK"
    ):
        return None
    try:
        rows = (folder / name).read_text("utf8").splitlines()
        click, tail = map(json.loads, rows[-2:])
        receipt = tail["receipt"]
        page = click["facts"]
        claimable = [t for t in page["tasks"] if t.get("button") == "领取"]
        if (
            receipt != previous["last_receipt"]
            or receipt["state"] != "SENT"
            or receipt["action"] != "reviewed_click"
            or receipt["session_id"] != click["session_id"]
            or receipt["frame_id"] != click["frame"]
            or click["intent"] != "CLAIM_TASK"
            or click["scene"] != "DAILY_TRAINING"
            or click["action_id"] != point["action_id"]
            or page != previous["daily"]
            or page["activity"] != {"current": 0, "track_end": 500}
            or len(claimable) != 1
            or claimable[0]["title"] != "登录游戏"
            or claimable[0]["reward_activity"] != 100
            or claimable[0]["status_box_client"] != click["box"]
            or claimable[0]["progress"] != {"current": 1, "target": 1}
        ):
            return None
        return dict(journal=name, action_id=click["action_id"], expected=100)
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return None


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
    same_day = (
        previous.get("account") == args.account and previous.get("game_day") == day.isoformat()
    )
    readback = None
    if same_day and not (args.refresh_build or args.trial or args.resume_battle):
        readback = login_claim_proof(previous, TRACE_ROOT.parent)
        if not readback and previous.get("pending_action") not in RISK:
            readback = previous.get("login_claim_readback")
    supply_log = getattr(args, "resume_supply", None)
    drops_log = getattr(args, "resume_drops", None)
    if drops_log and (
        previous.get("account") != args.account
        or previous.get("game_day") != day.isoformat()
        or previous.get("pending_action") not in ("OPEN_DROPS", "NEXT_DROP")
    ):
        output(state="STOPPED", error="缺少当日未处理的遗器批次")
        return 1
    if supply_log and (
        previous.get("account") != args.account
        or previous.get("game_day") != day.isoformat()
        or previous.get("pending_action") != "CLAIM_SUPPLY"
    ):
        output(state="STOPPED", error="不属于当日待确认的补给")
        return 1
    if (
        previous.get("account") == args.account
        and previous.get("game_day") == day.isoformat()
        and not args.refresh_build
        and not getattr(args, "resume_blocked", None)
        and (
            previous.get("rewards", {}).get("pending")
            or (
                not args.resume_battle
                and not getattr(args, "resume_echo", False)
                and not getattr(args, "resume_support", False)
                and (
                    (previous.get("pending_battle") and not drops_log)
                    or (
                        previous.get("pending_action") in RISK
                        and not supply_log
                        and not (readback and previous.get("pending_action") == "CLAIM_TASK")
                    )
                )
            )
        )
    ):
        message = "上一轮领奖、编队或挑战未核实，请先对账，禁止重新执行"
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
        task = prepare(args, root, clock, provider, version=None if drops_log else version)
        if readback:
            task.snapshot["login_claim_readback"] = readback
        if same_day and not (args.refresh_build or args.trial):
            assignment = (previous.get("rewards") or {}).get("assignments")
            if assignment and (
                assignment.get("pending") or assignment.get("status") == "claimed_running"
            ):
                rewards(task.snapshot)["assignments"] = assignment
        if (
            getattr(args, "resume_echo", False)
            or getattr(args, "resume_phone", False)
            or getattr(args, "resume_support", False)
            or getattr(args, "resume_selector", False)
        ):
            from dataset_paths import DATASET

            if getattr(args, "echo_source", None):
                source = load(args.echo_source)
                if (
                    not previous.get("resumed_from")
                    or previous["resumed_from"] != source.get("run_id")
                    or previous.get("last_receipt")
                    or previous.get("pending_action")
                    or not previous.get("pending_battle")
                    or any(
                        previous.get(k) != source.get(k)
                        for k in (
                            "pending_battle",
                            "battles",
                            "decisions",
                            "run_limit",
                            "account",
                            "strategy",
                            "game_day",
                        )
                    )
                    or source.get("pending_action") != "START_BATTLE"
                ):
                    raise ValueError("复核前后回执不连续")
                previous = dict(
                    previous,
                    last_receipt=source["last_receipt"],
                    pending_action="START_BATTLE",
                    echo_source=source["trace_point"]["journal"],
                )
            name = (
                (previous.get("echo_source") if getattr(args, "resume_echo", False) else None)
                or previous.get("trace_point", {}).get("journal")
                or ""
            )
            if (
                not name.startswith("route-")
                or Path(name).name != name
                or not name.endswith(".jsonl")
            ):
                raise ValueError("周本原始回执不存在")
            args.echo_proof = (
                previous,
                [
                    json.loads(line)
                    for line in (DATASET / name).read_text(encoding="utf8").splitlines()
                ],
            )
        if drops_log:
            if not version or previous.get("growth", {}).get("version") != version:
                raise ValueError("遗器续接时版本已变化")
            args.drops_proof = (
                previous,
                [json.loads(line) for line in drops_log.read_text(encoding="utf8").splitlines()],
            )
        if args.refresh_build and version:
            task.snapshot["version"] = {"installed_version": version}
        if (
            previous.get("account") == args.account
            and previous.get("game_day") == day.isoformat()
            and previous.get("supply")
            and not args.refresh_build
        ):
            # Even force-check must not replay a benefit claim with an unresolved receipt.
            task.snapshot["supply"] = previous["supply"]
        if supply_log:
            args.supply_proof = (
                previous,
                [json.loads(line) for line in supply_log.read_text(encoding="utf8").splitlines()],
            )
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
        if getattr(args, "echo_proof", None):
            saved = args.echo_proof[0]
            if (
                saved.get("allocation") == "weekly_then_cavern"
                and saved.get("run_limit") == task.weekly_capacity
                and saved.get("selection", {}).get("source") == "external_plan"
            ):
                task.limit = task.weekly_capacity
            resume = (
                resume_selector
                if getattr(args, "resume_selector", False)
                else resume_support
                if getattr(args, "resume_support", False)
                else resume_phone
                if getattr(args, "resume_phone", False)
                else resume_echo_preview
            )
            resume(task, *args.echo_proof, instance)
            if resume is resume_selector:
                owned = True  # preserved_for_review + exact original launched instance
        if getattr(args, "drops_proof", None):
            from .growth import RailPlanning

            saved, log = args.drops_proof
            resume_unmarked(task, saved, log, instance)
            growth = task.snapshot["growth"].copy()
            task.planning = RailPlanning(
                ROOT, args.account, growth["version"], task, None, local_only=True
            )
            task.planning.frozen = True
            task.snapshot["growth"] = growth
            task.inspect_build = False
        if getattr(args, "supply_proof", None):
            saved, log = args.supply_proof
            days, task.supply_first_ns = resume_supply(saved, log, instance)
            task.phase, task.pending = "supply_result", ("supply", days)
            task.snapshot.update(
                pending_action="CLAIM_SUPPLY",
                last_receipt=saved["last_receipt"],
                supply_origin=log[-3]["action_id"],
            )
        if args.resume_battle:
            log = [
                json.loads(line)
                for line in args.resume_battle.read_text(encoding="utf8").splitlines()
            ]
            worker_info = {k: task.snapshot[k] for k in ("run_id", "worker_pid", "worker_started")}
            saved = read()[0]
            plan_dir = getattr(args, "resume_plan", None)
            if plan_dir:
                from apps.growth import ProfileMonitor, read as read_growth
                from .growth import previous

                store = ProfileMonitor(
                    ROOT, "starrail", args.account, saved.get("growth", {}).get("version")
                )
                blocked = getattr(args, "resume_blocked", None)
                original = read_growth(args.resume_original) if blocked else saved
                proof_task = DailyRoute(task.strategy, max_runs=task.limit) if blocked else task
                historic = getattr(args, "reconcile_exited", False) or bool(blocked)
                modern = resume_result(
                    proof_task,
                    original,
                    log,
                    instance,
                    current["hwnd"],
                    prior=previous(store),
                    plan_request=read_growth(plan_dir / "request.json"),
                    plan_answer=read_growth(plan_dir / "answer.json"),
                    historical=historic,
                )
                if not modern:
                    raise ValueError("本轮正式规划证据不足，不能继续每日")
                if historic:
                    evidence = historical_result(
                        log,
                        instance,
                        current["hwnd"],
                        processor,
                        proof_task.snapshot["pending_battle"],
                    )
                    if blocked:
                        block_log = [
                            json.loads(line)
                            for line in blocked.read_text(encoding="utf8").splitlines()
                        ]
                        nav_path = getattr(args, "resume_network", None)
                        nav_log = (
                            [
                                json.loads(line)
                                for line in nav_path.read_text(encoding="utf8").splitlines()
                            ]
                            if nav_path
                            else None
                        )
                        login_path = getattr(args, "resume_login", None)
                        login_log = (
                            [
                                json.loads(line)
                                for line in login_path.read_text(encoding="utf8").splitlines()
                            ]
                            if login_path
                            else None
                        )
                        entry_path = getattr(args, "resume_entry", None)
                        entry_log = (
                            [
                                json.loads(line)
                                for line in entry_path.read_text(encoding="utf8").splitlines()
                            ]
                            if entry_path
                            else None
                        )
                        honor_path = getattr(args, "resume_honor", None)
                        honor_log = (
                            [
                                json.loads(line)
                                for line in honor_path.read_text(encoding="utf8").splitlines()
                            ]
                            if honor_path
                            else None
                        )
                        gate = (
                            sent_honor_result(saved, honor_log, instance, current["hwnd"])
                            if honor_log
                            else blocked_honor_result(
                                saved,
                                block_log,
                                instance,
                                current["hwnd"],
                                navigation=nav_log,
                                relogin=login_log,
                                entry=entry_log,
                            )
                        )
                        if entry_log:
                            from visual_processing.trace import load_sample

                            _, old_frame = load_sample(
                                (
                                    TRACE_ROOT.parent / entry_log[1]["sample"] / "sample.json"
                                ).resolve()
                            )
                            old_obs = asyncio.run(processor.process(old_frame))
                            if (
                                old_obs.scene != "ENTRY"
                                or len(
                                    [
                                        e
                                        for e in old_obs.elements
                                        if e.get("id") == "enter" and e.get("label") == "开始游戏"
                                    ]
                                )
                                != 1
                            ):
                                raise ValueError("无法确认之前是开始游戏入口")
                        battle = saved["battles"][0]
                        pending = original["pending_battle"]
                        if (
                            any(
                                battle.get(k) != pending.get(k)
                                for k in (
                                    "stage",
                                    "difficulty",
                                    "runs",
                                    "cost",
                                    "before",
                                    "payment",
                                    "support_slot",
                                )
                            )
                            or battle.get("after") != evidence["after"]
                            or battle.get("result_evidence", {}).get("sha256") != evidence["sha256"]
                            or saved.get("strategy") != original.get("strategy")
                            or saved.get("game_day") != original.get("game_day")
                            or saved.get("run_limit") != task.limit
                        ):
                            raise ValueError("受阻收尾与原结算或预算不一致")
                        task.snapshot = {
                            k: v
                            for k, v in saved.items()
                            if k not in ("updated_at", "status", "message")
                        }
                        if honor_log:
                            task.claimed_honor = gate
                            task.pending = ("honor", "任务")
                            task.phase, task.final = "missions", True
                        else:
                            task.blocked_honor = gate
                            task.phase = (
                                "entry"
                                if login_path
                                else "network_relogin"
                                if nav_path
                                else "missions"
                            )
                            task.resume_login = bool(login_path)
                            task.recheck_after_honor = not bool(nav_path)
                            task.final = bool(nav_path)
                    else:
                        task.historical_settlement = evidence
                from .growth import RailPlanning

                growth = task.snapshot["growth"].copy()
                task.planning = RailPlanning(
                    ROOT, args.account, store.version, task, None, local_only=True
                )
                task.snapshot["growth"] = growth
                task.planning.frozen = True
                task.build_first = True
                if not historic:
                    task.snapshot.pop("resume_only", None)
            else:
                resume_result(task, saved, log, instance, current["hwnd"])
            task.snapshot.update(worker_info)
        publish(task.snapshot, "RUNNING", "READY", run_only=True)
        running = True
        while True:
            if task.planning:
                from version_manager.starrail import installed

                if installed(profile.executable) != task.planning.store.version:
                    raise LaunchError("VERSION_CHANGED", "启动后版本已变化，请重新规划")
            args.owned = owned
            done = asyncio.run(execute(profile, task, processor, instance, args, check_stop))
            if done.intent not in ("NETWORK_FAILURE", "RESTART_REQUESTED"):
                break
            check_stop()
            requested = done.intent == "RESTART_REQUESTED"
            restart_event = "CLAUDE_RESTART" if getattr(args, "claude", False) else "TERRA_RESTART"
            task.event(restart_event if requested else "NETWORK_ERROR", done.reason)
            if inspection.enabled() and not requested:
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
                or task.snapshot.get("rewards", {}).get("pending")
                or task.snapshot.get("pending_battle")
            ):
                raise LaunchError("UNCONFIRMED", "断网前的领取、编队或战斗结果未核实，禁止自动重发")
            task.snapshot["restarts"] += 1
            task.event("RESTART", f"游戏重启第 {task.snapshot['restarts']} / 3 次")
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
            task.snapshot.pop("supply_check", None)
            task.snapshot.pop("disposition", None)
            check_stop()
        if task.snapshot["restarts"] and done.intent == "COMPLETE":
            task.event("RECOVERED", "重启后已核实结果")
        status, reason = done.intent, done.reason
        if status == "COMPLETE" and "rewards" in task.snapshot:
            extra = rewards(task.snapshot)
            if extra["signin"] == "unchecked":
                extra["signin"] = "unverified"
                flag_reward(extra, "signin_not_observed")
            task.snapshot["core_verified"] = True
            if (
                extra["review"]
                and not extra.get("pending")
                and set(extra["review"]) <= {"signin_not_observed", "needs_calibration_open_signin"}
            ):
                extra.setdefault("notes", []).extend(extra["review"])
                extra["review"] = []
                extra.pop("handoff", None)
                task.event("SIGNIN_UNVERIFIED", "实训与勋礼已核实，活动签到未知")
            if extra["review"] or extra.get("pending"):
                status, reason = "REVIEW", "已核实实训及勋礼，奖励仍待复核"
    except (Exception, KeyboardInterrupt) as exc:
        error_code = getattr(exc, "code", None) or type(exc).__name__
        status = "CANCELLED" if getattr(exc, "code", None) == "CANCELLED" else "STOPPED"
        reason = str(exc) or type(exc).__name__
    try:
        action = task.snapshot.get("disposition")
        preserve = (
            getattr(args, "keep_on_review", False)
            or getattr(args, "advisor", None)
            or action in ("hold", "escalate")
        )
        if (
            owned
            and instance
            and status in ("STOPPED", "REVIEW")
            and preserve
            and action != "abort"
        ):
            task.snapshot["preserved_for_review"] = True
            owned = False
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
    if status != "RUNNING":
        for issue in task.snapshot.get("incidents", []):
            if issue["status"] == "open":
                issue.update(status="unresolved", ended_at=task.clock().isoformat())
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
