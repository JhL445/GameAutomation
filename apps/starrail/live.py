"""Opt-in, bounded local support or drop review on an already visible game panel."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import time

from ext_intf import LaunchError, VisualInterface, load_profile
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing import VisualProcessor, inspection
from visual_processing.trace import record_frame
from apps.state_watch import ActionProgress, ProgressClock, StateWatch
from apps.action_retry import ActionRetry
from .agent import FriendSupport, ReviewDrops, Step
from .supervision import (
    SupplyCheck,
    SUPPLY_TIMEOUT,
    alternate_world,
    contradicts,
    pending,
    phase_bound,
    RecoverySession,
    transition_hint,
    world_evidence,
    blocked_relogin,
    can_reconnect,
)
from .controller import animation_pending
from .route import DailyRoute, LOGIN_RETRY_LIMIT
from . import incidents
from .signin import lookup as lookup_signin
from .policy import game_day


def _signature(obs):
    # Ignore cosmetic timing changes. Balances and payment sources must match.
    facts = {
        k: v
        for k, v in obs.facts.items()
        if k not in ("latency_ms", "message", "refresh_in_minutes")
    }
    if obs.scene == "WORLD":
        return obs.scene, bool(world_evidence(obs))
    if obs.scene == "LOGIN_NETWORK_ERROR":
        return obs.scene, obs.status, facts, obs.issues, obs.elements
    if obs.scene == "PHONE":
        # A flashing indicator must not invalidate an otherwise identical menu.
        # Preserve the original observations and every underlying action box.
        controls = [
            {k: v for k, v in item.items() if k not in ("red_badge", "badge_box_client")}
            for item in obs.elements
        ]
        return obs.scene, facts, obs.issues, controls
    if obs.facts.get("message") == "队伍角色已满":
        facts["blocked"] = True
    return (obs.scene, facts, obs.issues, obs.elements)


TAB_KEYS = {
    "OPEN_DAILY_TAB": "daily_tab",
    "OPEN_BUILD": "build_tab",
    "OPEN_MISSIONS": "missions_tab",
    "OPEN_REWARDS": "rewards_tab",
}


async def _recheck_honor(camera, processor, task, blocked, step, check_stop, evidence=None):
    """Only helper code 16 precedes mouse-down. Rebind to a new, identical pair."""
    first = blocked.frame
    previous = first
    for _ in range(2):
        if check_stop:
            check_stop()
        frame = camera.capture(timeout=2)
        if (
            frame.origin != "WGC"
            or not frame.input_ready
            or not frame.window.is_foreground
            or frame.session_id != first.session_id
            or frame.window.display_key != first.window.display_key
            or (frame.window.pid, frame.window.hwnd) != (first.window.pid, first.window.hwnd)
            or frame.captured_ns <= previous.captured_ns
            or frame.frame_id <= previous.frame_id
            or (
                previous is not first
                and (
                    frame.frame_id != previous.frame_id + 1
                    or frame.captured_ns - previous.captured_ns > 1_300_000_000
                )
            )
        ):
            raise LaunchError("UNVERIFIED", "勋礼受阻后窗口或连续帧不符")
        if evidence:
            evidence.reading(frame)
        obs = await processor.process(frame)
        if evidence:
            evidence.observe(obs)
        if (
            obs.status != "ok"
            or obs.scene != "NAMELESS_HONOR"
            or _signature(obs) != _signature(blocked)
            or game_day(task.clock()) != task.day
        ):
            raise LaunchError("UNVERIFIED", "勋礼受阻后目标已变，停止重试")
        if previous is first:
            start = obs
        previous = frame
    if evidence:
        evidence.pair(start, obs)
    return obs, Step(
        step.intent, Command.for_frame(frame, "click_element", step.command.box_client)
    )


def _supplement_relic(task, advisor, previous, obs, note):
    """Only after reconciliation, before emitting a mark or advancing."""
    from apps import gear_research
    from .agent import _identity

    drops = task.drops
    battle = task.snapshot.get("pending_battle") or {}
    if (
        not drops
        or task.trial
        or task.pending
        or drops.phase != "item"
        or drops.strategy is not task.strategy
        or not battle.get("after")
        or battle.get("stage") != task.strategy.get("stage")
        or not drops.expected
        or len(drops.history) >= len(drops.expected)
        or drops.expected[len(drops.history)] != "none"
        or _identity(obs.facts) == drops.previous
        or not previous
        or previous.scene != "RELIC"
        or previous.facts != obs.facts
        or previous.status != "ok"
        or obs.status != "ok"
        or previous.issues
        or obs.issues
        or not gear_research.enabled(advisor, "starrail")
    ):
        return False

    def offer():
        return gear_research.relic_offer(
            task.strategy,
            dict(
                target=drops.target,
                origin=drops.origin,
                set_verified=obs.facts.get("set_verified"),
                new_drop=True,
                relic=obs.facts,
            ),
        )

    farm = offer()
    if not farm:
        return False
    return gear_research.lookup(
        advisor,
        "starrail",
        farm,
        task.strategy["relic_rules"],
        task.snapshot.setdefault("gear_lookups", {}),
        lambda: note("RELIC_LOOKUP", obs, family=farm["name"]),
        current=lambda: (
            not task.pending
            and task.drops is drops
            and drops.phase == "item"
            and task.snapshot.get("pending_battle") is battle
            and offer() == farm
        ),
    )


async def run_task(
    task,
    camera,
    processor,
    control,
    *,
    timeout=8,
    report=None,
    max_steps=32,
    waits=None,
    failure=None,
    sent=None,
    focus_result=None,
    check_stop=None,
    intercept=None,
    advisor=None,
    owned=False,
    checkpoint=None,
    evidence=None,
):
    """Only verified navigation can be re-bound. Never repeat a pending transaction."""
    from apps.terra import Recheck

    receipt = before = old = None
    last_intent = None
    login_not_before = 0
    refocused = set()
    daily = isinstance(task, DailyRoute)
    admission = SupplyCheck()
    recovery = RecoverySession()
    from apps.executor_repair import RecoveryLane
    from apps.repair_sites import selector

    repair = RecoveryLane("starrail")
    timer = ProgressClock()
    progress = ActionProgress()
    after_action = None

    def note(event, reading=None, **data):
        if checkpoint:
            checkpoint(event, reading, data)

    for _ in range(max_steps):
        budget, expected = (waits or {}).get(last_intent, (timeout, None))
        if evidence:
            evidence.wait(expected)
        started = time.monotonic()
        deadline = started + budget
        if daily:
            deadline = min(deadline, phase_bound(timer, task, started))
        watch = StateWatch()
        relic_anchor = None
        inspecting = (
            daily
            and not (task.trial or task.refresh_only)
            and task.phase in ("entry", "world", "supply_result", "after_supply")
        )
        target = None
        trigger_reason = "timeout"
        proof = None
        previous = None
        previous_obs = None
        focus_attempts = 0
        focus_basis = None
        confirmed = False
        failed_reads = 0
        grid_reads, grid_signature = 0, None
        obs = None
        recheck = Recheck(advisor)
        if daily:
            recheck.enable(control, check_stop)
        retry = retry_obs = None
        tab = last_intent in TAB_KEYS
        if (
            daily
            and getattr(receipt, "action", None) == "reviewed_click"
            and (
                (tab and not pending(task, last_intent))
                or last_intent
                in (
                    "CLAIM_TASK",
                    "CLAIM_MILESTONES",
                    "CLAIM_HONOR",
                    "MARK_LOCK",
                    "MARK_DISCARD",
                    "INCREASE_RUNS",
                    "DECREASE_RUNS",
                )
            )
        ):
            retry = ActionRetry(
                "starrail", last_intent, receipt.completed_ns, session=before.session_id
            )

        def escalate(trigger):
            nonlocal deadline, previous, expected, target, trigger_reason, failed_reads
            trigger_reason = trigger
            if recheck.result:
                return False
            if check_stop:
                check_stop()
            note("SELF_CHECK", obs, reason=trigger, attempts=failed_reads, intent=last_intent)
            from apps.adaptive_rules import AdaptiveRuleManager

            if (
                obs is None
                or not daily
                or (not advisor and not AdaptiveRuleManager("starrail").has_rules())
            ):
                if daily:
                    incidents.record(
                        task,
                        obs,
                        incidents.category(task, obs, trigger),
                        trigger,
                        attempts=failed_reads,
                        action=last_intent,
                    )
                return False
            outcome = recovery.consult(
                task,
                obs,
                recheck,
                trigger=trigger,
                attempts=failed_reads,
                intent=last_intent,
                expected=expected,
                started=started,
                deadline=deadline,
                owned=owned,
                inspecting=inspecting,
                admission=admission,
                check_stop=check_stop,
                note=note,
            )
            if not outcome:
                return False
            if isinstance(outcome, str):
                target, expected = outcome, {outcome}
            choice = recheck.result["choice"]
            if choice == "control" and task.phase == "friend" and task.friend.phase == "verify":
                expected = {"TEAM"}
            deadline = time.monotonic() + (30 if choice == "wait" else 12)
            previous = None
            failed_reads = 0
            admission.frames.clear()
            watch.reset()
            return True

        while True:
            if time.monotonic() >= deadline:
                if escalate("timeout"):
                    continue
                if (
                    advisor
                    or not inspection.enabled()
                    or inspection.review(
                        f"{last_intent or 'START'} 等待画面超时",
                        observe=True,
                        frame=obs.frame if obs is not None else None,
                    )
                    != "observe"
                ):
                    break
                deadline = time.monotonic() + max(timeout, 35)
                previous = None
            if check_stop:
                check_stop()
            try:
                frame = camera.capture(timeout=min(4.0, max(0.01, deadline - time.monotonic())))
            except LaunchError as exc:
                if exc.code == "FRAME_TIMEOUT" and (inspection.enabled() or advisor):
                    previous = None
                    admission.frames.clear()
                    watch.reset()
                    continue
                if exc.code not in ("LAYOUT_CHANGED", "DISPLAY_RECOVERING", "WINDOW_MOVING"):
                    raise
                # No decision or command retry. Keep the original proof deadline.
                previous = None
                await asyncio.sleep(min(0.2, max(0, deadline - time.monotonic())))
                continue
            if relic_anchor and frame.captured_ns <= relic_anchor[0]:
                continue
                continue
            if not frame.input_ready or not recheck.admit(frame):
                previous = None
                continue
            passive = (
                focus_result
                and last_intent
                in (None, "ENTER", "ACK_NETWORK", "OPEN_TEAM", "START_BATTLE", "REPEAT_ECHO")
                and last_intent not in refocused
            )
            if frame.origin != "WGC" or not (frame.window.is_foreground or passive):
                raise LaunchError("NOT_FOREGROUND", "仅接受前台实机画面。")
            if receipt:
                validate_after(receipt, before, frame)
            if evidence and frame.window.is_foreground:
                evidence.reading(frame)
            if inspection.enabled():
                obs = await processor.process(frame, evidence=True)
                inspection.emit("starrail", frame, observation=obs)
            else:
                obs = await processor.process(frame)
            if evidence and frame.window.is_foreground:
                evidence.observe(obs)
            if check_stop:
                check_stop()
            interrupt = obs.scene in ("LOGIN_NETWORK_ERROR", "NETWORK_ERROR", "RELIC_BAG_FULL")
            if not frame.window.is_foreground:
                previous = None
                if (
                    expected
                    and (obs.scene in expected or interrupt)
                    and (obs.scene != "BATTLE_RESULT" or obs.facts.get("success") is True)
                ):
                    # Never retry an in-game input. Only recover Windows focus
                    # at initial login, before the first game command.
                    login = (
                        daily
                        and task.phase == "entry"
                        and receipt is None
                        and last_intent is None
                        and obs.scene in ("ENTRY", "WORLD", "TRAIN_SUPPLY", "LOGIN_NETWORK_ERROR")
                    )
                    try:
                        if (
                            login
                            and obs.scene == "ENTRY"
                            and focus_attempts
                            and focus_basis is not None
                            and frame.session_id == focus_basis.session_id
                            and frame.frame_id == focus_basis.frame_id + 1
                            and frame.window.hwnd == focus_basis.window.hwnd
                            and 0 < frame.captured_ns - focus_basis.captured_ns < 3_000_000_000
                            and hasattr(control, "activate_rail_entry")
                        ):
                            control.activate_rail_entry(frame)
                        else:
                            focus_result(frame)
                    except LaunchError as exc:
                        if not login or exc.code != "NOT_FOREGROUND" or focus_attempts >= 3:
                            raise
                        focus_attempts += 1
                        focus_basis = frame if obs.scene == "ENTRY" else None
                        note("FOCUS_RETRY", obs, attempt=focus_attempts)
                        await asyncio.sleep(0.3)
                        continue
                    refocused.add(last_intent)
                else:
                    focus_basis = None
                continue
            if after_action:
                note("BOUNDARY", obs, intent=after_action, position="first_after")
                after_action = None
            if daily and not interrupt:
                # Unknown is a failed observation unless a separate detector can
                # account for an animation. A hint never authorizes a command.
                original = obs
                obs = alternate_world(obs, recheck.result)
                if original is not obs:
                    if not proof:
                        note("ALTERNATE_HUD", original, verified="four_hud_icons")
                    proof = "four_hud_icons"
                hint = transition_hint(obs, task.phase)
                # A verified loading wait owns the remaining read-only window.
                # Do not let the shorter UNKNOWN counter override its deadline.
                if (
                    obs.scene == "UNKNOWN"
                    and task.phase in ("entry", "world")
                    and recheck.result
                    and recheck.result.get("choice") == "wait"
                    and recheck.result.get("scene") == "LOADING"
                ):
                    hint = True
                if (
                    (getattr(task, "resume_login", False) or task.snapshot.get("local_relogin"))
                    and last_intent in ("ENTER", "ACK_DISCONNECT")
                    and obs.scene == "UNKNOWN"
                    and obs.issues == ["insufficient_anchors"]
                ):
                    hint = True  # Bound by the original entry deadline; never send input on this frame.
                detail = None
                if (
                    obs.scene == "UNKNOWN"
                    and not hint
                    and task.phase in ("battle", "world", "entry", "exited", "to_stage")
                    and isinstance(processor, VisualProcessor)
                ):
                    detail = await processor.process(frame, level="L3")
                    hint = transition_hint(detail, task.phase)
                relocating = target and obs.scene == target
                conflict = not relocating and contradicts(
                    task, obs, admission, last_intent, expected, old
                )
                if evidence and (conflict or (obs.scene == "UNKNOWN" and not hint)):
                    evidence.suspect(
                        "unexpected_scene" if conflict else "unknown_scene",
                        attempts=watch.attempts + 1,
                        detail=detail,
                    )
                failure_kind = watch.check(frame, obs.scene, conflict=conflict, waiting=hint)
                if failure_kind:
                    failed_reads = watch.attempts
                    # A long boss animation can hide all HUD anchors. After
                    # START_BATTLE no input is needed until the result. A
                    # verified conflict or network dialog still has its own gate.
                    if (
                        failure_kind == "unknown"
                        and task.phase == "battle"
                        and task.snapshot.get("pending_battle")
                        and obs.scene == "UNKNOWN"
                        and expected == {"BATTLE_RESULT"}
                        and not obs.elements
                        and obs.issues == ["insufficient_anchors"]
                    ):
                        note("BATTLE_OBSERVE", obs, reason="waiting_for_result")
                        watch.reset()
                        previous = None
                        continue
                    if escalate(failure_kind):
                        continue
                    break
                if conflict:
                    previous = None
                    admission.frames.clear()
                    continue
                if inspecting or (relocating and target == "WORLD"):
                    entering, accepted = admission.observe(task, obs, note)
                    if entering and not recheck.result:
                        deadline = time.monotonic() + SUPPLY_TIMEOUT
                    if not accepted:
                        previous = None
                        continue
                if target and not relocating:
                    previous = None
                    continue
            if (
                not interrupt
                and not target
                and intercept
                and (not inspecting or admission.passed)
                and intercept(frame, obs.scene)
            ):
                # A menu detour consumes its own frames and receipts. Never act
                # on the stale WORLD observation after returning from it.
                previous = None
                if task.snapshot.get("rewards", {}).get("signin") in ("claimed", "absent"):
                    deadline = time.monotonic() + timeout
                continue
            # The left category list can render before the actual development panel.
            if (
                inspection.enabled()
                and last_intent in ("OPEN_BUILD", "BACK_BUILD")
                and obs.scene == "GUIDE_CATEGORIES"
                and receipt
                and frame.captured_ns - receipt.completed_ns < 3_500_000_000
            ):
                previous = None
                continue
            if animation_pending(obs, last_intent, old):
                previous = None
                continue
            if (
                daily
                and last_intent == "REPEAT_ECHO"
                and obs.scene == "BATTLE_RESULT"
                and old
                and obs.facts.get("echo_after") == old[1].get("echo_after")
                and obs.facts.get("power") == old[1].get("power")
            ):
                # The button and timer can fade before leaving the previous result.
                previous = None
                continue
            signature = _signature(obs)
            if retry and not recheck.result and not interrupt:
                unchanged = (
                    signature == old
                    and obs.status == "ok"
                    and not obs.issues
                    and (
                        not tab
                        or sum(e.get("id") == TAB_KEYS[last_intent] for e in obs.elements) == 1
                    )
                )
                decision = retry.sample(
                    frame, same=unchanged, pending=not tab or pending(task, last_intent)
                )
                if decision in ("retry", "recheck", "exhausted"):
                    note("ACTION_FEEDBACK", obs, intent=last_intent, **retry.evidence())
                if decision == "exhausted":
                    failed_reads = retry.failures
                    if escalate("exhausted"):
                        continue
                    break
                if decision == "retry":
                    if check_stop:
                        check_stop()
                    if game_day(task.clock()) != task.day or pending(task, last_intent):
                        raise LaunchError("UNCONFIRMED", "重试前任务已变化")
                    # Re-locate the element on the new pair without advancing the task again.
                    step = task.click(obs, last_intent, TAB_KEYS[last_intent])
                    if not step.command:
                        raise LaunchError("UNVERIFIED", "标签目标不唯一")
                    if evidence:
                        evidence.pair(retry_obs, obs)
                    if report:
                        report(obs, step)
                    if check_stop:
                        check_stop()
                    receipt = control.perform(frame, step.command)
                    if sent:
                        sent(receipt)
                    retry.sent(receipt.completed_ns)
                    before, previous, previous_obs = frame, None, None
                    after_action = last_intent
                    continue
                retry_obs = obs if unchanged else None
            persistent_error = False
            if daily and last_intent == "ACK_DISCONNECT" and obs.scene == "NETWORK_ERROR":
                if (
                    getattr(receipt, "state", None) != "SENT"
                    or frame.captured_ns - receipt.completed_ns < 2_000_000_000
                ):
                    previous = None
                    continue
                persistent_error = True
            resource_error = (
                daily
                and obs.scene == "LOGIN_NETWORK_ERROR"
                and obs.facts.get("resource_retry") is True
            )
            if daily and obs.scene == "LOGIN_NETWORK_ERROR":
                # Ignore lingering pixels, even when ENTRY appeared between attempts.
                # New non-error scenes can be handled immediately.
                if frame.captured_ns < login_not_before:
                    previous = None
                    continue
                persistent_error = last_intent == "ACK_NETWORK"
            # The card stays visible during its first animation. Both frames
            # used for confirmation must postdate the settled first click.
            if daily and last_intent == "CLAIM_SUPPLY" and obs.scene == "TRAIN_SUPPLY":
                if (
                    not receipt
                    or getattr(receipt, "state", None) != "SENT"
                    or frame.captured_ns - receipt.completed_ns < 2_500_000_000
                ):
                    previous = None
                    continue
                persistent_error = True
            scroll_feedback = (
                daily
                and last_intent == "FIND_ECHO"
                and obs.scene in ("BUILD_PLAN", "GUIDE_CATEGORIES")
                and receipt
                and frame.captured_ns - receipt.completed_ns >= 800_000_000
            )
            # A visible login prompt may survive the click. Never infer this
            # from a timeout, a card, or a delayed loading screen.
            retry_entry = (
                daily
                and last_intent == "ENTER"
                and not admission.started
                and not recheck.result
                and task.phase == "world"
                and obs.scene == "ENTRY"
                and not pending(task, last_intent)
                and not obs.issues
                and obs.status == "ok"
                and getattr(receipt, "state", None) == "SENT"
                and frame.session_id == before.session_id
                and frame.captured_ns - receipt.completed_ns >= 3_000_000_000
                and task.entry_label in ("点击进入", "开始游戏")
                and [e.get("label") for e in obs.elements if e.get("id") == "enter"]
                == [task.entry_label]
            )
            if (
                obs.scene in ("LOADING", "UNKNOWN")
                or (
                    signature == old
                    and not persistent_error
                    and not target
                    and not scroll_feedback
                    and not retry_entry
                )
                or expected
                and obs.scene not in expected
                and not interrupt
            ):
                previous = None
                continue
            if (
                previous is not None
                and signature == previous[0]
                and frame.session_id == previous[1]
                and frame.frame_id == previous[2] + 1
                and 0 < frame.captured_ns - previous[3] <= 1_300_000_000
                and time.monotonic() < deadline
            ):
                # Re-evaluate an uncertain decision on disjoint pairs of fresh frames.
                # Only the real step below may advance the route or dispatch input.
                if not recheck.agrees(obs.scene):
                    trigger_reason = "disagreement"
                    break
                if (
                    daily
                    and advisor
                    and not recheck.result
                    and not interrupt
                    and not retry_entry
                    and not scroll_feedback
                    and obs.scene not in ("TRAIN_SUPPLY", "LOGIN_NETWORK_ERROR", "NETWORK_ERROR")
                    and progress.stalled(signature)
                ):
                    failed_reads = len(progress.steps)
                    note("NO_PROGRESS", obs, actions=progress.actions)
                    progress.clear()
                    if escalate("exhausted"):
                        continue
                    break
                if retry_entry:
                    attempts = task.snapshot.get("entry_prompt_retries", 0)
                    if attempts >= 3:
                        failed_reads = attempts
                        if escalate("exhausted"):
                            continue
                        break
                    task.snapshot["entry_prompt_retries"] = attempts + 1
                    note("ENTRY_RETRY", obs, attempt=attempts + 1)
                    # Re-locate the prompt via the normal route on this pair.
                    task.phase = "entry"
                    confirmed = True
                    break
                if daily and obs.scene in ("NETWORK_ERROR", "LOGIN_NETWORK_ERROR"):
                    # A new confirmed dialog supersedes an earlier loading wait.
                    # A wait for this network fault itself must stay bounded.
                    if (
                        trigger_reason not in ("network", "exhausted")
                        and (recheck.result or {}).get("choice") == "wait"
                        and obs.facts.get("network_verified") is True
                    ):
                        recheck = Recheck(advisor)
                    # A re-login instruction cannot authorize old pixels, a second
                    # payment, a stale menu action, or an unrelated confirm button.
                    if (recheck.result or {}).get("choice") == "reconnect":
                        if not can_reconnect(task, obs, last_intent):
                            break
                        task.snapshot["external_relogin"] = True
                        task.phase = "network_relogin"
                        task.entry_label = None
                        task.claims.clear()
                        confirmed = True
                        break
                    if blocked_relogin(task, obs, last_intent):
                        confirmed = True
                        break
                    unsafe = pending(task, last_intent)
                    local = not unsafe and task.local_network_action(obs)
                    if not local and not resource_error and advisor:
                        if not recheck.result:
                            failed_reads = (
                                task.snapshot.get("login_retries", 0)
                                if task.login_retry_field(obs) == "login_retries"
                                else int(bool(task.snapshot.get("local_relogin")))
                            )
                            if escalate("network"):
                                continue
                            break
                        if recheck.result.get("choice") == "wait":
                            previous = None
                            continue
                        break
                    if unsafe:
                        incidents.record(
                            task,
                            obs,
                            incidents.category(task, obs, "network"),
                            "pending",
                            action=last_intent,
                            unresolved=True,
                        )
                        return task.stop("断线前的操作未决，保留现场并禁止重发")
                if resource_error and task.snapshot.get("resource_retries", 0) == LOGIN_RETRY_LIMIT:
                    failed_reads = LOGIN_RETRY_LIMIT
                    if (recheck.result or {}).get("choice") == "wait":
                        previous = None
                        continue
                    if advisor and not recheck.result:
                        if escalate("exhausted"):
                            continue
                        break
                    # The route will report the exhausted limit, without another click.
                    confirmed = True
                    break
                if target:
                    if recheck.result["choice"] in ("scroll_guide", "use_cavern"):
                        from .supervision import guide_recovery

                        if recheck.result["choice"] not in guide_recovery(task, obs, last_intent):
                            break
                        confirmed = True
                        break
                    if not (
                        obs.scene == target
                        and (world_evidence(obs) if target == "WORLD" else obs.status == "ok")
                    ):
                        break
                    confirmed = True
                    break
                if daily and owned and not interrupt and obs.scene == "PHONE":
                    from .assignments import eligible, visit_phone

                    if eligible(task, obs):
                        await asyncio.to_thread(
                            visit_phone, task, camera, control, check_stop, note, obs.frame
                        )
                        # Nothing from the pre-visit phone pair can authorize the next click.
                        previous = previous_obs = None
                        deadline = time.monotonic() + budget
                        continue
                if (
                    daily
                    and owned
                    and task.phase == "to_guide"
                    and task.closing_build
                    and task.snapshot.get("core_verified")
                    and not task.pending
                    and not task.snapshot.get("pending_battle")
                    and not interrupt
                    and obs.scene in ("WORLD", "PHONE")
                    and obs.status == "ok"
                    and task.snapshot.get("rewards")
                    and not task.snapshot["rewards"].get("pending")
                    and "extras" not in task.snapshot["rewards"]
                ):
                    from apps.daily_extras import Visit

                    def inbox_frame():
                        current = camera.capture(timeout=4)
                        return current, asyncio.run(processor.process(current)).scene

                    visit = Visit(
                        "starrail",
                        inbox_frame,
                        control,
                        advisor,
                        check_stop or (lambda: None),
                        task.snapshot["rewards"],
                        lambda: None,
                        obs.frame,
                    )
                    await asyncio.to_thread(visit.visit, "mail", from_phone=obs.scene == "PHONE")
                    note("MAIL_CHECK", obs, outcome=visit.log["mail"])
                    previous = previous_obs = None
                    deadline = time.monotonic() + budget
                    continue
                if daily and task.phase == "drops" and not interrupt and not target:
                    if relic_anchor:
                        _, session, facts = relic_anchor
                        if (
                            frame.session_id != session
                            or obs.scene != "RELIC"
                            or obs.facts != facts
                            or obs.status != "ok"
                            or obs.issues
                            or task.pending
                            or game_day(task.clock()) != task.day
                        ):
                            raise LaunchError("UNVERIFIED", "补查后遗器详情或批次发生变化")
                    elif obs.scene == "RELIC" and _supplement_relic(
                        task, advisor, previous_obs, obs, note
                    ):
                        relic_anchor = (time.perf_counter_ns(), frame.session_id, obs.facts)
                        previous = previous_obs = None
                        deadline = time.monotonic() + budget
                        continue
                if (
                    daily
                    and task.phase in ("events", "event_detail")
                    and obs.scene == "TRAVEL_LOG"
                    and task.snapshot.get("rewards")
                    and lookup_signin(task, obs, advisor)
                ):
                    # Network latency invalidates the original button positions.
                    note("SIGNIN_LOOKUP", obs, lookup=task.snapshot["rewards"]["signin_lookup"])
                    previous = previous_obs = None
                    deadline = time.monotonic() + budget
                    continue
                if (
                    daily
                    and not interrupt
                    and (
                        advisor
                        or inspection.enabled()
                        or task.phase in ("daily", "daily_tab", "battle", "missions", "rewards")
                    )
                ):
                    if (
                        last_intent in ("INCREASE_RUNS", "DECREASE_RUNS")
                        and (recheck.result or {}).get("choice") == "control"
                    ):
                        if not task.reconcile_selector(obs) and last_intent == "INCREASE_RUNS":
                            sel = task.snapshot.get("run_selector") or {}
                            target_count = sel.get("target")
                            locked = bool(
                                task.snapshot.get("pending_battle")
                                or task.snapshot.get("rewards", {}).get("pending")
                            )
                            if (
                                task.phase == "stage"
                                and obs.scene == "STAGE"
                                and previous_obs
                                and task.expected_count is not None
                                and target_count == obs.facts.get("runs")
                                and target_count != task.expected_count
                                and task.origin == "侵蚀隧洞"
                                and task.batch_cavern
                                and not locked
                            ):
                                rows = [
                                    selector(i, target_count, task.expected_count)
                                    for i in (previous_obs, obs)
                                ]
                                if repair.start(
                                    advisor,
                                    frame,
                                    rows[-1],
                                    pending=locked,
                                    log=note,
                                    prior=previous_obs.frame,
                                    recent=[
                                        (
                                            last_intent,
                                            "SENT"
                                            if getattr(receipt, "state", None) == "SENT"
                                            else "UNKNOWN",
                                        )
                                    ],
                                ):
                                    previous = previous_obs = None
                                    deadline = time.monotonic() + 10
                                    continue
                                if repair.pair(
                                    (previous_obs.frame, frame), rows, pending=locked, log=note
                                ):
                                    # Only the local route knows the frozen budget. Release the
                                    # stale expectation iff its complete dry step accepts this count.
                                    old_count = task.expected_count
                                    task.expected_count = target_count
                                    from copy import deepcopy

                                    job = task.planning.job if task.planning else None
                                    shadow = deepcopy(task, {id(job): None} if job else {})
                                    shadow.preview, shadow.feedback_dir = True, None
                                    step = shadow.step(obs)
                                    selected = shadow.snapshot.get("pending_battle") or {}
                                    if (
                                        step.intent != "OPEN_TEAM"
                                        or not step.command
                                        or task.snapshot.get("selector_resume")
                                        or selected.get("runs") != target_count
                                    ):
                                        task.expected_count = old_count
                                    else:
                                        note("REPAIRED_SELECTOR", obs, runs=target_count)
                    reason = task.preview_review(obs)
                    if reason:
                        failed_reads += 1
                        if evidence:
                            evidence.suspect(reason, attempts=failed_reads)
                        inspection.emit(
                            "recheck",
                            frame,
                            attempt=failed_reads,
                            limit=3,
                            scene=obs.scene,
                            reason=reason,
                            intent=last_intent or "START",
                        )
                        if (
                            task.phase == "battle"
                            and not task.trial
                            and obs.scene == "BATTLE_RESULT"
                            and set(obs.issues) == {"incomplete_drop_grid"}
                        ):
                            grid_reads = grid_reads + 1 if grid_signature == signature else 1
                            grid_signature = signature
                            if grid_reads == 3:
                                task.defer_grid = True
                                if not task.preview_review(obs):
                                    confirmed = True
                                    break
                                task.defer_grid = False
                        if failed_reads < 3:
                            previous = None
                            continue
                        if escalate("exhausted"):
                            continue
                        if advisor:
                            break
                confirmed = True
                break
            previous = signature, frame.session_id, frame.frame_id, frame.captured_ns
            previous_obs = obs
        if not confirmed:
            if recheck.adaptation:
                recheck.adaptation.stop("unverified_exit")
            if failure and obs is not None:
                failure(obs)
            if daily and recheck.result:
                choice = recheck.result["choice"]
                if choice == "restart":
                    return Step("RESTART_REQUESTED", reason=recheck.result["reason"])
                if choice in ("abort", "escalate"):
                    return task.stop(
                        f"{getattr(advisor, 'provider_name', 'Terra')} {choice} · "
                        + recheck.result.get("reason", "")
                    )
            raise LaunchError(
                "UNVERIFIED", f"{trigger_reason} · 未见连续两帧一致的新状态，停止输入。"
            )
        if evidence:
            evidence.pair(previous_obs, obs)
        source_phase = task.phase
        from apps.learning import observe_vp

        if source_phase != "drops":
            observe_vp(source_phase, previous_obs)
            observe_vp(source_phase, obs)
        if target:
            # Only these pre-declared, reversible navigation actions exist.
            # Never reissue an old command or reinterpret a receipt as progress.
            if game_day(task.clock()) != task.day or pending(task, last_intent):
                raise LaunchError("UNCONFIRMED", "恢复前的游戏日或未决动作发生变化")
            note("RECOVERY_VERIFIED", obs, destination=target, proof=proof or "local_pair")
            if recheck.result["choice"] in ("scroll_guide", "use_cavern"):
                if recheck.result["choice"] == "scroll_guide":
                    task.guide_extension = 4
                    task.guide_stalls = 0
                    task.guide_positions = {}
                else:
                    task._reset_guide()
                    task.defer_weekly = True
                    task.event("ECHO_UNKNOWN", "外部复核后周本保留，按已冻结的普通本方案继续")
                step = task.step(obs)
            elif target == "PHONE":
                step = task._key(obs, "entry", "RECOVER_WORLD")
                admission.reset()
            else:
                task.phase = "entry" if target == "ENTRY" else "world"
                step = task.step(obs)
        else:
            step = task.step(obs)
        if recheck.adaptation:
            trial = recheck.adaptation
            if step.intent in ("REVIEW", "NETWORK_FAILURE") or not trial.confirm(
                obs.frame, obs.scene
            ):
                trial.stop("unverified_exit")
        if daily and step.intent not in ("REVIEW", "NETWORK_FAILURE"):
            incidents.resolve(task, obs)
        if daily and step.intent in ("ACK_NETWORK", "ACK_DISCONNECT", "NETWORK_FAILURE"):
            kind = (
                "download"
                if resource_error
                else "login"
                if source_phase in ("entry", "world")
                else "connection"
            )
            if source_phase != "network_relogin" or not task.snapshot.get("external_relogin"):
                field = task.login_retry_field(obs)
                item = incidents.record(
                    task,
                    obs,
                    kind,
                    "network",
                    action=step.intent,
                    attempts=task.snapshot.get(field, 1) if field else 1,
                )
                item["phase"] = source_phase
        if report:
            report(obs, step)
        if step.command is None:
            return step
        before, old = frame, signature
        if check_stop:
            check_stop()
        try:
            receipt = control.perform(frame, step.command)
        except LaunchError as exc:
            if (
                not daily
                or exc.code != "POINT_BLOCKED"
                or step.intent != "CLAIM_HONOR"
                or task.pending != ("honor", "任务")
                or task.snapshot.get("honor_input_retried")
            ):
                raise
            task.snapshot["honor_input_retried"] = True
            note("NOT_SENT", obs, intent=step.intent, reason=exc.code)
            if evidence:
                evidence.dispatch("NOT_SENT", reason=exc.code)
            obs, step = await _recheck_honor(
                camera, processor, task, obs, step, check_stop, evidence
            )
            before = frame = obs.frame
            old = _signature(obs)
            if report:
                report(obs, step)
            if check_stop:
                check_stop()
            receipt = control.perform(frame, step.command)
        last_intent = step.intent
        if daily and last_intent == "ACK_NETWORK":
            if getattr(receipt, "state", None) != "SENT":
                raise LaunchError("UNCONFIRMED", "未收到登录确认回执，禁止重发")
            login_not_before = receipt.completed_ns + 2_000_000_000
        if daily and last_intent == "CLAIM_SUPPLY" and getattr(receipt, "state", None) == "SENT":
            task.supply_first_ns = receipt.completed_ns
        if daily:
            recovery.submitted(last_intent, obs.scene, task.phase)
            if getattr(receipt, "state", None) == "SENT" and task.phase != "battle":
                progress.sent(last_intent, old)
            else:
                progress.clear()
        if daily and last_intent in ("ENTER", "ACK_NETWORK", "ACK_DISCONNECT", "RECOVER_WORLD"):
            admission.reset()
            task.snapshot.pop("supply_check", None)
        if sent:
            sent(receipt)
        if evidence:
            after_action = last_intent
        elif daily and last_intent in (
            "ENTER",
            "CLAIM_SUPPLY",
            "CONFIRM_SUPPLY",
            "CLOSE_SUPPLY",
            "CLAIM_TASK",
            "CLAIM_MILESTONES",
            "CLAIM_HONOR",
            "CLAIM_SIGNIN",
            "START_BATTLE",
            "REPEAT_ECHO",
        ):
            # Persist the extra context after the timely input and its receipt.
            # Never collect a continuous image stream.
            note("BOUNDARY", previous_obs, intent=last_intent, position="pair_start")
            after_action = last_intent
    return task.stop("超出本轮动作上限")


def main():
    parser = argparse.ArgumentParser(description="在已打开的星铁面板上执行单轮支援或新掉落筛选")
    parser.add_argument("task", choices=("friend", "drops"))
    parser.add_argument("--relic-model", type=Path)
    parser.add_argument("--strategy", type=Path)
    parser.add_argument("--origin", choices=("侵蚀隧洞", "历战余响", "饰品提取"))
    parser.add_argument("--target")
    parser.add_argument("--allow-elevation", action="store_true")
    parser.add_argument("--execute", action="store_true", help="允许实际输入，默认只看第一步")
    parser.add_argument(
        "--record", action="store_true", help="仅保存决策依据帧，隐藏预测供事后独立标注"
    )
    args = parser.parse_args()
    if args.task == "friend":
        task = FriendSupport()
    else:
        if not all((args.relic_model, args.strategy, args.origin, args.target)):
            parser.error("新掉落需提供模型、策略文件、已核实的副本来源及当前培养目标。")
        config = json.loads(args.strategy.read_text(encoding="utf-8-sig"))
        strategy = config.get("strategy", config)
        task = ReviewDrops(strategy, origin=args.origin, target=args.target)
    profile = load_profile("starrail")
    processor = VisualProcessor(model=args.relic_model)

    def show(obs, step):
        if args.record:
            print(
                json.dumps(dict(sample=record_frame(obs.frame).as_posix()), ensure_ascii=False),
                flush=True,
            )
            return
        print(
            json.dumps(
                dict(
                    frame_id=obs.frame.frame_id,
                    scene=obs.scene,
                    facts=obs.facts,
                    issues=obs.issues,
                    intent=step.intent,
                    reason=step.reason,
                    item=step.item_decision,
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )

    with VisualInterface(profile, fps=2, reference_1080=True) as camera:
        if not args.execute:
            obs = asyncio.run(processor.process(camera.capture()))
            show(obs, task.step(obs))
            return 0
        with InputController(profile, allow_elevation=args.allow_elevation) as control:
            result = asyncio.run(run_task(task, camera, processor, control, report=show))
            if args.record:
                print(
                    json.dumps(dict(state=result.intent, reason=result.reason), ensure_ascii=False)
                )
            return 0 if result.intent == "COMPLETE" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (LaunchError, OSError, ValueError) as exc:
        print(json.dumps(dict(state="STOPPED", message=str(exc)), ensure_ascii=False))
        sys.exit(1)
