"""A reusable gallery opener. One fixed attack burst per fresh combat decision."""

import time
from contextlib import ExitStack
from dataclasses import dataclass

from ext_intf import LaunchError
from ext_intf.frame_capture import _geometry, _identity
from ext_intf.reflex import PreparedGesture
from visual_processing.games.nte_canhong import cue

SPECIAL = ("chaos", "extinction")
ATTACKS = ("nte_chain", "nte_extend")
# L1's first E followed 13 clicks in 2.05 s. A live glyph takes priority
# over this budget, since the game counts attack stages rather than clicks.
OPENING_TAPS = 13


@dataclass
class Opener:
    """Replay rhythm, not key spam. A sent E never counts as a confirmed hit."""

    first: int = 0
    second: int = 0
    skill_ns: int = 0
    finished: bool = False
    opening_taps: int = 0

    def propose(self, icon, now):
        if self.finished:
            return None
        if not self.skill_ns:
            if icon in SPECIAL:
                return "field_skill"
            if (
                icon != "blade"
                or self.first >= 5
                or (self.first >= 2 and self.opening_taps >= OPENING_TAPS)
            ):
                return None
            # Count committed taps, not the requested length. A pulse can end
            # on a late camera frame well before the 13th mouse press.
            return "nte_chain" if self.opening_taps < 9 else "nte_extend"
        # Only use the follow-up when the second glyph actually appears.
        if icon == "extinction":
            return "field_skill"
        if icon == "blade" or now - self.skill_ns > 5_700_000_000 or self.second >= 4:
            return None
        return "nte_chain" if self.second < 2 else "nte_extend"

    def sent(self, operation, icon, receipt, taps=None):
        if receipt is None or receipt.state != "SENT" or receipt.action != operation:
            raise LaunchError("COMBO_RECEIPT", "残虹动作回执未确认")
        if operation == "field_skill":
            self.finished = icon == "extinction"
            self.skill_ns = receipt.completed_ns
        elif self.skill_ns:
            self.second += 1
        else:
            self.first += 1
            self.opening_taps += (
                taps if taps is not None else (OPENING_TAPS if operation == "nte_chain" else 4)
            )


def authorized(state):
    from version_manager.nte import gallery_compatible

    return not state.get("pending") and (
        state.get("mode") == "practice"
        or (
            state.get("mode") == "production"
            and state.get("gallery_step") == "arena"
            and gallery_compatible(state.get("package"))
        )
    )


def segment(combo):
    return enabled_segment(combo, {"mode": "practice"})


def enabled_segment(combo, state):
    """Compatibility query. Use the same character dispatch as the daily."""
    from apps.party import TeamPlan

    from .characters import CHARACTERS, Canhong

    try:
        party = TeamPlan.from_demo(combo, CHARACTERS).bind(combo.battle)
    except (ValueError, KeyError):
        return None
    special, swap = party.opening(state)
    return swap if isinstance(special, Canhong) else None


class Burst:
    """Keep the normal input receipt and trace, stop the current burst on loss of combat."""

    def __init__(self, session, warm, slot=2):
        self.s, self.warm, self.slot = session, warm, slot
        self.last = self.stop = None
        self.samples = self.span_ns = self.max_gap_ns = 0
        self.rechecks = 0

    def sustain(self):
        s = self.s
        s.guard()
        if self.last is None:
            self.last = s.last  # The first pulse is backed by the just-verified action pair.
            return True
        # A flash can obscure a badge for one frame. Do not renew the input
        # heartbeat until a new sample confirms combat and the same character.
        if self._sample() == "uncertain":
            self.rechecks += 1
            s.guard()
            self._sample()
        return self.stop is None

    def _sample(self):
        s = self.s
        f = s.camera.read()
        if (
            not f.input_ready
            or f.origin != "WGC"
            or not f.window.is_foreground
            or f.session_id != self.last.session_id
            or f.frame_id <= self.last.frame_id
            or f.captured_ns <= self.last.captured_ns
            or _identity(f.window) != _identity(s.last.window)
            or _geometry(f.window) != _geometry(s.last.window)
            or f.window.display_key != s.last.window.display_key
        ):
            self.stop = "target_changed"
            return
        if self.samples:
            gap = f.captured_ns - self.last.captured_ns
            self.span_ns += gap
            self.max_gap_ns = max(self.max_gap_ns, gap)
        self.samples += 1
        self.last = f
        self.stop = None
        scene = s.vision.read(f.pixels)
        if time.perf_counter_ns() - f.captured_ns >= 150_000_000:
            self.stop = "stale"
        elif scene != "FIGHT":
            self.stop = "scene"
            if scene == "UNKNOWN":
                return "uncertain"
        elif not s.vision.active_slot(f.pixels, self.slot):
            self.stop = "slot"
            if not any(s.vision.active_slot(f.pixels, n) for n in range(1, 5) if n != self.slot):
                return "uncertain"
        elif cue(f.pixels) in SPECIAL:
            self.stop = "skill_window"

    def perform(self, frame, command):
        return self.warm.perform(frame, command, sustain=self.sustain)


