"""Interruptible input segments fitted to the two Steel IV training intervals."""

from contextlib import closing
from dataclasses import replace
from itertools import groupby
import time

from apps.combo_library import HUMAN
from apps.field_routine import Review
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


class SteelBurst:
    """One native gesture. Keep the WGC stream on the thread that owns it."""

    def __init__(self, session, camera, warm, slot):
        self.session, self.camera, self.warm, self.slot = session, camera, warm, slot
        self.last = self.stop = None
        self.samples = self.max_gap_ns = 0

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
        return self.stop is None

    def perform(self, frame, command):
        self.basis = frame
        return self.warm.perform(frame, command, sustain=self.sustain)


def send_segment(s, cam, ctrl, trace, basis, pending, slot, intent):
    """A warm-up never authorizes the attack. Check a new pair before DOWN."""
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
        for f in pair:
            trace.record(f)
        if not all(valid_frame(s.model, f, slot) for f in pair):
            trace.append("reobserve", reason="scene_or_slot", slot=slot, operation=op)
            return None
        if time.perf_counter_ns() - pair[-1].captured_ns >= 140_000_000:
            trace.append("reobserve", reason="stale", slot=slot, operation=op)
            return None
        burst = SteelBurst(s, cam, warm, slot)
        s.guard()
        receipt = trace.send(burst, Command.for_frame(pair[-1], op), intent)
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
        )
        if burst.stop == "scene_or_slot" and burst.samples:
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
