"""No-claim field test. Menu and battle stages use disjoint action sets."""

from dataclasses import dataclass

import numpy as np

from .combat import Reflex
from .delegation import STAGES

POINTS = {
    "login": (960, 765),
    "trials": (665, 236),
    "tasks": (366, 236),
    "gear": (384, 614),
    "wolf": (707, 560),
    "inspector": (991, 560),
    "riot": (1275, 560),
    "travel": (1465, 987),
    "enter": (1495, 990),
}
STAGE = STAGES["wolf"]


def clock_gate(image):
    # A bright, upright blue clock after verified travel. Never a reward detector.
    b, g, r = image[138:808, 540:1380, :3].astype(np.int16).transpose(2, 0, 1)
    possible = (b >= 220) & (g >= 175) & (r >= 158) & (b >= r + 14)
    columns = possible.sum(0)
    return int(columns.max()) if possible.sum() > 11000 else 0


def label(image, box):
    from visual_processing.l3_ocr import recognizer

    x, y, r, b = box
    model = recognizer()
    if model is None:
        return ""
    line = model.recognize(image[y:b, x:r, :3], compact=True)
    return "".join(line.text.split()) if (line.score or 0) > 0.82 else ""


def observe(detector, image, phase):
    scene, f, objects = detector.read(image, 1 if phase in ("battle", "seek") else 3)
    if phase == "seek" and scene == "WORLD":
        # A healing toast can mask the glyph. Bloom is weak evidence and only
        # sustains a previously verified, centred close-range track.
        b, g, r = image[220:617, 690:1260, :3].astype(np.int16).transpose(2, 0, 1)
        f["close_glow"] = bool(
            ((b > 234) & (g > 188) & (r > 165) & (b > r)).sum() > 6800
            and ((b > 182) & (b > g + 14) & (b > r + 15) & (g > 120) & (g < r + 15)).sum() > 15000
        )
    if phase == "arrival" and scene in ("ENTRANCE", "WORLD", "UNKNOWN"):
        height = clock_gate(image)
        if height >= 250:
            f["gate"] = height
            scene = "CLOCK"
    if scene == "TRIALS" and phase == "list":
        f["first"] = label(image, (545, 298, 763, 355))
        f["category"] = label(image, (285, 590, 468, 632))
        if f.get("gear"):
            f["alternatives"] = {
                key: name
                for i, (key, name) in enumerate(STAGES.items())
                if i
                and label(image, (545 + i * 284, 298, 745 + i * 284, 355)) == name
                and label(image, (625 + i * 284, 809, 716 + i * 284, 858)) == "前往"
            }
    if scene == "MAP" and phase == "map":
        f["destination"] = label(image, (1410, 36, 1800, 104))
        f["button"] = label(image, (1510, 962, 1730, 1016))
    if scene == "STAGE" and phase == "arrival":
        f["button"] = label(image, (1562, 959, 1777, 1011))
    return scene, f, objects


@dataclass(frozen=True)
class Move:
    name: str
    reason: str


