"""Rejoin a verified party's rotation at the active slot, even after a missed swap."""

import time
from contextlib import closing
from dataclasses import asdict, dataclass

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


@dataclass(frozen=True)
class Move:
    step: int
    operation: str
    delay: float
    reason: str


@dataclass(frozen=True)
class Swap:
    source: int
    operation: str
    sent_ns: int
    retried: bool


class Rotation:
    """One verified fight. Proposals are pure, only a sent gesture changes state."""

    # No interaction key, target coordinates, echo transform or blind swap.
    FILL = ("field_attack", "field_skill", "field_attack", "field_heavy")
    SWAPS = ("field_1", "field_2", "field_3")

    def __init__(self, combo):
        self.combo = combo
        self.cursor = self.fills = 0
        self.last_ns = self.swap = self.echo_ns = None

    def propose(self, state, now_ns):
        scene, slot = state
        if self.last_ns is not None and now_ns <= self.last_ns:
            return None
        if scene == "ECHO":
            # Slot 3's transform has its own end button. Never toggle a normal
            # echo or infer a transform from missing portraits during a cutscene.
            if self.echo_ns is not None and now_ns - self.echo_ns >= 1_600_000_000:
                return Move(self.cursor, "field_echo", 0.28, "exit_echo")
            return None
        if scene == "COMBAT_HUD" and slot is None:
            return Move(self.cursor, self.FILL[self.fills % len(self.FILL)], 0.22, "hidden_slot")
        if scene != "FIGHT" or type(slot) is not int or slot not in (1, 2, 3):
            return None
        if self.swap and slot == self.swap.source:
            # Keep dealing damage through the swap cooldown. Retry once, then
            # rejoin the actual slot even if the requested character is down.
            if now_ns - self.swap.sent_ns < 1_000_000_000:
                return Move(self.cursor, self.FILL[self.fills % len(self.FILL)], 0.18, "cover_swap")
            if not self.swap.retried:
                return Move(self.cursor, self.swap.operation, 0.25, "retry_swap")
        steps = self.combo.steps
        expected = steps[self.cursor][1]
        if not self.swap and slot != expected:
            if self.last_ns is None:
                return Move(
                    self.cursor, f"field_{self.combo.battle.opener}", 0.25, "restore_opener"
                )
            # The main-first rotation wraps from the end of slot 1's attacks
            # to the old slot 3 opener without a switch in the recorded combo.
            if expected == 3 and slot == steps[self.cursor - 1][1] == 1:
                return Move(self.cursor, "field_3", 0.25, "rotate_to_third")
        step, op, delay = rotation_step(self.combo, slot, self.cursor)
        return Move(step, op, delay, "combo" if step == self.cursor else "rejoin")

    def sent(self, move, slot, completed_ns):
        self.last_ns = completed_ns
        if move.reason in ("cover_swap", "hidden_slot"):
            self.fills += 1
            return
        self.fills = 0
        self.echo_ns = completed_ns if slot == 3 and move.operation == "field_echo" else None
        self.swap = (
            Swap(slot, move.operation, completed_ns, move.reason == "retry_swap")
            if move.operation in self.SWAPS
            else None
        )
        if move.reason in ("combo", "rejoin"):
            self.cursor = (move.step + 1) % len(self.combo.steps)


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
        or combo.id
        not in ("wuthering.ash.vi.v1", "wuthering.ash.vi.main", "wuthering.ash.vi.main.400")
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
    gate = retries = 0
    rotation = Rotation(combo)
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
                trace.append(
                    "combat_stalled",
                    node="C4.echo" if scene == "ECHO" else "C4.fight",
                    frame_id=f.frame_id,
                    scene=scene,
                    slot=slot,
                    cursor=rotation.cursor,
                )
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
            move = rotation.propose(state, f.captured_ns)
            if not move:
                continue
            op = move.operation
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
                    if current != state or rotation.propose(current, new.captured_ns) != move:
                        last = (new, current) if current[0] == "CLEAR" else None
                        break
                    if (
                        not 0 < new.captured_ns - last[0].captured_ns <= 220_000_000
                        or time.perf_counter_ns() - min(new.received_ns, new.captured_ns)
                        > 120_000_000
                    ):
                        last = new, current
                        continue
                    if guard:
                        guard()
                    if time.monotonic() - start >= min(100, limit):
                        break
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
                            node="C4.echo" if scene == "ECHO" else "C4.fight",
                            scene=scene,
                            step=move.step,
                            cursor=rotation.cursor,
                            reason=move.reason,
                            rejoined=move.reason == "rejoin",
                            swap=asdict(rotation.swap) if rotation.swap else None,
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
                        print(slot, op, move.step, move.reason, flush=True)
                        previous_action = receipt, new
                        gate = receipt.completed_ns + int(min(move.delay, 0.55) * 1e9)
                        rotation.sent(move, slot, receipt.completed_ns)
                        epoch = time.monotonic()
                        retries = 0
                        last = None
                    break
    return False