def last_window(s, policy, active_pair, deadline, slot=2):
    """An animation can reveal E just after the final tap. Keep E armed until the switch."""
    end = min(deadline, time.monotonic() + 1.18)
    scene = "FIGHT"
    for _ in range(6):
        frame = s.pair[-1]
        if (
            policy.finished
            or time.monotonic() >= end
            or policy.propose(cue(frame.pixels), frame.captured_ns) is not None
            or (policy.skill_ns and frame.captured_ns - policy.skill_ns > 6_350_000_000)
        ):
            break
        scene = s.observe(2)
        if scene != "FIGHT" or active_pair(s.vision, s.pair) not in (None, slot):
            break
    return scene


def sample_effect(s, trace, pressed_ns):
    """One visual-only sample during warmup. Never use it to authorize input."""
    from visual_processing.demonstration import Trace
    from visual_processing.games.nte_canhong import CHAOS_EFFECT_MIN, chaos_effect_score

    before = s.pair[-1]
    try:
        f = s.camera.read(timeout=0.25)
    except LaunchError as exc:
        if exc.code in ("FRAME_TIMEOUT", "STALE_FRAME"):
            return
        raise
    if (
        f.origin != "WGC"
        or not f.input_ready
        or not f.window.is_foreground
        or f.session_id != before.session_id
        or f.frame_id <= before.frame_id
        or f.captured_ns <= before.captured_ns
        or _identity(f.window) != _identity(before.window)
        or _geometry(f.window) != _geometry(before.window)
        or f.window.display_key != before.window.display_key
        or not 600_000_000 <= f.captured_ns - pressed_ns <= 1_100_000_000
    ):
        return
    # Keep the action's original before/after pair and last result unchanged.
    try:
        clip = Trace(
            trace.directory / "effect", "nte", source="local", version=s.state.get("package")
        )
        clip.record(f)
        score = chaos_effect_score(f.pixels)
        clip.append(
            "effect_sample",
            icon="chaos",
            pressed_ns=pressed_ns,
            frame_id=f.frame_id,
            score=score,
            status="observed" if score is not None and score >= CHAOS_EFFECT_MIN else "unverified",
        )
    except (OSError, LaunchError) as exc:
        s.state["effect_trace_error"] = getattr(exc, "code", type(exc).__name__)


