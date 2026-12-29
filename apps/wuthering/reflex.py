"""Rejoin a verified party's rotation at the active slot, even after a missed swap."""

import os
import time
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from apps.combo_library import (
    HUMAN,
    bind_combat,
    demonstrated,
    party_rotation,
    valid_client_version,
)
from apps.human_rotation import Action, Feedback

from ext_intf import LaunchError
from ext_intf.control import Command, InputController, WU_PREPARED
from .tacet import MODES, agrees, bearing, enemy_bar, may_hold, next_gate, skill_cue
from .characters import CHARACTERS, Lili
from .tacet import approach, middle_bound, obscured_fight, pursuit, same_target
from .tacet import confirmed_pointer
from apps.target_tracking import TargetTrackingController
from visual_processing.games.combat_targets import observe as read_target
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from ext_intf.reflex import PreparedGesture
from ext_intf.stream import LatestStream
from visual_processing.demonstration import Trace
from visual_processing.games.wuthering_menu import active_health, zero_health

TACET_LIMIT = 160


def tacet_extension(vision, battle, first, second, elapsed, limit):
    """One extra minute only for a still timed Tacet fight, never a second entry."""
    if (
        limit <= 100
        or not 85 <= elapsed < 100
        or battle != HUMAN["tacet"]
        or first.session_id != second.session_id
        or first.frame_id >= second.frame_id
        or not 0 < second.captured_ns - first.captured_ns <= 220_000_000
    ):
        return None
    if all(
        vision.arena(f.pixels) == "tacet"
        and vision.read(f.pixels)[0] == "FIGHT"
        and vision.party(f.pixels, hud=True) == battle.slots
        for f in (first, second)
    ):
        return min(limit, TACET_LIMIT)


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

    def __init__(self, combo, *, relay=False, adaptive=False, party=None):
        self.combo = combo
        self.party = party
        roster = getattr(getattr(combo, "battle", None), "slots", ())
        self.members = (
            party.members
            if party
            else tuple(
                CHARACTERS[name](name, slot=i)
                for i, name in enumerate(roster, 1)
                if name in CHARACTERS
            )
        )
        self.transform = next((m for m in self.members if isinstance(m, Lili)), None)
        # Older receipt-only logs have no Battle. Their sole known transform
        # was the third slot. Never infer a party or enable a relay from that.
        self.form_slot = self.transform.slot if self.transform else (3 if not roster else None)
        self.relay = (
            (relay or adaptive)
            and combo.id in ("wuthering.tacet.l1", "wuthering.party.l1")
            and (
                roster == HUMAN["tacet"].slots or (party is not None and self.transform is not None)
            )
        )
        self.adaptive = adaptive and self.relay
        self.relay_ns = None
        self.parked_form = False
        self.learned = Feedback(combo) if getattr(combo, "id", "").endswith(".l1") else None
        self.cursor = self.fills = 0
        self.last_ns = self.swap = self.echo_ns = None

    def observe_party(self, pair, state, step):
        """Record after dispatch. Never attribute a HUD from an animation to a teammate."""
        if self.party is None:
            return None
        from visual_processing.games.wuthering_menu import combat_health

        scene, slot = state
        levels = [None] * len(self.members)
        if scene == "FIGHT" and slot in (1, 2, 3):
            a, b = (combat_health(f.pixels) for f in pair)
            if a is not None and b is not None and abs(a - b) <= 5:
                levels[slot - 1] = b
        else:
            slot = None
        self.party.observe(
            pair[-1],
            slot,
            {
                "percentages": levels,
                "slots": ["unknown" if hp is None else "low" if hp < 30 else "ok" for hp in levels],
            },
        )
        return self.party.record(step)

    def propose(self, state, now_ns, image=None):
        scene, slot = state
        if self.last_ns is not None and now_ns <= self.last_ns:
            return None
        if scene == "ECHO":
            if self.relay_ns is not None:
                # Switch input did not dismiss the form. End it once, then
                # let Feedback observe the actual slot and cover a missed swap.
                if now_ns - self.relay_ns >= 850_000_000:
                    return Move(self.cursor, "field_echo", 0.28, "exit_echo")
                return None
            if self.parked_form and self.swap and self.swap.operation == f"field_{self.form_slot}":
                # Returning to Lili after an early swap. End her transform once
                # without advancing her routine.
                return Move(self.cursor, "field_echo", 0.28, "exit_echo")
            # Lili's transform has its own end button. Never toggle a normal
            # echo or infer a transform from missing portraits during a cutscene.
            if self.echo_ns is not None and now_ns - self.echo_ns >= 1_600_000_000:
                if self.relay:
                    switch = self.transform.relay(self.combo.steps, self.cursor)
                    if switch:
                        return Move(*switch, "combo")
                return Move(self.cursor, "field_echo", 0.28, "exit_echo")
            return None
        if scene == "COMBAT_HUD" and slot is None:
            return Move(self.cursor, self.FILL[self.fills % len(self.FILL)], 0.22, "hidden_slot")
        if scene != "FIGHT" or type(slot) is not int or slot not in (1, 2, 3):
            return None
        if self.learned:
            move = self.learned.propose(slot, now_ns)
            if self.adaptive and move and move.reason == "combo":
                actor = self.members[slot - 1]
                cue = skill_cue(image, actor.cue_index) if actor.cue_index else None
                move = actor.adjust(move, cue)
            return move and Move(move.index, move.operation, move.delay, move.reason)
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
        if move.reason in ("pursue", "acquire", "reacquire"):
            # Movement was inserted before a skill. Preserve the combo step.
            self.last_ns = completed_ns
            return
        handoff = (
            self.relay
            and slot is None
            and move.operation in self.SWAPS
            and self.echo_ns is not None
        )
        self.relay_ns = completed_ns if handoff else None
        if handoff:
            slot = self.form_slot  # source confirmed by the transform receipt
            self.parked_form = True
        elif slot == self.form_slot or move.reason == "exit_echo":
            self.parked_form = False
        if self.adaptive:
            if move.operation in self.SWAPS:
                for actor in self.members:
                    actor.sent(move)
            elif slot in (1, 2, 3):
                self.members[slot - 1].sent(move)
        reason = "combo" if move.reason in ("defer_q", "late_q") else move.reason
        if self.learned and reason not in (
            "hidden_slot",
            "exit_echo",
            "prepare_form",
            "charge_second",
        ):
            self.learned.sent(Action(move.operation, move.delay, reason, move.step), completed_ns)
        self.last_ns = completed_ns
        if move.reason in ("cover_swap", "hidden_slot"):
            self.fills += 1
            return
        self.fills = 0
        self.echo_ns = (
            completed_ns
            if slot and slot == self.form_slot and move.operation == "field_echo"
            else None
        )
        self.swap = (
            Swap(slot, move.operation, completed_ns, move.reason == "retry_swap")
            if move.operation in self.SWAPS
            else None
        )
        if reason in ("combo", "rejoin"):
            self.cursor = (move.step + 1) % len(self.combo.steps)


