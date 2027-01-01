"""Genshin post-clear steering for practice, supervised daily and replay.

No input port. A turn is one bounded gesture. A step is one existing forward
pulse, followed by a new observation. Never loop an unconfirmed proposal.
"""

from dataclasses import dataclass, field
from types import SimpleNamespace

import cv2

from apps.tracking import MOTION, TrackingController
from visual_processing.games.genshin_rewards import Cue
from visual_processing.games.genshin_tree import prompt_onset
from visual_processing.games.human_cues import matches


def steer_axis(x, previous=None):
    """Schmitt band around the left/right thresholds on a 960-wide view."""
    error = x - 480
    side = "left" if error < 0 else "right"
    # After a walk preserve minor drift. After a turn do not immediately
    # countersteer over a small overshoot. Never retain a previous X target.
    distance = abs(error)
    radius = 100
    if previous == "field_walk":
        radius += 8
    if previous in MOTION and previous.endswith(("left", "right")) and not previous.endswith(side):
        radius += 12
    if distance < radius:
        return "field_walk"
    return ("field_fine_" if distance < 270 else "field_") + side


def drift_correction(walked, session, x, y, age_ns):
    if not walked or walked[0] != session or not 0 < age_ns <= 2_000_000_000:
        return None
    # In the broad forward deadband only correct if BOTH axes have drifted
    # outwards by 20 px, or crossed to the opposite outer edge after walking.
    previous = walked[1]
    a, b = x - 480, y - 480
    if a * b <= 0 or min(abs(a), abs(b)) < 80:
        return None
    if min(abs(a - previous), abs(b - previous)) < (150 if previous * b < 0 else 20):
        return None
    if previous * b >= 0 and min(abs(a), abs(b)) <= abs(previous):
        return None
    return "field_fine_left" if b < 0 else "field_fine_right"


def detailed_pair(pair):
    """Pack one temporary BGR view per exposure for repeated L3 slicing.

    The view cannot be sent to Control. Receipts must use the original frames.
    """
    return tuple(
        SimpleNamespace(pixels=cv2.cvtColor(f.pixels, cv2.COLOR_BGRA2BGR))
        if f.pixels.shape[2] == 4
        else f
        for f in pair
    )


@dataclass
class StepClock:
    """Run a cheap stop check at every exposure, propose motion at most twice/s.

    A pending prompt stays latched until L3 rechecks it. The caller is still
    responsible for holding movement until the preceding receipt and settling.
    """

    next_ns: int = 0
    prompt: bool = False

    def tick(self, now_ns, onset):
        self.prompt |= onset
        if self.prompt:
            return "brake"
        if now_ns < self.next_ns:
            return "observe"
        self.next_ns = now_ns + 500_000_000
        return "decide"

    def verified_absent(self, now_ns):
        self.prompt = False
        self.next_ns = now_ns + 500_000_000


