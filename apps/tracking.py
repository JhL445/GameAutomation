"""Sampling and braking for post-clear navigation. This module never sends input."""

from dataclasses import dataclass

from visual_processing.stream import VisionRequest

RATES = {"genshin": 18, "wuthering": 18, "nte": 20}
DETAIL = VisionRequest("L3", 2)
MOTION = frozenset(
    (
        "field_left",
        "field_right",
        "field_fine_left",
        "field_fine_right",
        "field_walk",
        "field_back",
        "nte_step",
    )
)


def rim_turn(marker, previous, sent, *, lower):
    """Keep the chosen sweep as a rear arrow crosses the centre seam.

    Marker coordinates are in the two Unreal games' half-size plane. A fresh
    front bearing releases the latch. A first sighting uses its own side.
    """
    x, y = marker
    if y < lower:
        return None
    if (
        previous
        and previous[1] >= lower
        and abs(x - 480) <= 100
        and sent in ("field_left", "field_right")
    ):
        return sent
    return "field_left" if x < 480 else "field_right"


def motion(game):
    return VisionRequest("L1", RATES[game])


@dataclass
class TrackingController:
    """A fast pass can only steer. Missing or conflicting cues brake before detail.

    A detailed observation may propose an interaction to the owning state
    machine, but has no input authority. New moves always need new exposures.
    """

    game: str
    level: str = "L1"
    reason: str = "start"
    scan_direction: str | None = None

    def __post_init__(self):
        self.fast = motion(self.game)

    @property
    def request(self):
        return self.fast if self.level == "L1" else DETAIL

    def select(self, stable, *, reason="lost_or_prompt"):
        self.level = "L1" if stable else "L3"
        self.reason = "tracking" if stable else reason
        return self.request

    def settle(self, op):
        # These are post-release delays. Slow UI changes have separate guards.
        if op not in MOTION:
            return 0.65
        if self.game == "nte":
            return 0.23 if op in ("field_walk", "field_back", "nte_step") else 0.16
        if self.game == "wuthering":
            return 0.32 if op == "field_walk" else 0.23
        return 0.18 if op == "field_walk" else 0.12

    def record(self, trace, frame):
        if trace is not None:
            trace.append(
                "tracking",
                level=self.level,
                reason=self.reason,
                fps=self.request.fps,
                frame_id=frame.frame_id,
                session_id=frame.session_id,
            )

    def genshin(self, model, pair, index, *, force=False, trace=None, domain=None, locator=None):
        from apps.genshin.domain import paired, approach
        from visual_processing.games.genshin_domain import fast_tree, tree_panel

        cue = (
            None if force else paired(pair, lambda im: fast_tree(model, im, index, locator=locator))
        )
        fast = bool(cue and cue.kind in ("TRUNK", "STAIRS") and cue.value in MOTION)
        self.select(fast, reason="verify_interaction" if force else "lost_or_prompt")
        self.record(trace, pair[-1])
        if fast:
            self.scan_direction = None
            return None, cue
        # A single modal on either frame vetoes movement until both agree.
        panels = [tree_panel(f.pixels) for f in pair]
        if any(panels):
            self.scan_direction = None
            from visual_processing.games.genshin_rewards import agree

            return agree(*panels), None
        move = approach(model, pair, index)
        if force or not move or not domain or tuple(domain) != ("冬隙", "IV"):
            self.scan_direction = None
            return None, move
        from visual_processing.games.genshin_domain import view_heading, centered_stairs
        from dataclasses import replace

        # Arena rings can look like steps. Veto a weak walk proposal when
        # both views face away from the calibrated exit. Strong detections
        # and the interaction prompt always take precedence over the map.
        scan = move.kind == "SCAN"
        stairs = (
            move.kind == "TRUNK"
            and move.value == "field_walk"
            and all(centered_stairs(f.pixels) for f in pair)
        )
        if scan or stairs:
            a, b = (view_heading(f.pixels) for f in pair)
            stable = a is not None and b is not None and abs((a - b + 180) % 360 - 180) <= 6
            if scan or (stable and 45 <= b <= 315):
                # Choose a short arc once. Passing the 0° seam or losing
                # the compass for a frame must never reverse the sweep.
                if self.scan_direction is None and stable:
                    self.scan_direction = "field_left" if b < 180 else "field_right"
                direction = self.scan_direction or "field_right"
                if trace is not None:
                    trace.append(
                        "camera_hint",
                        heading=b if stable else None,
                        operation=direction,
                        rejected_stairs=stairs,
                        frame_id=pair[-1].frame_id,
                    )
                return None, replace(move, kind="SCAN", value=direction)
        self.scan_direction = None
        return None, move

    def wuthering(self, reader, image, index):
        # Only the marker branch is eligible for fast steering. Reward F and
        # stacked interaction rows always use the full, game-specific check.
        fast = getattr(getattr(reader, "__self__", reader), "quick", None)
        value = fast(image, index) if fast else None
        move = bool(value and value[0] == "CHEST" and value[1] in MOTION)
        self.select(move)
        return value if move else reader(image, index)
