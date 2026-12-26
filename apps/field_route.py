"""Traverse a finite list of reviewed UI states. No retries on missing evidence."""

import asyncio
import time
from dataclasses import asdict

from apps import field_match
from apps.field_tracking import SeekReader
from apps.action_retry import RULES, ActionRetry, same_control
from apps.combo_library import Unavailable
from apps.wuthering.controller import wait_seconds as wu_wait
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from visual_processing.demonstration import Trace
from visual_processing.inspection import emit


def traverse(
    p,
    owner,
    model,
    route,
    folder,
    *,
    decide=None,
    combat=False,
    guard=None,
    supervisor=None,
    multiplier=1,
    settling=False,
    progress=None,
):
    if supervisor and guard is None:
        guard = supervisor.check
    level = combo = None
    if p.game != model.game:
        raise ValueError("game")
    folder.mkdir(parents=True, exist_ok=False)
    receipt = before = None
    with (
        FrameCapture(p, reference_1080=True, shared=supervisor is not None, fps=5) as cam,
        InputController(p, allow_elevation=True) as ctrl,
    ):
        for i, (scene, action) in enumerate(route):
            trace = Trace(folder / f"{i:02}", p.game, source="local", version=model.version)
            if progress:
                target = scene
                if scene == "CLAIM":
                    target = (
                        ("TREE", "RESIN", "LOOT")
                        if p.game == "genshin"
                        else ("REWARD", "DOUBLE" if multiplier == 2 else "SINGLE", "SETTLED")
                    )[i]
                progress.segment(trace, target)
            until = time.monotonic() + (wu_wait(scene) if p.game == "wuthering" else 24)
            ready = False
            last_value = None
            previous_ns = None
            world_since = None
            window = f = None
            guide = None
            retry = retry_frame = None
            if i and receipt and not (decide or settling or combat):
                source, point = route[i - 1]
                edge = f"{source}>{scene}"
                if (
                    edge in RULES[p.game]
                    and isinstance(point, tuple)
                    and receipt.action == "reviewed_click"
                ):
                    retry = ActionRetry(
                        p.game, edge, receipt.completed_ns, session=before.session_id
                    )
            if (
                p.game == "genshin"
                and scene == "BOOK"
                and receipt
                and receipt.action == "field_guide"
            ):
                from apps.genshin.controller import GuideRecovery

                guide = GuideRecovery()
            if supervisor:
                if supervisor.game != p.game:
                    raise LaunchError("UNSAFE_WINDOW", "复核游戏不匹配")
                if p.game == "genshin":
                    from apps.genshin.supervision import claim_scope

                    node, expected, pending = claim_scope(scene, i)
                else:
                    from apps.wuthering.supervision import claim_scope

                    node, expected, pending = claim_scope(scene, i, multiplier)
                pending = pending or settling
                window = supervisor.window(node)
                window.enable(ctrl, trace=trace)
            while True:
                if time.monotonic() >= until:
                    if window and window.ask(
                        f,
                        "timeout",
                        scene="UNKNOWN",
                        expected=expected,
                        pending=pending,
                        targets={"recover": expected},
                        level=(
                            decide.last.observation.detail
                            if isinstance(decide, SeekReader) and decide.last
                            else "L3 / settlement pair"
                        ),
                        trace=trace,
                    ):
                        ready, previous_ns, world_since = False, None, None
                        until = time.monotonic() + window.duration
                        continue
                    if window:
                        window.unresolved()
                    trace.append("route_timeout", scene=scene, index=i)
                    raise LaunchError("UNVERIFIED", scene)
                if guard:
                    guard()
                f = cam.read()
                w = f.window
                if (
                    (w.pid, w.hwnd, w.process_started) != owner
                    or not target_matches(w, p.monitor)
                    or not model_view(f)
                    or w.window_mode != "fullscreen_like"
                    or not w.is_foreground
                    or not f.input_ready
                ):
                    raise LaunchError("UNSAFE_WINDOW", "窗口状态改变")
                if window and not window.admit(f):
                    continue
                if receipt:
                    validate_after(receipt, before, f)
                trace.record(f)
                if progress:
                    progress.frame(f)
                if (
                    receipt
                    and scene in ("DAILY", "TARGET")
                    and f.captured_ns - receipt.completed_ns < 1_300_000_000
                ):
                    continue
                value = None
                if decide:
                    value = (
                        asyncio.run(decide.read(f, i, trace))
                        if isinstance(decide, SeekReader)
                        else decide(f.pixels, i)
                    )
                    ok = value is not None
                    if ok:
                        scene, action = value[:2]
                elif scene == "GUIDE" and p.game == "wuthering" and i + 1 < len(route):
                    # The guide remembers its last tab. A red notification can
                    # change the sidebar template even on the right page.
                    on_daily = model.match(f.pixels, "PAGE")
                    action = route[i][1]
                    if on_daily and route[i + 1][0] == "DAILY":
                        action = None
                    ok = on_daily or model.match(f.pixels, "GUIDE", 0.82)
                    value = "daily_page" if on_daily else "guide"
                elif scene == "DAILY":
                    ok = model.match(f.pixels, "PAGE")
                    if ok:
                        value = model.daily(f.pixels)
                elif scene == "TARGET":
                    value = model.target(f.pixels)
                    ok = value is not None
                else:
                    ok = model.match(f.pixels, scene, 0.82)
                if window:
                    from visual_processing.games.menu_ocr import interruption

                    signal = (
                        interruption(f.pixels)
                        if not ok or scene in ("TREE", "RESIN", "SINGLE", "DOUBLE")
                        else None
                    )
                    pause = window.interruption.observe(
                        f, signal, pending=pending, expected=expected, trace=trace
                    )
                    if pause:
                        ready, previous_ns, retry_frame, world_since = False, None, None, None
                        if pause == "stop":
                            raise LaunchError("NETWORK_REVIEW", scene)
                        if pause == "extend":
                            until = time.monotonic() + window.duration
                        continue
                if retry and not (window and window.attempted):
                    unchanged = (
                        not ok
                        and model.match(f.pixels, source, 0.86)
                        and same_control(before.pixels, f.pixels, point)
                    )
                    decision = retry.sample(f, same=unchanged)
                    if decision in ("retry", "exhausted"):
                        trace.append(
                            "action_feedback",
                            frame_id=f.frame_id,
                            node=scene,
                            session_id=f.session_id,
                            **retry.evidence(),
                        )
                        if decision == "exhausted":
                            if window and window.ask(
                                f,
                                "exhausted",
                                scene=source,
                                expected=expected,
                                pending=False,
                                targets={"recover": expected},
                                level="L3 / unchanged tab",
                                trace=trace,
                                attempts=retry.failures,
                            ):
                                ready, previous_ns = False, None
                                until = time.monotonic() + window.duration
                                continue
                            if window:
                                window.unresolved()
                            raise LaunchError("UNVERIFIED", "菜单切换重试已耗尽 " + edge)
                        x, y = point
                        if supervisor:
                            from apps.incidents import begin

                            begin(
                                supervisor.incidents,
                                node,
                                f,
                                source,
                                "retry",
                                "action_retry",
                                attempts=retry.failures,
                                action=edge,
                            )
                            supervisor.changed()
                        step = Trace(
                            folder / f"{i:02}-retry-{retry.failures}",
                            p.game,
                            source="local",
                            version=model.version,
                        )
                        step.record(retry_frame)
                        step.record(f)
                        cmd = Command.for_frame(
                            f, "click_element", (2 * x - 4, 2 * y - 4, 2 * x + 4, 2 * y + 4)
                        )
                        if guard:
                            guard()
                        receipt = step.send(ctrl, cmd, source)
                        retry.sent(receipt.completed_ns)
                        before = f
                        ready, previous_ns = False, None
                        continue
                    retry_frame = f if unchanged else None
                if guide:
                    status = guide.check(f, ok, model.match(f.pixels, "WORLD", 0.82))
                    ok = status == "book"
                    if status in ("reread", "review"):
                        trace.append(
                            "recheck",
                            node="daily.BOOK",
                            reason="world_after_guide",
                            attempt=guide.checks,
                            status=status,
                        )
                    if status == "review":
                        if window and window.ask(
                            f,
                            "exhausted",
                            scene="WORLD",
                            expected=expected,
                            pending=pending,
                            targets={"recover": expected},
                            level="L3 / book",
                            trace=trace,
                            attempts=guide.checks,
                        ):
                            # Re-open the reader, never send F1 again.
                            guide = None
                            ready, previous_ns, world_since = False, None, None
                            until = time.monotonic() + window.duration
                            continue
                        raise LaunchError(
                            "GUIDE_NOT_OPEN", "手册未打开，保留当前进度，未重复发送 F1"
                        )
                if combat and ok:
                    if (p.game, scene) in field_match.STAGES:
                        value = field_match.stage(model, f.pixels)
                        ok = value == scene
                    elif scene == "TEAM":
                        value = model.party(f.pixels)
                        ok = bool(value)
                    elif scene == "START":
                        ok = combo is not None and field_match.ready(model, f.pixels, combo)
                        if (
                            not ok
                            and combo
                            and combo.id in ("wuthering.ash.vi.main", "wuthering.ash.vi.main.400")
                        ):
                            # The activation controller can correct a missed swap.
                            # It requires a new pair on the opener before interact.
                            current, slot = model.read(f.pixels)
                            value = slot
                            ok = (
                                current == "START"
                                and slot in (1, 2, 3)
                                and model.party(f.pixels, hud=True) == combo.battle.slots
                            )
                if previous_ns is not None and not 0 < f.captured_ns - previous_ns <= 800_000_000:
                    ready = False
                    world_since = None
                previous_ns = f.captured_ns
                if (
                    scene == "WORLD"
                    and action == "field_guide"
                    and p.game in ("genshin", "wuthering")
                ):
                    if not ok:
                        world_since = None
                    elif world_since is None:
                        world_since = f.captured_ns
                    ok = ok and f.captured_ns - world_since >= 3_000_000_000
                if value != last_value:
                    ready = False
                last_value = value
                trace.append("prediction", expected=scene, matched=ok, value=value)
                if ok:
                    emit("field", f, model=model, scene=scene)
                if not (ok and ready):
                    ready = ok
                    continue
                if window:
                    if scene not in expected or not window.agrees(scene):
                        window.unresolved()
                        raise LaunchError("UNVERIFIED", "复核后证据与本地寻奖或结算不符")
                    supervisor.record(node, scene, "verified")
                    supervisor.confirm(f, scene, node)
                if (
                    scene == "CHEST"
                    and p.game == "wuthering"
                    and action in ("field_left", "field_right")
                ):
                    marker = model.chest(f.pixels)
                    side = "左" if action == "field_left" else "右"
                    details = {
                        "reason": "chest_bearing",
                        "scene": scene,
                        "attempt": i + 1,
                        "action": f"根据宝箱方向向{side}转",
                        "marker": marker,
                    }
                    trace.append("recovery", **details)
                    emit("recovery", f, **details)
                if combat:
                    if (p.game, scene) in field_match.STAGES:
                        level = value
                    if scene == "TEAM":
                        try:
                            mode = (
                                "main"
                                if p.game == "wuthering" and ("READY", "field_1") in route
                                else "standard"
                            )
                            combo = field_match.choose(model, level, value, mode=mode)
                        except Unavailable as exc:
                            trace.append("combo_stop", code=exc.code, battle=asdict(exc.battle))
                            raise
                        trace.append("combo", **combo.metadata())
                if progress:
                    progress.pair(scene)
                if combat and scene == "START":
                    return combo
                print(scene, action, flush=True)
                if action is None:
                    return f
                if isinstance(action, tuple):
                    x, y = action
                    cmd = Command.for_frame(
                        f, "click_element", (2 * x - 4, 2 * y - 4, 2 * x + 4, 2 * y + 4)
                    )
                else:
                    cmd = Command.for_frame(f, action)
                if guard:
                    guard()
                receipt = trace.send(ctrl, cmd, scene)
                before = f
                if decide:
                    time.sleep(0.65)
                break
    if decide:
        raise LaunchError("UNVERIFIED", "场景导航超过动作上限")
    return None
