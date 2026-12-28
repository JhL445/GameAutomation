"""Interruptible input segments fitted to the two Steel IV training intervals."""

from contextlib import closing
from dataclasses import replace
from itertools import groupby
import time

from apps.combo_library import HUMAN
from apps.field_routine import Review
from ext_intf import LaunchError
from ext_intf.control import Command, PULSED
from ext_intf.frame_capture import _geometry, _identity
from ext_intf.reflex import PreparedGesture


def cadence(combo):
    """Expand only the verified team's clipped taps and doubled heavy."""
    if combo.id != "genshin.steel.l1" or combo.battle != HUMAN["steel"]:
        raise ValueError("unsupported steel rotation")
    rows = []
    for (scene, slot, op), group in groupby(combo.steps, key=lambda row: row[:3]):
        steps = list(group)
        if op == "field_attack":
            # L1 1066..1124 and 1186..1246. Both slot 2 chains have eight
            # presses. Slots 1 and 4 use the longer of the two short variants.
            op = {1: "gi_triple", 2: "gi_series", 4: "gi_pair", 3: "gi_pair"}[slot]
            rows.append((scene, slot, op, 0.08))
        elif op == "field_heavy":
            if slot != 1 or len(steps) != 2 or not rows or rows[-1][2] != "field_burst":
                raise ValueError("unexpected steel hold")
            rows.append((scene, slot, "gi_charge", 0.10))
        else:
            rows.extend(steps)
    if [(slot, op) for _, slot, op, _ in rows] != [
        (1, "field_skill"),
        (1, "gi_triple"),
        (1, "field_2"),
        (2, "field_skill"),
        (2, "gi_series"),
        (2, "field_4"),
        (4, "field_skill"),
        (4, "gi_pair"),
        (4, "field_3"),
        (3, "field_skill"),
        (3, "gi_pair"),
        (3, "field_1"),
        (1, "field_burst"),
        (1, "gi_charge"),
        (1, "field_skill"),
    ]:
        raise ValueError("steel training sequence changed")
    return replace(combo, steps=tuple(rows))


def valid_frame(model, frame, slot):
    from apps.genshin.live_daily import combat_scene

    return combat_scene(model, (frame,)) == "FIGHT" and model.slot(frame.pixels) == slot


def unsafe_hold(im, op):
    from visual_processing.games.genshin_domain import health_ink

    if getattr(im, "shape", ())[:2] != (1080, 1920):
        return False
    green = health_ink(im)
    # A missing active bar can mean red HP or a hidden HUD. Shorten the
    # gesture in either case, but never use that alone to switch or heal.
    return green is None or green < (0.59 if op == "gi_charge" else 0.41)


class SteelBurst:
    """One native gesture. Keep the WGC stream on the thread that owns it."""

    def __init__(self, session, camera, warm, slot):
        self.session, self.camera, self.warm, self.slot = session, camera, warm, slot
        self.last = self.stop = None
        self.samples = self.max_gap_ns = self.danger = 0
        self.impact = None
        self.prev = self.earlier = None
        self.sample_ns = 0

    def sustain(self):
        self.session.guard()
        if self.last is None:
            self.last = self.basis
            return True
        f = self.camera.read()
        if (
            not f.input_ready
            or f.origin != "WGC"
            or not f.window.is_foreground
            or f.session_id != self.last.session_id
            or f.frame_id <= self.last.frame_id
            or f.captured_ns <= self.last.captured_ns
            or _identity(f.window) != _identity(self.basis.window)
            or _geometry(f.window) != _geometry(self.basis.window)
            or f.window.display_key != self.basis.window.display_key
        ):
            self.stop = "target_changed"
            return False
        self.samples += 1
        self.max_gap_ns = max(self.max_gap_ns, f.captured_ns - self.last.captured_ns)
        self.last = f
        if not valid_frame(self.session.model, f, self.slot):
            self.stop = "scene_or_slot"
        elif not 0 <= time.perf_counter_ns() - f.captured_ns < 150_000_000:
            self.stop = "stale"
        if not self.stop:
            self.danger = self.danger + 1 if unsafe_hold(f.pixels, self.warm.action) else 0
            if self.danger >= 2:
                self.stop = "hp_guard"
        if not self.stop and self.impact is None and f.captured_ns - self.sample_ns > 115_000_000:
            # A hit can be shorter than a macro. Sample only sparse gauge
            # summaries from the live feed, never encode while holding.
            from visual_processing.games.combat_targets import observe
            from .pursuit import Strike, assess

            current = observe("genshin", f.pixels)
            if self.earlier and self.prev:
                result = assess(self.earlier, (self.prev, current), f.captured_ns)
                if result and result["result"] == "hp_drop":
                    self.impact = dict(result, observed_frame=f.frame_id)
            if self.prev:
                self.earlier = Strike(
                    self.sample_id, self.sample_ns, self.warm.action, self.prev.enemies
                )
            self.prev, self.sample_ns, self.sample_id = current, f.captured_ns, f.frame_id
        if (
            not self.stop
            and self.warm.action == "gi_charge"
            and self.impact is None
            and f.captured_ns - self.basis.captured_ns >= 1_600_000_000
        ):
            # No evidence of contact. Release at the next native heartbeat
            # and let the next fresh pair direct a skill, swap or pursuit.
            self.stop = "charge_recheck"
        return self.stop is None

    def perform(self, frame, command):
        self.basis = frame
        return self.warm.perform(frame, command, sustain=self.sustain)


