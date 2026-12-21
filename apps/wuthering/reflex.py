"""Rejoin a verified party's rotation at the active slot, even after a missed swap."""

import time
from contextlib import closing
from dataclasses import asdict

from ext_intf import LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from ext_intf.reflex import PreparedGesture
from ext_intf.stream import LatestStream
from visual_processing.demonstration import Trace


def rotation_step(combo, slot, cursor):
    """Use a real attack on the observed character instead of a blind switch loop."""
    if type(slot) is not int or slot not in (1, 2, 3):
        return None
    steps = combo.steps
    cursor %= len(steps)
    if steps[cursor][:2] != ("FIGHT", slot):
        cursor = next(
            (
                i
                for i, step in enumerate(steps)
                if step[:2] == ("FIGHT", slot)
                and step[2] in ("field_skill", "field_attack", "field_heavy")
            ),
            None,
        )
        if cursor is None:
            return None
    return cursor, steps[cursor][2], steps[cursor][3]


def combat_view(vision, image):
    """A hidden portrait is tolerable only while all three combat anchors agree."""
    scene, slot = vision.read(image)
    if (
        not scene
        and not slot
        and vision.match(image, "CLOCK", 0.75)
        and vision.match(image, "FIGHT", 0.74)
        and vision.match(image, "HUD", 0.80)
    ):
        return "COMBAT_HUD", None
    return scene, slot


def activation(vision, image, combo, index, *, interacted=False):
    """Reconfirm the roster before each opener correction. Never repeat interact."""
    scene, slot = combat_view(vision, image)
    if interacted:
        return ("FIGHT", None) if scene in ("FIGHT", "COMBAT_HUD") else None
    if scene != "START" or vision.party(image, hud=True) != combo.battle.slots:
        return None
    if slot == combo.battle.opener:
        return "START", "field_interact"
    if slot in (1, 2, 3) and index < 2:
        return "START", f"field_{combo.battle.opener}"
    return None


def run_trial(profile, owner, vision, combo, folder, *, limit, progress=None, supervisor=None):
    from apps.field_route import traverse
    from apps.wuthering.retry import retry_defeat

    guard = (supervisor.check if supervisor else None) or (lambda: None)

    for attempt in range(3):
        interact_at = None

        def decide(image, index):
            nonlocal interact_at
            # traverse advances the index only after a successful input receipt.
            sent = interact_at is not None and index > interact_at
            selected = activation(vision, image, combo, index, interacted=sent)
            if not sent:
                interact_at = index if selected == ("START", "field_interact") else None
            return selected

        path = folder if attempt == 0 else folder / f"retry-{attempt}"
        if attempt:
            # Only an independently re-read failure can restart a free fight.
            # No reward interaction is reachable until a later clear pair.
            retry_defeat(profile, owner, vision, path / "defeat", guard=guard)
            traverse(
                profile,
                owner,
                vision,
                [("READY", "field_1"), ("READY", "field_walk")],
                path / "reenter",
                guard=guard,
            )
        traverse(
            profile,
            owner,
            vision,
            [("START", None)] * 3 + [("FIGHT", None)],
            path / "activate",
            guard=guard,
            decide=decide,
            progress=None if attempt else progress,
        )
        try:
            return {
                "verified": rescue(
                    profile,
                    owner,
                    vision,
                    combo,
                    path / "actions",
                    limit=limit,
                    progress=progress,
                    guard=guard,
                    supervisor=supervisor,
                    allow_retry=attempt < 2,
                ),
                "retries": attempt,
            }
        except LaunchError as exc:
            if exc.code != "CHALLENGE_FAILED" or attempt == 2:
                raise