def run(s, active_pair, deadline, *, targets=None, opening=None, slot=2):
    """Called after the approach and a verified Canhong slot. A fresh pair owns every send."""
    policy = Opener()
    refreshed = False
    effect = None
    for _ in range(12):
        if time.monotonic() >= deadline or active_pair(s.vision, s.pair) != slot:
            break
        frame = s.pair[-1]
        op = policy.propose(cue(frame.pixels), frame.captured_ns)
        if not op:
            break
        with ExitStack() as stack:
            # Prepare E alongside the attacks. It may only fire on a new pair
            # after the mouse is released, never on the earlier pulse itself.
            prepared = {}
            for action in dict.fromkeys((op, "field_skill")):
                warm = PreparedGesture(s.controller, frame, action)
                stack.callback(warm.close)
                prepared[action] = warm
            until = min(deadline, time.monotonic() + 4)
            while not all(w.ready for w in prepared.values()):
                s.guard()
                if time.monotonic() >= until:
                    return "FIGHT"
                if effect and time.perf_counter_ns() - effect[1] >= 690_000_000:
                    # Human trace shows 乱 around +770 ms, between the normal
                    # receipt and next attack. Never wait for an animation.
                    if time.perf_counter_ns() - effect[1] < 930_000_000:
                        sample_effect(s, *effect)
                    effect = None
                time.sleep(0.005)
            effect = None
            scene = s.observe(8)
            for _ in range(2):
                if scene != "FIGHT" or policy.finished:
                    return scene
                if active_pair(s.vision, s.pair) is None:
                    scene = s.observe(2)
                if (
                    scene != "FIGHT"
                    or time.monotonic() >= deadline
                    or active_pair(s.vision, s.pair) != slot
                ):
                    return scene
                frame = s.pair[-1]
                icon = cue(frame.pixels)
                op = policy.propose(icon, frame.captured_ns)
                if op not in prepared:
                    break
                if opening is not None:
                    # Prewarming can outlast the enemy group in front of us.
                    # Never launch the opener on the pre-warm sighting alone.
                    opening = targets.paired(s.pair, scene=scene, planned=op)
                    if opening.phase == "STOP" or opening.operation:
                        return scene  # caller retains the cursor and resamples
                warm = prepared.pop(op)
                s.state["combat_step"] = {
                    "index": 0,
                    "slot": slot,
                    "reason": "canhong",
                    "frame": frame.frame_id,
                    "icon": icon,
                    "phase": "follow" if policy.skill_ns else "open",
                }
                if opening is not None:
                    s.state["combat_step"]["tracking"] = opening.log()
                if getattr(s, "party_state", None) is not None:
                    s.state["combat_step"].update(s.party_state.step(0))
                burst = Burst(s, warm, slot) if op in ATTACKS else None
                try:
                    s.submit(op, op, chain=burst or warm)
                except LaunchError as exc:
                    if (
                        exc.code != "STALE_FRAME"
                        or refreshed
                        or s.state.get("pending")
                        or s.receipt is not None
                        or warm.sent_ns is not None
                    ):
                        raise
                    # No command was dispatched. Keep the attack count and
                    # resample before deciding whether to attack or press E.
                    refreshed = True
                    scene = s.observe(8)
                    if scene != "FIGHT":
                        return scene
                    break
                taps = warm.tap_count if burst and type(warm.tap_count) is int else None
                policy.sent(op, icon, s.receipt, taps)
                if opening is not None:
                    targets.sent(opening, s.receipt.completed_ns)
                    opening = None
                if s.trace:
                    if op == "field_skill" and icon == "chaos" and warm.sent_ns:
                        effect = s.trace, warm.sent_ns
                    s.trace.append(
                        "canhong",
                        icon=icon,
                        operation=op,
                        taps=warm.tap_count,
                        pressed_ns=warm.sent_ns,
                        stop=burst.stop if burst else None,
                        last_checked=burst.last.frame_id if burst and burst.last else None,
                        opening_taps=policy.opening_taps,
                        refreshed=refreshed,
                        rechecks=burst.rechecks if burst else 0,
                        samples=burst.samples if burst else 0,
                        span_ns=burst.span_ns if burst else 0,
                        max_gap_ns=burst.max_gap_ns if burst else 0,
                    )
                scene = s.observe(8)
                if scene != "FIGHT" or policy.finished:
                    return scene
                if burst and "field_skill" in prepared:
                    scene = last_window(s, policy, active_pair, deadline, slot)
                    if scene != "FIGHT":
                        return scene
                if op == "field_skill":
                    # Successful casts briefly dim several portraits at once.
                    # Reacquire once, never recast just because the slot faded.
                    if active_pair(s.vision, s.pair) is None:
                        scene = s.observe(2)
                        if scene != "FIGHT":
                            return scene
                    break
    return "FIGHT"