@dataclass
class TreeApproach:
    locator: object
    tracker: TrackingController = field(default_factory=lambda: TrackingController("genshin"))
    previous: str | None = None
    after_ns: int = 0
    reason: str = "start"
    evidence: tuple = ()
    last_tree_ns: int = 0
    walk_view: tuple | None = field(default=None, repr=False)
    candidate_view: tuple | None = field(default=None, repr=False)
    stalled: bool = False
    confirmed_stall: bool = False
    nudged: bool = False
    walked_axis: tuple | None = None
    candidate_axis: tuple | None = None

    def drift(self, pair, x, y):
        """A trunk has no rear arrow. Turn only on a confirmed near-side drift."""
        if not self.evidence or not all(e.near for e in self.evidence):
            return None
        axis = round((x + 2 * y) / 3) - 480
        self.candidate_axis = (pair[-1].session_id, axis)
        return drift_correction(
            self.walked_axis, pair[-1].session_id, x, y, pair[-1].captured_ns - self.after_ns
        )

    def blocked_side(self, pair, x, y):
        """Two sent walks, no displacement, and a visible off-center trunk."""
        if (
            self.nudged
            or not all(e.near for e in self.evidence)
            or (x - 480) * (y - 480) <= 0
            or min(abs(x - 480), abs(y - 480)) < 24
        ):
            return None
        # Retain only a downsampled luminance patch, excluding HUD and floor.
        view = cv2.resize(
            cv2.cvtColor(pair[-1].pixels[190:790, 320:1600, :3], cv2.COLOR_BGR2GRAY),
            (80, 40),
            interpolation=cv2.INTER_AREA,
        )
        self.candidate_view = (pair[-1].session_id, view)
        if self.walk_view is None or self.walk_view[0] != pair[-1].session_id:
            return None
        still = view.std() > 15 and (cv2.absdiff(self.walk_view[1], view) > 15).mean() < 0.12
        self.stalled = bool(still)
        if self.stalled and self.confirmed_stall:
            return "field_fine_left" if y < 480 else "field_fine_right"
        return None

    def completed(self, op, timestamp):
        """Only actual recorded receipts, never hypothetical replay moves."""
        self.walked_axis = self.candidate_axis if op == "field_walk" else None
        self.candidate_axis = None
        if self.reason == "blocked_side" and op in ("field_fine_left", "field_fine_right"):
            self.nudged = True
        self.walk_view = self.candidate_view if op == "field_walk" else None
        self.confirmed_stall = self.walk_view is not None and self.stalled
        self.candidate_view = None
        self.previous = op if op in MOTION else None
        self.after_ns = timestamp + round(self.tracker.settle(op) * 1e9)

    def stop(self, why):
        self.reason = why
        self.tracker.scan_direction = None
        self.tracker.select(False, reason=why)
        return None, None

    def propose(self, model, pair, index, domain):
        self.evidence = ()
        self.candidate_axis = None
        self.candidate_view = None
        self.stalled = False
        a, b = pair
        if (
            a.session_id != b.session_id
            or a.frame_id + 1 != b.frame_id
            or not 0 < b.captured_ns - a.captured_ns <= 1_300_000_000
            or a.captured_ns <= self.after_ns
        ):
            return self.stop("fresh_pair")

        if any(
            model.match(f.pixels, "RESIN", 0.78) or model.match(f.pixels, "LOOT", 0.85)
            for f in pair
        ):
            return self.stop("payment_or_results")
        if any(
            prompt_onset(model, f.pixels)
            or model.match(f.pixels, "TREE", 0.78)
            or matches("genshin", "tree", f.pixels)
            for f in pair
        ):
            # L3 can confirm an interaction or a modal. Do not accept its
            # fallback movement if a key appeared before the label.
            panel, cue = self.tracker.genshin(
                model, detailed_pair(pair), index, domain=domain, force=True
            )
            self.tracker.scan_direction = None
            self.reason = "interaction"
            return panel, cue if cue and cue.kind == "IN_RANGE" else None

        if not all(
            model.after_clear(f.pixels)
            and not model.match(f.pixels, "EXIT", 0.60)
            and not model.match(f.pixels, "ABORT", 0.72)
            for f in pair
        ):
            self.reason = "check_overlay"
            panel, _ = self.tracker.genshin(
                model, detailed_pair(pair), index, domain=domain, force=True
            )
            return panel, None

        self.evidence = tuple(self.locator.detect(f.pixels) for f in pair)
        x, y = (e.x for e in self.evidence)
        if (
            (x is None or y is None)
            and self.last_tree_ns
            and (0 < b.captured_ns - self.last_tree_ns <= 4_000_000_000)
        ):
            # Require two independent, full four-light patterns shortly after
            # seeing the tree. Never follow one flame or cross a missing frame.
            from visual_processing.games.genshin_domain import distant_stairs

            u, v = (distant_stairs(f.pixels, oblique=True) for f in pair)
            if u is not None and v is not None and abs(u - v) <= 32:
                self.tracker.scan_direction = None
                self.tracker.select(True)
                self.reason = "ramp"
                return None, Cue("STAIRS", value=steer_axis((u + v) // 2, self.previous))
        if x is None and y is None:
            # The existing L3 search owns domain-specific minimap logic.
            # A lone staircase without a tree cannot authorize a blind walk.
            self.reason = "search"
            panel, cue = self.tracker.genshin(
                model, detailed_pair(pair), index, domain=domain, locator=lambda im: None
            )
            if cue and cue.value == "field_walk":
                return self.stop("no_axis")
            return panel, cue
        if x is None or y is None:
            return self.stop("conflicting_axes")
        # At lower observation rates an approaching trunk can travel between
        # exposures. Permit one deadband of shift only for identical gestures.
        if abs(x - y) > 48 and (
            abs(x - y) > 100 or steer_axis(x, self.previous) != steer_axis(y, self.previous)
        ):
            return self.stop("conflicting_axes")
        self.tracker.scan_direction = None
        self.tracker.select(True)
        self.last_tree_ns = b.captured_ns
        self.reason = "approach" if any(e.near for e in self.evidence) else "align"
        op = steer_axis(round((x + 2 * y) / 3), self.previous)
        if op == "field_walk" and (adjust := self.drift(pair, x, y)):
            self.reason = "near_axis_drift"
            return None, Cue("TRUNK", value=adjust)
        if op == "field_walk" and (adjust := self.blocked_side(pair, x, y)):
            self.reason = "blocked_side"
            return None, Cue("SCAN", value=adjust)
        return None, Cue("TRUNK", value=op)


# A reviewed local artifact, independent of the reports and replay working tree.
# No third-party weights and no download during a run.


def installed_axis(path=None):
    from hashlib import sha256
    from io import BytesIO
    from dataset_paths import PROJECT
    from visual_processing.games.genshin_tree import TreeAxis

    path = path or PROJECT / ".local/models/genshin/tree_axis_v2.npz"
    try:
        data = path.read_bytes()
    except OSError:
        return None, "missing"
    try:
        pinned = (PROJECT / ".local/models/genshin/tree_axis_v2.sha256").read_text("ascii").strip()
    except (OSError, UnicodeError):
        return None, "unapproved"
    if sha256(data).hexdigest() != pinned:
        return None, "unapproved"
    return TreeAxis.load(BytesIO(data)), "axis_v2"


class TreeRunner:
    """One seek phase. Capture remains live, movement only follows new pairs.

    The runner owns the sampling clock and steering history, not the interaction
    or spending budget. Only the caller can issue input and confirm receipts.
    """

    def __init__(self, model, tracker, report, *, path=None):
        from visual_processing.games.genshin_tree import FusedTree

        net, status = installed_axis(path)
        self.model, self.tracker = model, tracker
        self.clock = StepClock()
        self.pilot = TreeApproach(FusedTree(net, model), tracker) if net else None
        self.stats = dict(model=status, checks=0, observations=0, decisions=0, brakes=0, moves=0)
        report["tree_tracking"] = self.stats
        self.brake = False

    def observe(self, session, camera):
        # Session.pair already checks session, owner, foreground, sequential
        # frame IDs, receipt completion and the settling delay for this action.
        while True:
            pair = session.pair(camera)
            onset = any(prompt_onset(self.model, f.pixels) for f in pair)
            state = self.clock.tick(pair[-1].captured_ns, onset)
            self.stats["checks"] += 1
            if state == "observe":
                self.stats["observations"] += 1
                continue
            self.brake = state == "brake"
            self.stats["brakes"] += int(self.brake)
            return pair

    def completed(self, op, completed_ns):
        if self.pilot is not None:
            self.pilot.completed(op, completed_ns)
        self.stats["moves"] += int(op in MOTION)

    def decide(self, pair, index, domain, trace, *, verify=False):
        # The original L3 path must see the actual panel after F. It checks
        # both images and the balance; the learned axis never sees payments.
        modal = any(
            self.model.match(f.pixels, "RESIN", 0.78) or self.model.match(f.pixels, "LOOT", 0.85)
            for f in pair
        )
        onset = any(prompt_onset(self.model, f.pixels) for f in pair)
        verify = verify or modal or self.brake or onset
        axes = []
        if self.pilot is None or verify:
            panel, cue = self.tracker.genshin(self.model, pair, index, domain=domain, force=verify)
            reason = "verify" if verify else "fallback"
            if verify and cue and (cue.kind != "IN_RANGE" or modal):
                cue = None
            if self.brake and not onset and not panel and not cue:
                # Defer movement until a subsequent pair, never act on this
                # same disappearance. Reacquire if the label returns.
                self.clock.verified_absent(pair[-1].captured_ns)
        else:
            panel, cue = self.pilot.propose(self.model, pair, index, domain)
            reason = self.pilot.reason
            axes = [
                dict(source=e.source, x=e.x, score=round(e.score, 3)) for e in self.pilot.evidence
            ]
        self.stats["decisions"] += 1
        self.tracker.record(trace, pair[-1])
        trace.append(
            "tree_step",
            model=self.stats["model"],
            reason=reason,
            axes=axes,
            brake=self.brake,
            frame_id=pair[-1].frame_id,
            proposal=(panel or cue).kind if panel or cue else None,
        )
        return panel, cue