def rescue(
    profile,
    owner,
    vision,
    combo,
    folder,
    *,
    limit=60,
    progress=None,
    guard=None,
    supervisor=None,
    allow_retry=False,
):
    from apps.combo_library import select

    if (
        profile.game != "wuthering"
        or combo.id not in ("wuthering.ash.vi.v1", "wuthering.ash.vi.main")
        or combo is not select(combo.battle)
        or vision.version != combo.battle.version
    ):
        raise LaunchError("NO_PLAN", "需外部校准连招")

    def observe(f):
        w = f.window
        if not (
            (w.pid, w.hwnd, w.process_started) == owner
            and f.input_ready
            and w.is_foreground
            and w.window_mode == "fullscreen_like"
            and f.origin == "WGC"
            and target_matches(w, profile.monitor)
            and model_view(f)
        ):
            raise LaunchError("INSTANCE_CHANGED", "战斗窗口已变")
        return combat_view(vision, f.pixels)

    start = time.monotonic()
    gate = index = retries = 0
    previous_action = None
    last = None
    epoch = start
    watch = supervisor.window("C4.fight") if supervisor else None
    check_defeat = start + 2
    with (
        InputController(profile, allow_elevation=True) as ctrl,
        LatestStream(profile, observe) as stream,
    ):
        while time.monotonic() - start < min(100, limit):
            if guard:
                guard()
            f, state = stream.take(gate)
            if watch and not watch.fresh(f):
                continue
            if previous_action:
                validate_after(*previous_action, f)
                previous_action = None
            scene, slot = state
            if (
                scene == "CLEAR"
                and last
                and last[1] == state
                and 0 < f.captured_ns - last[0].captured_ns < 220_000_000
            ):
                trace = Trace(
                    folder / "cleared", profile.game, source="local", version=vision.version
                )
                trace.record(last[0])
                trace.record(f)
                trace.append("result", scene=scene)
                if supervisor:
                    supervisor.confirm(f, scene, "C4.fight")
                if progress:
                    progress.segment(trace, scene)
                    progress.frame(last[0])
                    progress.frame(f)
                    progress.pair(scene)
                return True
            last = f, state
            if not scene and time.monotonic() - epoch >= 2 and time.monotonic() >= check_defeat:
                check_defeat = time.monotonic() + 2
                proof = vision.retry_button(f.pixels)
                if proof and allow_retry:
                    if supervisor:
                        from apps.incidents import begin

                        begin(
                            supervisor.incidents,
                            "C4.fight",
                            f,
                            "DEFEAT",
                            "retry",
                            "challenge_failed",
                            action="复核免费重新挑战",
                        )
                        supervisor.changed()
                    trace = Trace(
                        folder / "failure", profile.game, source="local", version=vision.version
                    )
                    trace.record(f)
                    trace.append("defeat_candidate", labels=proof, frame_id=f.frame_id)
                    raise LaunchError("CHALLENGE_FAILED", "检测到挑战失败，重新核验重试按钮")
            if time.monotonic() - epoch > 7:
                trace = Trace(
                    folder / f"lost-{f.frame_id}",
                    profile.game,
                    source="local",
                    version=vision.version,
                )
                trace.record(f)
                trace.append("combat_stalled", scene=scene, slot=slot, cursor=index)
                if progress:
                    progress.segment(trace, "FIGHT")
                    progress.frame(f)
                if watch and watch.ask(
                    f,
                    "timeout",
                    scene=scene or "UNKNOWN",
                    expected={"CLEAR", "FIGHT"},
                    targets={"recover": {"CLEAR", "FIGHT"}},
                    level="L1 / combat",
                    trace=trace,
                ):
                    gate = time.perf_counter_ns()
                    epoch = time.monotonic()
                    last = None
                    continue
                if watch:
                    watch.unresolved()
                raise LaunchError("CHECK_COMBAT", "未确认战斗或通关")
            if scene == "COMBAT_HUD" and time.monotonic() - epoch >= 1.0:
                # The timer, monster objective and skill HUD still agree.
                # Keep attacking while the active portrait is obscured.
                step, op, delay = index, "field_attack", 0.18
            elif scene == "FIGHT" and slot in (1, 2, 3):
                step, op, delay = rotation_step(combo, slot, index)
            else:
                continue
            if watch and not watch.agrees("FIGHT"):
                watch.unresolved()
                raise LaunchError("CHECK_COMBAT", "复核与当前战斗证据冲突")
            with closing(PreparedGesture(ctrl, f, op)) as warm:
                while not warm.ready and time.monotonic() - epoch < 7:
                    time.sleep(0.005)
                if not warm.ready:
                    break
                for _ in range(12):
                    new, current = stream.take(last[0].captured_ns)
                    if current != state:
                        last = None
                        break
                    if (
                        new.captured_ns - last[0].captured_ns > 220_000_000
                        or time.perf_counter_ns() - min(new.received_ns, new.captured_ns)
                        > 120_000_000
                    ):
                        last = new, current
                        continue
                    if guard:
                        guard()
                    cmd = Command.for_frame(new, op)
                    receipt = None
                    error_code = "input_not_confirmed"
                    try:
                        receipt = warm.perform(new, cmd)
                    except LaunchError as exc:
                        error_code = exc.code
                        if exc.code != "STALE_FRAME" or retries >= 5:
                            raise
                        retries += 1
                    finally:
                        t = Trace(
                            folder / str(new.frame_id),
                            profile.game,
                            source="local",
                            version=vision.version,
                        )
                        t.record(last[0])
                        t.record(new)
                        t.append(
                            "decision",
                            intent=op,
                            slot=slot,
                            command=asdict(cmd),
                            node="C4.fight",
                            scene=scene,
                            step=step,
                            rejoined=step != index,
                        )
                        if receipt:
                            t.append("receipt", **asdict(receipt))
                        else:
                            t.append("error", code=error_code)
                        if progress:
                            progress.segment(t, "FIGHT")
                            progress.frame(last[0])
                            progress.frame(new)
                            progress.pair("FIGHT")
                    if receipt:
                        print(slot, op, step, flush=True)
                        previous_action = receipt, new
                        gate = receipt.completed_ns + int(min(delay, 0.55) * 1e9)
                        epoch = time.monotonic()
                        retries = 0
                        if scene == "FIGHT":
                            index = (step + 1) % len(combo.steps)
                        last = None
                    break
    return False