@dataclass
class Beacon:
    """Measure a change of bearing across an acknowledged movement, never an F click."""

    front: tuple | None = None
    forward_at: float | None = None
    rear: tuple | None = None
    corrected: bool = False
    sweep: str | None = None
    settled: float = 0

    def cancel(self):
        self.front = self.forward_at = self.rear = self.sweep = None

    def sent(self, name, t):
        front = self.front
        sweep = self.sweep
        self.cancel()
        if name in ("step", "advance", "backstep"):
            self.settled = t + 0.45
            if name != "backstep" and front and 0 < t - front[0] <= 4:
                self.forward_at = t
                self.front = front
        elif name in ("sweep_left", "sweep_right"):
            self.sweep = sweep

    def observe(self, t, scene, facts):
        """Return a rear correction or leave ordinary front steering in charge."""
        x, y = facts.get("marker_x"), facts.get("marker_y")
        if scene != "SEEK" or x is None or y is None:
            self.rear = None
            if scene not in ("PICKUP", "WORLD", "SEEK"):
                self.cancel()
            return None
        if y < 605:
            self.rear = self.sweep = None
            if abs(x - 960) <= 160 and y < 330:
                # An extra front frame can arrive while the avatar coasts.
                self.front = (t, x, y)
            else:
                self.cancel()
            return None
        previous, self.rear = self.rear, (t, x, y)
        if (
            previous is None
            or not 0 < t - previous[0] <= 1.3
            or abs(x - previous[1]) > 100
            or abs(y - previous[2]) > 60
        ):
            return "wait"
        self.rear = None
        # Only a recent, centred front -> bottom crossing supports a short S.
        # A rear marker on first sight or after turning calls for rotation.
        if (
            not self.corrected
            and self.forward_at is not None
            and 0 < previous[0] - self.forward_at <= 3
            and min(y, previous[2]) >= 750
            and max(abs(x - 960), abs(previous[1] - 960)) <= 230
        ):
            self.corrected = True
            return "backstep"
        if self.sweep is None or abs(x - 960) > 210:
            self.sweep = "sweep_left" if x < 960 else "sweep_right"
        return self.sweep


