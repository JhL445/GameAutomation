"""Pure resource controller. All returns describe replay intents, never key events."""

from dataclasses import replace

from apps.combo_library import resource_combo


class Reflex:
    def __init__(self, *, e_limit=6.6, heavy_seconds=1.75):
        base = resource_combo("silverpalace", "heat_swords")
        if not 1 <= e_limit <= base.e_limit or not 1.35 <= heavy_seconds <= 2.05:
            raise ValueError("unsafe rehearsal timing")
        self.routine = replace(base, e_limit=e_limit, heavy_seconds=heavy_seconds)
        self.started = None
        self.since = 0.0
        self.hold = None
        self.phase = "approach"
        self.casts = 0
        self.last_q = -100.0
        self.last_tap = -100.0
        self.heavy_armed = True
        self.refilled = True
        self.ult = False
        self.last_hud = None
        self.glow = 0
        self.full_since = None
        self.q_attempts = 0

    def release(self):
        old, self.hold = self.hold, None
        return "release_" + old if old else "observe"

    def _start(self, key, t):
        self.since, self.hold = t, key
        return "hold_" + key

    def step(self, t, f):
        if self.started is None:
            self.started = t
        if f.get("kit") != "heat_swords":
            self.glow = 0
            self.full_since = None
            if self.hold and (t - self.last_hud > 0.55 or t - self.since >= self.limit):
                return self.release()
            return "locate_hud"
        if self.last_hud is not None and t - self.last_hud > 0.8 and self.hold:
            self.last_hud = t
            return self.release()
        self.last_hud = t
        heat = f["heat"]
        heavy = f["heavy"]
        if not heavy:
            self.heavy_armed = True
        if f["ultimate"] != self.ult:
            self.glow = 0
            self.q_attempts = 0
            self.ult = f["ultimate"]
            self.phase = "burst" if self.ult else "normal"
            self.refilled = True
            self.casts = 0
            self.heavy_armed = True
            if self.hold:
                return self.release()
        self.glow = self.glow + 1 if heavy else 0
        if self.ult or self.hold or heat < self.routine.full:
            self.full_since = None
        elif self.full_since is None:
            self.full_since = t
        if self.hold == "left":
            if t - self.since >= self.limit:
                self.heavy_armed = False
                return self.release()
            return "sustain_left"
        if self.hold == "e":
            if t - self.since >= self.limit or heat <= self.routine.empty or heavy:
                self.casts += 1
                self.refilled = False
                self.phase = "build"
                return self.release()
            return "sustain_e"
        if self.phase == "approach":
            if t - self.started < 1.0:
                return "approach_target"
            self.phase = "normal"
        if self.ult:
            # In burst the heat strip stays bright; use the heavy prompt,
            # not a full heat bar, as evidence the sword resource is ready.
            if self.glow >= 2 and self.heavy_armed:
                self.heavy_armed = False
                return self._start("left", t)
        else:
            if heat < 0.55:
                self.refilled = True
            if self.casts >= 2 and self.q_attempts < 2 and f["q_ready"] and t - self.last_q > 2:
                self.q_attempts += 1
                self.last_q = t
                return "tap_q"
            if t - self.last_q < 1:
                return "verify_q"
            if heavy and self.heavy_armed:
                self.heavy_armed = False
                return self._start("left", t)
            # Let the refill animation settle. A single bright flash is not full heat.
            if self.refilled and self.full_since is not None and t - self.full_since >= 0.75:
                self.phase = "drain"
                return self._start("e", t)
        if t - self.last_tap >= self.routine.tap_interval:
            self.last_tap = t
            return "tap_left"
        return "track_target"

    @property
    def limit(self):
        return self.routine.e_limit if self.hold == "e" else self.routine.heavy_seconds


def seek(scene, facts):
    if scene == "PICKUP":
        return "interact_reward"
    x = facts.get("marker_x")
    if x is None:
        return "scan_reward"
    if abs(x - 960) <= 130:
        return "approach_reward"
    return "turn_right" if x > 960 else "turn_left"
