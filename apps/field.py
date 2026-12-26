"""Bounded foreground field experiments. Each action needs a new observation pair."""

import json
import time
from contextlib import ExitStack
from pathlib import Path

from ext_intf.reference import model_view, target_matches
from ext_intf import LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reflex import PreparedGesture
from ext_intf.stream import LatestStream
from visual_processing.demonstration import Trace
from visual_processing.inspection import emit


def sequence(combo, start=True):
    opening = [("START", combo.battle.opener, "field_interact", 0.45)] if start else []
    return opening + list(combo.steps) + [("END", None, None, 0)]


def decision(step, state, game, last, now, correction=None):
    scene, slot, op, delay = step
    if state == (scene, slot):
        return op, False, delay
    if last and op and correction:
        recover = correction(game, last, state, (now - last["completed_ns"]) / 1e9)
        if recover:
            return recover, True, 0.35
    return None


def play(
    profile,
    owner,
    vision,
    combo,
    folder,
    *,
    start=False,
    timeout=50,
    correction=None,
    extend=None,
    supervisor=None,
    resume_finisher=False,
    progress=None,
    resume_slot=None,
):
    import cv2

    from apps.combo_library import select

    if combo is not select(combo.battle) or (profile.game, vision.version) != (
        combo.battle.game,
        combo.battle.version,
    ):
        raise LaunchError("NO_PLAN", "连招或版本不匹配")
    steps = combo.steps
    cv2.setNumThreads(1)
    if profile.game != vision.game or not 1 <= len(steps) <= 48 or not 0 < timeout <= 75:
        raise ValueError("unreviewed experiment")
    if (
        combo.id in ("wuthering.ash.vi.main", "wuthering.ash.vi.main.400")
        and start
        and not resume_finisher
        and resume_slot is None
    ):
        from apps.wuthering.reflex import run_trial

        return run_trial(
            profile,
            owner,
            vision,
            combo,
            Path(folder),
            limit=timeout,
            progress=progress,
            supervisor=supervisor,
        )
    if resume_finisher and (
        start
        or profile.game != "wuthering"
        or combo.id != "wuthering.ash.vi.v1"
        or not combo.finisher
        or any(s[:2] != ("FIGHT", 1) for s in combo.finisher)
    ):
        raise ValueError("unsupported combat resume")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    report = {
        "game": profile.game,
        "combo": combo.metadata(),
        "observations": [],
        "actions": [],
        "extensions": 0,
        "verified": False,
    }

    def observe(f):
        w = f.window
        if (
            (w.pid, w.hwnd, w.process_started) != owner
            or not target_matches(w, profile.monitor)
            or not w.is_foreground
            or w.window_mode != "fullscreen_like"
            or not model_view(f)
            or not f.input_ready
        ):
            raise LaunchError("UNSAFE_WINDOW", "窗口状态改变")
        if profile.game == "genshin":
            from visual_processing.levels.genshin import action_view

            scene, facts = action_view(vision, f.pixels)
            if scene in ("SEEK", "TREE"):
                # A moving camera may show the trunk before the banner fades.
                # The independent banner is still mandatory for combat exit.
                state = ("CLEAR", None) if vision.match(f.pixels, "CLEAR", 0.78) else (None, None)
            else:
                state = (
                    (scene, facts.get("active_slot"))
                    if scene in ("FIGHT", "START", "CLEAR")
                    else (None, None)
                )
        else:
            state = vision.read(f.pixels)
        if state[0] == "START" and vision.party(f.pixels, hud=True) != combo.battle.slots:
            state = (None, None)
        report["observations"].append([f.frame_id, f.captured_ns, time.perf_counter_ns(), *state])
        return state

    try:
        with ExitStack() as stack:
            ctrl = stack.enter_context(InputController(profile, allow_elevation=True))
            if profile.game == "genshin":
                from apps.genshin.vision_policy import COMBAT

                stream = stack.enter_context(LatestStream(profile, observe, fps=COMBAT.fps))
            else:
                stream = stack.enter_context(LatestStream(profile, observe))
            end = time.monotonic() + timeout
            before = receipt = None
            gate = 0
            plan = (
                list(combo.finisher) + [("END", None, None, 0)]
                if resume_finisher
                else sequence(combo, start)
            )
            if resume_slot is not None:
                if (
                    start
                    or resume_finisher
                    or combo.id != "wuthering.ash.vi.v1"
                    or type(resume_slot) is not int
                    or resume_slot not in (1, 2, 3)
                ):
                    raise ValueError("unsupported resume slot")
                plan = plan[
                    next(i for i, step in enumerate(plan) if step[:2] == ("FIGHT", resume_slot)) :
                ]
            i = 0
            fight_node = "C4.fight" if profile.game == "wuthering" else "combat.FIGHT"
            watch = supervisor.window(fight_node) if supervisor else None
            f = None
            extra_tail = False
            while plan:
                scene, role, op, delay = plan[0]
                trace = Trace(
                    folder / (f"{i:02}" + ("-tail" if extra_tail else "")),
                    profile.game,
                    source="local",
                    version=vision.version,
                )
                if progress:
                    progress.segment(trace, scene)
                previous = warm = None
                prepared = None
                until = min(end, time.monotonic() + (8 if op else 5))
                while time.monotonic() < until:
                    if supervisor and supervisor.check:
                        supervisor.check()
                    f, state = stream.take(receipt.completed_ns if receipt else 0)
                    if receipt:
                        validate_after(receipt, before, f)
                    now = f.captured_ns
                    trace.record(f)
                    if progress:
                        progress.frame(f)
                    trace.append("prediction", frame_id=f.frame_id, scene=state[0], slot=state[1])
                    if state[0]:
                        emit("field", f, model=vision, scene=state[0], slot=state[1])
                    if state[0] == "CLEAR":
                        if not receipt:
                            raise LaunchError("UNVERIFIED", "开战前已显示结算")
                        if previous and previous[0] == state and now - previous[1] < 150_000_000:
                            if progress:
                                progress.pair("CLEAR")
                            report["verified"] = True
                            return report
                        previous = state, now
                        continue
                    if (
                        scene == "END"
                        and extend
                        and receipt
                        and previous
                        and (previous[0] == state and 0 < now - previous[1] < 150_000_000)
                    ):
                        tail = extend(combo, state, report["extensions"])
                        if tail:
                            report["extensions"] += 1
                            trace.append("extend", round=report["extensions"], steps=len(tail))
                            emit(
                                "recovery",
                                f,
                                reason="rotation_exhausted",
                                scene=scene,
                                attempt=report["extensions"],
                                action="敌人仍在场，按当前槽位补招",
                            )
                            plan[:0] = tail
                            scene, role, op, delay = plan[0]
                            previous = None
                    next_input = decision(
                        plan[0],
                        state,
                        profile.game,
                        report["actions"][-1] if receipt else None,
                        now,
                        correction,
                    )
                    if not next_input:
                        previous = (state, now) if scene == "END" else None
                        continue
                    chosen, recover, delay = next_input
                    if prepared != chosen:
                        if warm:
                            warm.close()
                        prepared = chosen
                        previous = warm = None
                        if chosen and chosen != "field_interact":
                            warm = PreparedGesture(ctrl, f, chosen)
                            stack.callback(warm.close)
                    if (
                        not previous
                        or previous[0] != state
                        or now - previous[1] > 150_000_000
                        or now < gate
                        or (warm and not warm.ready)
                    ):
                        previous = state, now
                        continue
                    if not chosen or time.monotonic() >= until:
                        raise LaunchError("UNVERIFIED", "未确认战斗结果")
                    if (
                        warm
                        and profile.game == "wuthering"
                        and time.perf_counter_ns() - now > 90_000_000
                    ):
                        # Saving the keyframe may consume most of the 150 ms budget.
                        # Drop the pair before signalling the native input helper.
                        trace.append("stale_before_send", frame_id=f.frame_id, scene=state[0])
                        previous = None
                        continue
                    if progress and state[0] == "FIGHT":
                        progress.pair("FIGHT")
                    try:
                        receipt = trace.send(warm or ctrl, Command.for_frame(f, chosen), state[0])
                    except LaunchError as exc:
                        if (
                            exc.code != "STALE_FRAME"
                            or not warm
                            or state[0] != "FIGHT"
                            or profile.game != "wuthering"
                            or report.get("expired", 0) >= 3
                        ):
                            raise
                        report["expired"] = report.get("expired", 0) + 1
                        warm.close()
                        warm = previous = prepared = None
                        trace = Trace(
                            folder / f"{i:02}-fresh-{report['expired']}",
                            profile.game,
                            source="local",
                            version=vision.version,
                        )
                        if progress:
                            progress.segment(trace, scene)
                        continue
                    row = {
                        "slot": state[1],
                        "operation": chosen,
                        "correction": bool(recover),
                        "captured_ns": now,
                        "previous_ns": previous[1],
                        "completed_ns": receipt.completed_ns,
                    }
                    if warm:
                        row["sent_ns"] = warm.sent_ns
                        warm.close()
                    report["actions"].append(row)
                    if not recover:
                        plan.pop(0)
                    i += 1
                    gate = receipt.completed_ns + int(delay * 1e9)
                    before = f
                    print(i, state, chosen, flush=True)
                    break
                else:
                    if warm:
                        warm.close()
                    # An exhausted WuWa rotation may still have one opponent.
                    # The gate only selects a plan. The ordinary stream must
                    # independently verify the slot again for each actual input.
                    if (
                        start
                        and not extra_tail
                        and receipt
                        and f
                        and profile.game == "wuthering"
                        and combo.id == "wuthering.ash.vi.v1"
                        and report["extensions"] == 3
                        and state == ("FIGHT", 1)
                        and timeout == 75
                    ):
                        from apps.wuthering.controller import last_enemy_tail

                        if supervisor and supervisor.check:
                            supervisor.check()
                        fresh, state = stream.take(f.captured_ns)
                        validate_after(receipt, before, fresh)
                        trace.record(fresh)
                        if progress:
                            progress.frame(fresh)
                        tail = last_enemy_tail(combo, vision, f, fresh)
                        f = fresh
                        if tail:
                            trace.append("local_recovery", reason="one_enemy_left", steps=len(tail))
                            report["last_enemy_tail"] = True
                            extra_tail = True
                            plan = list(tail) + [("END", None, None, 0)]
                            end = time.monotonic() + 15
                            continue
                    # The supervisor owns input until its fresh-frame handback.
                    if watch and not watch.attempted:
                        watch.enable(ctrl, trace=trace)
                    if (
                        watch
                        and f
                        and receipt
                        and watch.ask(
                            f,
                            "timeout",
                            scene=state[0] or "UNKNOWN",
                            expected={"CLEAR"},
                            targets={"recover": {"CLEAR"}},
                            level="L1 / combat",
                            trace=trace,
                        )
                    ):
                        previous = None
                        cutoff = time.perf_counter_ns()
                        until = time.monotonic() + watch.duration
                        while time.monotonic() < until:
                            if supervisor.check:
                                supervisor.check()
                            f, state = stream.take(cutoff)
                            if not watch.admit(f):
                                continue
                            validate_after(receipt, before, f)
                            trace.record(f)
                            if progress:
                                progress.frame(f)
                            cutoff = f.captured_ns
                            if state[0] == "CLEAR" and watch.agrees("CLEAR"):
                                if previous and 0 < cutoff - previous < 150_000_000:
                                    if progress:
                                        progress.pair("CLEAR")
                                    report["verified"] = True
                                    supervisor.record(fight_node, "CLEAR", "verified")
                                    supervisor.confirm(f, "CLEAR", fight_node)
                                    return report
                                previous = cutoff
                            else:
                                previous = None
                    if watch:
                        watch.unresolved()
                    raise LaunchError("UNVERIFIED", f"等待 {scene} / {role} 超时")
    except Exception as exc:
        report["stop"] = getattr(exc, "code", type(exc).__name__)
        raise
    finally:
        (folder / "summary.json").write_text(
            json.dumps(report, ensure_ascii=False), encoding="utf8"
        )
    return report