def fitted_rotation(vision, images, battle):
    """The planned stage, current objective and ordered HUD must independently agree."""
    if len(images) != 2 or not valid_client_version(vision.version):
        return None
    key = next(
        (k for k in ("tacet", "keto") if replace(battle, version=HUMAN[k].version) == HUMAN[k]),
        None,
    )
    if key and all(
        vision.arena(im) == key
        and vision.read(im)[0] == "FIGHT"
        and vision.party(im, hud=True) == battle.slots
        for im in images
    ):
        return demonstrated(HUMAN[key])


def combat_view(vision, image):
    """A hidden portrait is tolerable only while all three combat anchors agree."""
    scene, slot = vision.read(image)
    if (
        not scene
        and not slot
        and vision.match(image, "CLOCK", 0.75)
        and (
            vision.match(image, "FIGHT", 0.74)
            or (hasattr(vision, "arena") and vision.arena(image) == "tacet")
        )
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


def opener_action(selected, image):
    """A matched low-health pair returns from traverse before interaction."""
    if selected == ("START", "field_interact"):
        hp = active_health(image)
        if hp and hp[0] * 10 < hp[1] * 3:
            return "START", None, "low_health", hp
    return selected


def run_trial(profile, owner, vision, combo, folder, *, limit, progress=None, supervisor=None):
    from apps.field_route import traverse
    from apps.wuthering.retry import retry_defeat

    guard = (supervisor.check if supervisor else None) or (lambda: None)

    for attempt in range(3):
        interact_at = None
        low = None

        def decide(image, index):
            nonlocal interact_at, low
            # traverse advances the index only after a successful input receipt.
            sent = interact_at is not None and index > interact_at
            selected = activation(vision, image, combo, index, interacted=sent)
            if not sent:
                selected = opener_action(selected, image)
                low = selected[3] if selected and len(selected) == 4 else None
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
                [("READY", f"field_{combo.battle.opener}"), ("READY", "field_walk")],
                path / "reenter",
                guard=guard,
            )
        basis = traverse(
            profile,
            owner,
            vision,
            [("START", None)] * 3 + [("FIGHT", None)],
            path / "activate",
            guard=guard,
            decide=decide,
            progress=None if attempt else progress,
        )
        if low:
            if supervisor:
                from apps.incidents import begin

                begin(
                    supervisor.incidents,
                    "C4.leave",
                    basis,
                    "LOW_HEALTH",
                    "revive",
                    "low_opener",
                    action=f"起手位 {low[0]}/{low[1]}，先回中枢恢复再重打",
                )
                supervisor.changed()
            raise LaunchError("REVIVE_REQUIRED", "起手位血量不足三成，暂不开战")
        try:
            # Per-run opt-in during validation. Never change the daily route
            # or the reward multiplier on the basis of the combat profile.
            macro = os.environ.get("GA_WUTHERING_TEAM_MACRO") == "1" and party_rotation(
                combo.battle
            )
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
                    tacet_mode="macro" if macro else None,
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
    tacet_mode=None,
):
    from apps.combo_library import select

    fitted = combo.id in ("wuthering.tacet.l1", "wuthering.keto.l1")
    if (
        profile.game != "wuthering"
        or not valid_client_version(vision.version)
        or (not fitted and vision.version != combo.battle.version)
        or (fitted and combo != demonstrated(combo.battle))
        or (
            not fitted
            and (
                combo.id
                not in ("wuthering.ash.vi.v1", "wuthering.ash.vi.main", "wuthering.ash.vi.main.400")
                or combo is not select(combo.battle)
            )
        )
    ):
        raise LaunchError("NO_PLAN", "需外部校准连招")
    bound = not fitted
    if tacet_mode is not None and tacet_mode not in MODES:
        raise ValueError("unrecognized tacet mode")
    latest = None

    def observe(f):
        nonlocal latest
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
        state = combat_view(vision, f.pixels)
        if chase and bound and combo.battle == HUMAN["tacet"]:
            state = obscured_fight(vision, f.pixels, state)
        latest = (f.captured_ns, state)
        return state

    start = time.monotonic()
    gate = retries = 0
    hybrid = tacet_mode in ("hybrid", "macro")
    chase = hybrid or tacet_mode in ("chase", "lock")
    locking = (hybrid or tacet_mode == "lock") and middle_bound(profile)
    lock_count = lock_until = 0
    targets = TargetTrackingController("wuthering", middle_bound=locking)
    adaptive = tacet_mode == "adaptive" or chase
    party = None
    fitted_combo = combo
    if fitted or tacet_mode == "macro":
        source = demonstrated(HUMAN["tacet"]) if tacet_mode == "macro" else combo
        if source is None:
            raise LaunchError("NO_PLAN", "队伍没有可用的连续战斗宏")
        style = (
            "macro"
            if tacet_mode == "macro"
            else "adaptive"
            if adaptive
            else "flurry"
            if tacet_mode in ("track", "relay")
            else "cadence"
            if tacet_mode
            else "raw"
        )
        try:
            runtime = replace(combo.battle, version=vision.version)
            party = bind_combat(source, runtime, style=style, as_party=tacet_mode == "macro")
        except (ValueError, KeyError) as exc:
            raise LaunchError("NO_PLAN", "角色或连招段不匹配") from exc
        fitted_combo = party.combo
    rotation = Rotation(fitted_combo, relay=tacet_mode == "relay", adaptive=adaptive, party=party)
    next_step = 0
    redirected = None
    previous_action = None
    last = None
    epoch = start
    watch = supervisor.window("C4.fight") if supervisor else None
    budget = min(100, limit)
    check_defeat = start + 2
    stalls = 0

    def reset_pair(exc):
        nonlocal stalls, last, gate, epoch
        if exc.code != "FRAME_TIMEOUT" or stalls >= 3 or stream.error is not None:
            raise exc
        stalls += 1
        last = None
        gate = max(gate, time.perf_counter_ns())
        epoch = time.monotonic()
        if supervisor:
            supervisor.record("C4.fight", "FRAME_TIMEOUT", "await_fresh_pair")
            supervisor.context["combat_stalls"] = stalls
            supervisor.changed()

    with (
        InputController(profile, allow_elevation=True) as ctrl,
        LatestStream(profile, observe, capture_timeout=10) as stream,
    ):
        if watch:
            watch.enable(ctrl)
        read_end = None
        while True:
            if guard:
                guard()
            now = time.monotonic()
            if now - start >= budget:
                if combo.battle != HUMAN["tacet"]:
                    break
                # Read-only tail for a finishing attack. Never dispatch once
                # the budget expires, even when the victory overlay is late.
                if read_end is None:
                    read_end = now + 3
                    last = None
                if now >= read_end:
                    break
            try:
                f, state = (
                    stream.take(gate)
                    if read_end is None
                    else stream.take(gate, timeout=read_end - now)
                )
            except LaunchError as exc:
                if read_end is not None and exc.code == "FRAME_TIMEOUT":
                    break
                reset_pair(exc)
                continue
            if watch and not watch.admit(f):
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
                trace.append("result", scene=scene, after_limit=read_end is not None)
                if supervisor:
                    supervisor.confirm(f, scene, "C4.fight")
                if progress:
                    progress.segment(trace, scene)
                    progress.frame(last[0])
                    progress.frame(f)
                    progress.pair(scene)
                return True
            last = f, state
            if read_end is not None or time.monotonic() - start >= budget:
                continue
            if not scene and time.monotonic() - epoch >= 2 and time.monotonic() >= check_defeat:
                check_defeat = time.monotonic() + 2
                from visual_processing.games.wuthering_menu import revive_prompt

                if revive_prompt(f.pixels):
                    trace = Trace(
                        folder / "revive", profile.game, source="local", version=vision.version
                    )
                    trace.record(f)
                    trace.append("revive_required", node="C4.leave", frame_id=f.frame_id)
                    if progress:
                        progress.segment(trace, "REVIVE_PROMPT")
                        progress.frame(f)
                    if supervisor:
                        from apps.incidents import begin

                        begin(
                            supervisor.incidents,
                            "C4.leave",
                            f,
                            "REVIVE_PROMPT",
                            "revive",
                            "party_down",
                            action="退本复苏，核实全队后重打原副本",
                        )
                        supervisor.changed()
                    raise LaunchError("REVIVE_REQUIRED", "停止战斗，退本复苏后重新入场")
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
                if watch and not watch.attempted:
                    watch.enable(ctrl, trace=trace)
                accepted = watch and watch.ask(
                    f,
                    "timeout",
                    scene=scene or "UNKNOWN",
                    expected={"CLEAR", "FIGHT", "REVIVE_PROMPT"},
                    detail="看到选择复苏物品时用 rejoin + REVIVE_PROMPT，转退本恢复。勿使用道具。",
                    targets={"recover": {"CLEAR", "FIGHT"}},
                    level="L1 / combat",
                    trace=trace,
                )
                if accepted and watch.gate.result.get("scene") == "REVIVE_PROMPT":
                    # Discard the old proposal. The recovery loop checks a fresh pair.
                    from apps.incidents import begin

                    begin(
                        supervisor.incidents,
                        "C4.leave",
                        f,
                        "REVIVE_PROMPT",
                        "revive",
                        "party_down",
                        action="外部识别倒地，重新核实退本复苏",
                    )
                    supervisor.changed()
                    raise LaunchError("REVIVE_REQUIRED", "外部识别复苏界面，退本复苏")
                if accepted:
                    gate = time.perf_counter_ns()
                    epoch = time.monotonic()
                    last = None
                    continue
                if watch:
                    watch.unresolved()
                raise LaunchError("CHECK_COMBAT", "未确认战斗或通关")
            move = rotation.propose(state, f.captured_ns, f.pixels if adaptive else None)
            if not move:
                continue
            op = move.operation
            aim = arrow = lock_reason = marker = None
            target = None
            if hybrid and scene == "FIGHT":
                # Speculative preparation only. Authorize with new exposures
                # below, including when a pointer appears during warm-up.
                eligible = move.reason == "combo" and op not in Rotation.SWAPS
                sight = read_target("wuthering", f.pixels) if eligible else None
                if eligible:
                    target = targets.plan(sight, sight, f.captured_ns, planned=op)
                    marker, arrow, aim = target.marker, target.pointer, target.bar
                    lock_reason = target.reason if target.phase == "LOCK" else None
                    op = target.operation or op
            elif not hybrid:
                # Retain the historical comparison modes for replay.
                if (
                    chase
                    and scene == "FIGHT"
                    and f.captured_ns >= next_step
                    and move.reason == "combo"
                    and op not in Rotation.SWAPS
                ):
                    arrow = pursuit(f.pixels)
                if (
                    locking
                    and not lock_count
                    and f.captured_ns >= lock_until
                    and not bound
                    and scene == "FIGHT"
                ):
                    op, lock_reason, arrow = "wu_lock", "acquire", None
                elif arrow:
                    op = approach(arrow)
                    if locking and lock_count < 2 and f.captured_ns >= lock_until:
                        op, lock_reason = "wu_lock", "reacquire"
                elif (
                    op in ("wu_flurry", "wu_series", "wu_link", "wu_pair")
                    and f.captured_ns >= next_step
                ):
                    aim = enemy_bar(f.pixels)
                    op = bearing(aim)
                    if op == "wu_flurry":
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
                    try:
                        new, current = stream.take(last[0].captured_ns)
                    except LaunchError as exc:
                        reset_pair(exc)
                        break  # Disarm the warmed gesture without sending it.
                    if (
                        current != state
                        or rotation.propose(
                            current, new.captured_ns, new.pixels if adaptive else None
                        )
                        != move
                        or (
                            adaptive
                            and rotation.propose(state, last[0].captured_ns, last[0].pixels) != move
                        )
                    ):
                        last = (new, current) if current[0] == "CLEAR" else None
                        break
                    if (
                        not 0 < new.captured_ns - last[0].captured_ns <= 220_000_000
                        or time.perf_counter_ns() - min(new.received_ns, new.captured_ns)
                        > 120_000_000
                    ):
                        last = new, current
                        continue
                    if target is not None:
                        verified = targets.paired(
                            (last[0], new), scene=scene, planned=move.operation
                        )
                        if (
                            verified.phase == "STOP"
                            or target.operation != verified.operation
                            or (arrow and not same_target(arrow, verified.pointer))
                            or (target.phase == "APPROACH" and not agrees(aim, verified.bar))
                        ):
                            # Disarm, never reinterpret the already prepared
                            # gesture. Recheck any new arrow on the next pair.
                            if verified.pointer:
                                redirected = (new.frame_id, verified.pointer)
                            last = None
                            break
                        target = verified
                        marker, arrow, aim = target.marker, target.pointer, target.bar
                        lock_reason = target.reason if target.phase == "LOCK" else None
                    elif arrow:
                        if not same_target(arrow, confirmed_pointer(last[0].pixels, new.pixels)):
                            next_step = new.captured_ns + 450_000_000
                            last = None
                            break
                    elif op != move.operation and not lock_reason:
                        # A stale or displaced bar cancels movement. Keep the
                        # same combo cursor and prefer stationary fire next.
                        if not (
                            agrees(aim, enemy_bar(last[0].pixels))
                            and agrees(aim, enemy_bar(new.pixels))
                        ):
                            next_step = new.captured_ns + 850_000_000
                            last = None
                            break
                    if not bound:
                        if (
                            fitted_rotation(vision, [last[0].pixels, new.pixels], combo.battle)
                            != combo
                        ):
                            break
                        bound = True
                    # These are the actual two frames authorizing this gesture.
                    # The outer loop usually clears its last frame after each input.
                    hp = zero_health(getattr(new, "pixels", None)) if scene == "FIGHT" else None
                    if hp:
                        if hp != zero_health(last[0].pixels):
                            last = new, current
                            continue
                        trace = Trace(
                            folder / "down", profile.game, source="local", version=vision.version
                        )
                        trace.record(last[0])
                        trace.record(new)
                        trace.append(
                            "party_down", node="C4.leave", slot=slot, hp=hp, frame_id=new.frame_id
                        )
                        if progress:
                            progress.segment(trace, "PARTY_DOWN")
                            progress.frame(last[0])
                            progress.frame(new)
                        if supervisor:
                            from apps.incidents import begin

                            begin(
                                supervisor.incidents,
                                "C4.leave",
                                new,
                                "PARTY_DOWN",
                                "revive",
                                "party_down",
                                action="战斗中双帧零血，停止连招并退本复苏",
                            )
                            supervisor.changed()
                        raise LaunchError("REVIVE_REQUIRED", "角色倒地，退本复苏")
                    if time.perf_counter_ns() - new.captured_ns > 120_000_000:
                        last = new, current
                        continue
                    if guard:
                        guard()
                    elapsed = time.monotonic() - start
                    if elapsed >= budget:
                        break
                    cmd = Command.for_frame(new, op)
                    sent_move = (
                        Move(move.step, op, 0.16, "pursue")
                        if arrow and move.operation != "wu_flurry"
                        else move
                    )
                    if target and target.operation and not lock_reason:
                        # An on-screen bearing flurry already delivers the
                        # basic attacks. A search/probe never consumes a skill.
                        reason = "combo" if target.reason == "bearing" else "pursue"
                        sent_move = Move(
                            move.step, op, move.delay if reason == "combo" else 0.16, reason
                        )
                    if lock_reason:
                        sent_move = Move(move.step, op, 0.23, lock_reason)
                    receipt = None
                    error_code = "input_not_confirmed"
                    try:
                        if op in WU_PREPARED:

                            def sustain():
                                if guard:
                                    guard()
                                return may_hold(latest, time.perf_counter_ns(), slot)

                            receipt = warm.perform(new, cmd, sustain=sustain)
                        else:
                            receipt = warm.perform(new, cmd)
                    except LaunchError as exc:
                        error_code = exc.code
                        if exc.code != "STALE_FRAME" or retries >= 5:
                            raise
                        if lock_reason:
                            # Even a failed optional acquisition must yield to
                            # the planned attack, not monopolize the opener.
                            lock_until = time.perf_counter_ns() + 8_000_000_000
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
                            tracking=target.log() if target else None,
                            target_bar=aim,
                            taps=getattr(warm, "tap_count", None) if tacet_mode else None,
                            policy=tacet_mode,
                            rotation=fitted_combo.id,
                            party=rotation.observe_party((last[0], new), current, move.step),
                            pressed_ns=warm.sent_ns if tacet_mode else None,
                            pointer=arrow,
                            marker=marker,
                            planned=move.operation,
                            redirected=redirected,
                            prepared_from_ns=f.captured_ns,
                            cooldown_s=sent_move.delay,
                            node="C4.echo" if scene == "ECHO" else "C4.fight",
                            scene=scene,
                            step=move.step,
                            cursor=rotation.cursor,
                            combo=combo.id,
                            reason=sent_move.reason,
                            rejoined=move.reason == "rejoin",
                            swap=asdict(rotation.swap) if rotation.swap else None,
                        )
                        if receipt:
                            t.append("receipt", **asdict(receipt))
                            # Reuse the validated pair after dispatch. Extra vision
                            # work before input could invalidate a short-lived frame.
                            if budget == 100 and scene == "FIGHT":
                                extra = tacet_extension(
                                    vision, combo.battle, last[0], new, elapsed, limit
                                )
                                if extra:
                                    budget = extra
                                    t.append(
                                        "combat_extension",
                                        node="C4.fight",
                                        elapsed_s=round(elapsed, 2),
                                        frame_id=new.frame_id,
                                        limit_s=budget,
                                    )
                                    if supervisor:
                                        supervisor.record(
                                            "C4.fight", "FIGHT", "extend_active_tacet"
                                        )
                        else:
                            t.append("error", code=error_code)
                        if progress:
                            progress.segment(t, "FIGHT")
                            progress.frame(last[0])
                            progress.frame(new)
                            progress.pair("FIGHT")
                    if receipt:
                        if target and receipt.state == "SENT":
                            targets.sent(target, receipt.completed_ns)
                        redirected = None
                        if lock_reason:
                            lock_count += 1
                            lock_until = receipt.completed_ns + 8_000_000_000
                            next_step = receipt.completed_ns + 350_000_000
                        elif op != move.operation:
                            next_step = receipt.completed_ns + 1_000_000_000
                        print(slot, op, sent_move.step, sent_move.reason, flush=True)
                        previous_action = receipt, new
                        gate = (
                            next_gate(sent_move, warm.sent_ns, receipt.completed_ns)
                            if tacet_mode and warm.sent_ns
                            else receipt.completed_ns + int(min(move.delay, 0.55) * 1e9)
                        )
                        rotation.sent(sent_move, slot, receipt.completed_ns)
                        epoch = time.monotonic()
                        retries = 0
                        last = None
                    break
        if read_end is not None and last:
            trace = Trace(folder / "limit", profile.game, source="local", version=vision.version)
            trace.record(last[0])
            trace.append("combat_limit", node="C4.fight", scene=last[1][0], limit_s=budget)
    return False