class Practice:
    """One battle only. No reward gesture exists after crossing the gate."""

    def __init__(self, routine, *, menus_only=False, stage="wolf"):
        if stage not in (*STAGES, "agent"):
            raise ValueError("Unknown stage")
        self.stage = stage
        self.recovered = False
        self.target = None
        self.slow_turns = 0
        self.coarse_at = 115
        self.close_until = 0
        self.blind_steps = 0
        self.patch = None
        self.battled = False
        self.menus_only = menus_only
        self.last_balance = None
        self.footprints = None
        self.tiers = None
        self.combo = Reflex(**routine)
        self.phase = "login"
        self.since = None
        self.last_scene = None
        self.stable = 0
        self.until = 0
        self.before = None
        self.walked = False
        self.entered = False
        self.counts = {}
        self.markers = 0
        self.last_marker = None
        self.seek_actions = 0
        self.verified_prompt = 0
        self.beacon = Beacon()
        self.reason = ""

    def motion_sent(self, name, t):
        if self.phase != "seek":
            return
        self.beacon.sent(name, t)
        self.last_marker = None
        if name in ("step", "advance", "backstep"):
            # Allow the character to coast after key-up. A prompt during this
            # interval brakes navigation but cannot count as a stationary F.
            self.verified_prompt = self.stable = 0
            self.until = max(self.until, self.beacon.settled)

    def change(self, t, phase):
        if phase in ("loading", "battle", "arrival"):
            self.beacon = Beacon()
        self.phase = phase
        self.since = t
        self.stable = 0

    def stop(self, reason):
        self.reason = reason
        return Move("stop", reason)

    def emit(self, t, name, reason, wait=0.65, limit=2):
        if self.menus_only and name not in {"login", "guide", "trials", "tasks"}:
            return self.stop("menus_only")
        if self.entered and name in (*POINTS, "guide", "gate"):
            return self.stop("no_menu_after_entry")
        if name == "gate" and self.phase != "arrival":
            return self.stop("no_interaction_outside_entry")
        if limit:
            self.counts[name] = self.counts.get(name, 0) + 1
            if self.counts[name] > limit:
                return self.stop("retry_limit_" + name)
        self.until = t + wait
        return Move(name, reason)

    def decide(self, t, s, f):
        if self.reason:
            return Move("stop", self.reason)
        if self.since is None:
            self.since = t
        age = t - self.since
        if age > {
            "login": 65,
            "battle": 135,
            "loading": 50,
            "arrival": 36,
            "seek": 41,
        }.get(self.phase, 12):
            return self.stop("timeout_" + self.phase)
        if s in {"PAY", "SETTLEMENT"}:
            return self.stop("reward_page_no_input")
        self.stable = self.stable + 1 if self.last_scene == s else 1
        self.last_scene = s
        if self.phase in ("battle", "loading") and s == "FIGHT":
            if self.phase == "loading":
                self.battled = True
                self.change(t, "battle")
            return self.combat(t, f)
        if self.phase == "battle":
            if s in ("SEEK", "PICKUP") or s == "WORLD" and self.stable >= 4:
                self.combo.release()
                self.change(t, "seek")
            else:
                self.combo.step(t, {})
                return None
        if self.phase == "arrival" and s in ("SEEK", "PICKUP") and self.stable >= 2:
            # A previous unclaimed drop can survive a relog and replace the gate.
            self.change(t, "seek")
            self.entered = True
        if self.phase == "seek":
            if s == "PICKUP":
                self.beacon.rear = None
                self.last_marker = None
                if t < self.beacon.settled:
                    self.verified_prompt = self.stable = 0
                    return None
                self.verified_prompt = self.verified_prompt + 1 if f.get("f_visible") else 0
                if self.verified_prompt >= 2:
                    return self.stop("reward_prompt_no_interaction")
                if self.stable >= 4:
                    return self.stop("unverified_interaction")
                return None
            self.verified_prompt = 0
            if s == "FIGHT":
                self.change(t, "battle")
                return self.combat(t, f)
            if t < self.until:
                return None
            if self.seek_actions >= 34:
                return self.stop("approach_limit")
            correction = self.beacon.observe(t, s, f)
            if correction:
                self.last_marker = None
                self.close_until = 0
                if correction == "wait":
                    return None
                self.seek_actions += 1
                self.stable = 0
                if correction == "backstep":
                    return self.emit(t, correction, "passed_beacon", 0.8, 1)
                return self.emit(t, correction, "rear_beacon", 0.82, 8)
            if self.stable < 2:
                return None
            if s == "SEEK" and "marker_x" in f:
                self.markers += 1
                x = f["marker_x"]
                last, self.last_marker = self.last_marker, x
                if last is None or abs(last - x) > 100:
                    return None
                self.last_marker = None
                self.seek_actions += 1
                dx = x - 960
                self.slow_turns = self.slow_turns + 1 if 90 < abs(dx) <= self.coarse_at else 0
                self.close_until = t + 3.4 if abs(dx) < 160 and f.get("marker_y", 999) < 232 else 0
                if abs(dx) > 90:
                    direction = "right" if dx > 0 else "left"
                    # Off-screen arrows stay pinned near the rim through a large turn.
                    if abs(dx) > 490:
                        return self.emit(t, "sweep_" + direction, "edge_arrow", 0.82, 8)
                    turn = direction if abs(dx) > self.coarse_at else "trim_" + direction
                    return self.emit(t, turn, "align_reward", 0.57, 18)
                # Stop to remeasure both bearing and F after every movement.
                key = "step" if f.get("marker_y", 0) < 232 else "advance"
                return self.emit(t, key, "approach_reward", 0.76 if key == "step" else 1.30, 12)
            if age > 1 and s == "WORLD" and self.stable >= 4:
                self.seek_actions += 1
                self.last_marker = None
                if self.close_until > t:
                    if f.get("close_glow") and self.blind_steps < 2 and not self.beacon.corrected:
                        self.blind_steps += 1
                        return self.emit(t, "step", "occluded_near_beacon", 0.95, 12)
                    self.seek_actions -= 1
                    return None
                return self.emit(t, "right", "scan_after_clear", 0.64, 18)
            return None
        if t < self.until or self.stable < 2:
            return None
        if self.phase == "login":
            if s == "LOGIN":
                return self.emit(t, "login", "click_to_start", 5, 3)
            if s in ("WORLD", "SEEK", "PICKUP"):
                self.change(t, "daily")
                return self.emit(t, "guide", "world_hud", 1, 3)
        elif self.phase == "daily":
            if s == "TRIALS":
                self.change(t, "list")
                return None
            if s == "DAILY":
                self.change(t, "list")
                return self.emit(t, "trials", "tasks_tab")
            if s == "WORLD" and age > 2:
                return self.emit(t, "guide", "world_retry", 1.8, 3)
        elif self.phase == "read_daily":
            if s == "DAILY" and f.get("steps"):
                reading = f["steps"]["value"]
                if reading == self.footprints and self.tiers == f.get("checked"):
                    return self.stop("menus_verified")
                self.footprints = reading
                self.tiers = f.get("checked")
            elif s == "TRIALS" and age > 1.5:
                return self.emit(t, "tasks", "check_daily_retry", 1)
        elif self.phase == "list":
            if s == "DAILY":
                return self.emit(t, "trials", "tasks_retry", 1)
            if s == "TRIALS" and f.get("vitality"):
                self.before = f["vitality"]["value"]
                if self.menus_only:
                    if self.before == self.last_balance:
                        self.change(t, "read_daily")
                        return self.emit(t, "tasks", "check_daily", 0.75)
                    self.last_balance = self.before
                    return None
                if not f.get("gear"):
                    return self.emit(t, "gear", "select_equipment", 1)
                if f.get("first") == STAGE and f.get("category") == "行装整顿":
                    available = f.get("alternatives", {})
                    if self.target and f.get("target_label") != self.target:
                        return self.stop("target_changed")
                    if self.stage == "agent":
                        if available and f.get("target_label") and age > 2:
                            return Move("plan", "no_claim_other_stage")
                        return None
                    if self.stage != "wolf" and available.get(self.stage) != STAGES[self.stage]:
                        return None
                    self.change(t, "map")
                    return self.emit(t, self.stage, "stage_name_verified")
        elif self.phase == "map":
            if (
                s == "MAP"
                and f.get("destination") == STAGES[self.stage]
                and f.get("button") == "快速移动"
            ):
                self.change(t, "arrival")
                return self.emit(t, "travel", "verified_map", 1.5, 1)
        elif self.phase == "arrival":
            if s == "CLOCK":
                if not self.walked and f["gate"] < 390:
                    self.walked = True
                    return self.emit(t, "walk", "close_on_clock", 0.95, 1)
                return self.emit(t, "gate", "clock_only", 1.5, 3)
            if (
                s == "STAGE"
                and f.get("stage")
                in {
                    STAGES[self.stage] + "·" + rank + "阶"
                    for rank in ("三" if self.stage == "wolf" else "一二三")
                }
                and f.get("base_cost") == 30
                and f.get("button") == "进入历练"
            ):
                self.change(t, "loading")
                result = self.emit(t, "enter", "verified_stage_once", 0, 1)
                self.entered = True
                return result
        return None

    def handoff(self, t, choice, facts):
        """Apply a typed, in-memory branch only. A future frame drives any input."""
        if self.reason or self.menus_only:
            return False
        if self.phase == "list" and self.stage == "agent" and not self.entered:
            if (
                choice not in ("inspector", "riot")
                or not facts.get("target_label")
                or facts.get("alternatives", {}).get(choice) != STAGES[choice]
            ):
                return False
            self.target = facts["target_label"]
            self.stage = choice
            self.change(t, "list")
            return True
        if (
            self.phase == "seek"
            and self.entered
            and self.last_scene == "SEEK"
            and not self.recovered
            and choice in ("learn_branch", "resume_seek")
            and "marker_x" in facts
            and self.seek_actions < 34
        ):
            self.recovered = True
            if choice == "learn_branch":
                self.patch = {"event": "SEEK", "coarse_at": 90}
                self.coarse_at = self.patch["coarse_at"]
            self.last_marker = None
            self.stable = 0
            self.since = t
            return True
        return False

    def combat(self, t, f):
        intent = self.combo.step(t, f)
        if intent == "approach_target" and not self.counts.get("approach"):
            return self.emit(t, "approach", "boss_hud", 0, 1)
        if intent in ("tap_left", "hold_e", "tap_q", "hold_left"):
            return self.emit(t, intent, self.combo.phase, 0, 0)
        return None
