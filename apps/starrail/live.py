"""Opt-in, bounded local support or drop review on an already visible game panel."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import time

from ext_intf import LaunchError, VisualInterface, load_profile
from ext_intf.control import InputController
from ext_intf.feedback import validate_after
from visual_processing import VisualProcessor, inspection
from visual_processing.trace import record_frame
from .agent import FriendSupport, ReviewDrops
from .controller import animation_pending
from .route import DailyRoute


def _signature(obs):
    # Ignore cosmetic timing changes. Balances and payment sources must match.
    facts = {
        k: v
        for k, v in obs.facts.items()
        if k not in ("latency_ms", "message", "refresh_in_minutes")
    }
    if obs.scene == "WORLD":
        return obs.scene, facts.get("area")
    if obs.facts.get("message") == "队伍角色已满":
        facts["blocked"] = True
    return (obs.scene, facts, obs.issues, obs.elements)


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
):
    """One foreground task. A submitted input cannot repeat while waiting for proof."""
    receipt = before = old = None
    last_intent = None
    refocused = set()
    for _ in range(max_steps):
        budget, expected = (waits or {}).get(last_intent, (timeout, None))
        deadline = time.monotonic() + budget
        previous = None
        confirmed = False
        failed_reads = 0
        obs = None
        while True:
            if time.monotonic() >= deadline:
                if (
                    not inspection.enabled()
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
                if exc.code == "FRAME_TIMEOUT" and inspection.enabled():
                    previous = None
                    continue
                if exc.code not in ("LAYOUT_CHANGED", "DISPLAY_RECOVERING", "WINDOW_MOVING"):
                    raise
                # No decision or command retry. Keep the original proof deadline.
                previous = None
                await asyncio.sleep(min(0.2, max(0, deadline - time.monotonic())))
                continue
            if not frame.input_ready:
                previous = None
                continue
            passive = (
                focus_result
                and last_intent in (None, "ENTER", "ACK_NETWORK", "OPEN_TEAM", "START_BATTLE")
                and last_intent not in refocused
            )
            if frame.origin != "WGC" or not (frame.window.is_foreground or passive):
                raise LaunchError("NOT_FOREGROUND", "仅接受前台实机画面。")
            if receipt:
                validate_after(receipt, before, frame)
            if inspection.enabled():
                obs = await processor.process(frame, evidence=True)
                inspection.emit("starrail", frame, observation=obs)
            else:
                obs = await processor.process(frame)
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
                    refocused.add(last_intent)
                    focus_result(frame)
                continue
            if not interrupt and intercept and intercept(frame, obs.scene):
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
            signature = _signature(obs)
            persistent_error = (
                last_intent == "ACK_NETWORK"
                and interrupt
                and time.perf_counter_ns() - receipt.completed_ns >= 2_000_000_000
            )
            if (
                obs.scene in ("LOADING", "UNKNOWN")
                or (signature == old and not persistent_error)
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
                and frame.captured_ns > previous[3]
                and time.monotonic() < deadline
            ):
                # Re-evaluate an uncertain decision on disjoint pairs of fresh frames.
                # Only the real step below may advance the route or dispatch input.
                if inspection.enabled() and isinstance(task, DailyRoute) and not interrupt:
                    reason = task.preview_review(obs)
                    if reason:
                        failed_reads += 1
                        inspection.emit(
                            "recheck",
                            frame,
                            attempt=failed_reads,
                            limit=3,
                            scene=obs.scene,
                            reason=reason,
                            intent=last_intent or "START",
                        )
                        if failed_reads < 3:
                            previous = None
                            continue
                confirmed = True
                break
            previous = signature, frame.session_id, frame.frame_id, frame.captured_ns
        if not confirmed:
            if failure and obs is not None:
                failure(obs)
            raise LaunchError("UNVERIFIED", "未见连续两帧一致的新状态，停止输入。")
        step = task.step(obs)
        if report:
            report(obs, step)
        if step.command is None:
            return step
        before, old = frame, signature
        if check_stop:
            check_stop()
        receipt = control.perform(frame, step.command)
        last_intent = step.intent
        if sent:
            sent(receipt)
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