def send_segment(s, cam, ctrl, trace, basis, pending, slot, intent):
    """A warm-up never authorizes the attack. Check a new pair before DOWN."""
    s.interruption = None
    op = pending.operation
    if op not in PULSED["genshin"] or slot not in (1, 2, 3, 4):
        raise Review("unsupported_steel_segment")
    with closing(PreparedGesture(ctrl, basis, op)) as warm:
        deadline = time.monotonic() + 6
        while not warm.ready:
            s.guard()
            if time.monotonic() >= deadline:
                raise Review("steel_warm_timeout")
            time.sleep(0.005)
        pair = s.pair(cam)
        # JPEG encoding can consume most of the native 150 ms deadline.
        # Keep both WGC frames in memory. Rejections still need their evidence.
        rejection = None
        if not all(valid_frame(s.model, f, slot) for f in pair):
            rejection = "scene_or_slot"
        elif time.perf_counter_ns() - pair[-1].captured_ns >= 140_000_000:
            rejection = "stale"
        if rejection:
            for f in pair:
                trace.record(f)
            trace.append("reobserve", reason=rejection, slot=slot, operation=op)
            return None
        burst = SteelBurst(s, cam, warm, slot)
        s.guard()
        try:
            receipt = trace.send_burst(
                burst, Command.for_frame(pair[-1], op), intent, pair[0], pair[-1], None
            )
        except LaunchError as exc:
            # The deadline may expire between local validation and the first
            # native press. Only reobserve if no press could be in flight.
            if exc.code in ("FOCUS_LOST_AFTER_SEND", "NOT_FOREGROUND", "POINT_BLOCKED"):
                # Code 19 can also mean a held key during Flurry. Do not
                # continue it, or infer either focus loss or a completed combo.
                progress = warm.final_progress()
                if progress is not None and not s.r.get("pending") and s.r.get("node") == "combat":
                    pressed, taps = progress
                    interruptions = s.r.setdefault("attack_interruptions", [])
                    if (
                        len(interruptions) < 2
                        and 0 <= taps <= 8
                        and ((pressed >= pair[-1].captured_ns) or (not taps and warm.unpressed))
                    ):
                        s.interruption = dict(
                            operation=op,
                            code=exc.code,
                            pressed=bool(pressed),
                            taps=taps,
                            stop=burst.stop,
                            frame=pair[-1].frame_id,
                            session=pair[-1].session_id,
                            slot=slot,
                        )
                        interruptions.append(s.interruption)
                        trace.append("interrupted_segment", **s.interruption)
                        s.save()
                        return None
            if exc.code != "STALE_FRAME" or not warm.unpressed:
                raise
            trace.append("reobserve", reason="expired_before_press", slot=slot, operation=op)
            return None
        trace.append(
            "steel_segment",
            slot=slot,
            step=pending.index,
            operation=op,
            taps=warm.tap_count,
            pressed_ns=warm.sent_ns,
            observed=burst.samples,
            stop=burst.stop,
            max_gap_ns=burst.max_gap_ns,
            impact=burst.impact,
        )
        if burst.stop in ("scene_or_slot", "hp_guard") and burst.samples:
            # This sample predates the receipt. Keep it outside the post-input
            # validation stream and encode it only after releasing the button.
            from visual_processing.demonstration import Trace
            from apps.genshin.live_daily import combat_scene

            f = burst.last
            evidence = Trace(
                trace.directory / "interruption", "genshin", source="local", version=s.r["version"]
            )
            evidence.record(f)
            evidence.append(
                "interruption",
                operation=op,
                expected_slot=slot,
                visible_slot=s.model.slot(f.pixels),
                scene=combat_scene(s.model, (f,)),
                basis_frame=pair[-1].frame_id,
                stop_frame=f.frame_id,
                sent_ns=warm.sent_ns,
                completed_ns=receipt.completed_ns,
            )
        return receipt
