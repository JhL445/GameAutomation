"""Local combat target tracking. No capture, input, skill cursor or settlement authority."""

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apps.genshin.aim import Focus

from visual_processing.games.combat_targets import Sight, observe, sector


@dataclass(frozen=True)
class TargetPlan:
    phase: str
    reason: str
    operation: str | None = None  # optional substitution, never the next macro step
    bar: tuple | None = None
    pointer: tuple | None = None
    marker: tuple | None = None
    focus: "Focus | None" = None
    level_xy: tuple | None = None

    def log(self):
        return asdict(self)


def consistent(game, first, second):
    """Evidence for a direction must persist. An on-screen opponent vetoes pursuit."""
    if first.marker or second.marker or first.bar or second.bar or first.split or second.split:
        return False
    return game in ("wuthering", "genshin") and same_direction(game, first.pointer, second.pointer)


def same_direction(game, a, b):
    return bool(
        a
        and b
        and sector(game, a) == sector(game, b)
        and (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 < 110**2
    )


def lock_reason(*, marker, bar, arrow, opening, count, ready):
    if marker or bar or not ready or count >= 2:
        return None
    if arrow:
        return "reacquire"
    if opening and not count:
        return "acquire"
    return None


class TargetTrackingController:
    """One instance per fight. Only confirmed sends advance any budget.

    The caller owns the fight HUD, freshness, survival, team and combo checks.
    A missing HP bar isn't a reason to interrupt an ongoing burst. A strong
    offscreen cue wins over a new attack, never over a swap or survival action.
    """

    def __init__(self, game, *, middle_bound=False, mid_fight=False, entry_lane=False):
        if game not in ("genshin", "nte", "wuthering"):
            raise ValueError("unknown_target_game")
        self.game = game
        self.can_lock = game == "wuthering" and middle_bound
        self.gallery_lock = game == "nte" and middle_bound
        self.lost_since_lock = False
        self.entry_lane = game == "nte" and entry_lane
        self.started = mid_fight
        self.steps = self.locks = self.lock_until = self.recoveries = 0
        self.last = self.obscured = self.next_adjust = 0
        self.session = None
        self.focus = None
        self.walked = False
        self.focus_at = 0
        self.near_until = 0
        self.pursuit = None
        self.planned = self.basis = None
        if game == "genshin":
            from apps.genshin.pursuit import Pursuit

            self.pursuit = Pursuit()
            from apps.genshin.camera import Camera

            self.camera = Camera()
        self.sights = ()

    def paired(self, pair, *, scene, **kwargs):
        self.sights = ()
        if scene != "FIGHT":
            return TargetPlan("STOP", "outside_fight")
        a, b = pair
        # WuWa's prewarmed gesture consumes the latest stream frame and may
        # skip intermediate IDs. NTE starts on the slow entry sampler (1.8 Hz).
        limit_ms = {"wuthering": 220, "nte": 600, "genshin": 450}[self.game]
        if (
            not a.session_id
            or a.session_id != b.session_id
            or self.session not in (None, b.session_id)
            or a.frame_id >= b.frame_id
            or a.captured_ns <= self.last
            or (self.game != "wuthering" and a.frame_id + 1 != b.frame_id)
            or not 0 < b.captured_ns - a.captured_ns <= limit_ms * 1_000_000
        ):
            return TargetPlan("STOP", "stale_pair")
        self.session = b.session_id
        if kwargs.get("ready") is False:
            return TargetPlan("DEFER", "slot_or_safety")
        one, two = (observe(self.game, f.pixels) for f in pair)
        # Retain only the numeric cues, not the pixels. JPEG replay can
        # differ from the original recognition at an indicator's edge.
        self.sights = (one, two)
        if self.pursuit:
            self.basis, self.planned = b.frame_id, kwargs.get("planned")
            self.pursuit.read(self.sights, b.captured_ns)
        return self.plan(one, two, b.captured_ns, **kwargs)

    def plan(
        self, a: Sight, b: Sight, now, *, ready=True, opening=None, planned=None, steer_only=False
    ):
        if now <= self.last:
            return TargetPlan("STOP", "stale")
        if not ready:
            return TargetPlan("DEFER", "slot_or_safety")
        if opening is None:
            opening = not self.started
        marker, bar = b.marker or a.marker, b.bar or a.bar
        pointer = b.pointer if consistent(self.game, a, b) else None
        if marker and (a.marker or a.bar) and (b.marker or b.bar):
            return TargetPlan(
                "COMBO", "locked" if a.marker and b.marker else "visible", bar=bar, marker=marker
            )
        if (
            self.gallery_lock
            and a.pointer
            and b.pointer
            and not (a.bar or b.bar or marker)
            and not (a.split or b.split)
            and now >= self.next_adjust
            and (self.started or self.steps >= 3)
        ):
            # Native middle button toggles. Never double-tap it on an unverified result.
            if not self.lost_since_lock and now >= self.lock_until and self.locks < 3:
                return TargetPlan("LOCK", "offscreen_pack", "nte_lock", pointer=b.pointer)
            if self.recoveries < 4 and abs(a.pointer[0] - b.pointer[0]) < 215:
                side = "left" if b.pointer[0] < 960 else "right"
                return TargetPlan("SEEK", "offscreen_pack", "field_" + side, pointer=b.pointer)
        if self.can_lock and now >= self.next_adjust and not (a.split or b.split):
            why = lock_reason(
                marker=marker,
                bar=bar,
                arrow=pointer,
                opening=opening and not (a.pointer or b.pointer),
                count=self.locks,
                ready=now >= self.lock_until,
            )
            if why:
                return TargetPlan("LOCK", why, "wu_lock", pointer=pointer)
        if (
            pointer
            and now >= self.next_adjust
            and (
                self.recoveries < 3
                or (self.game == "genshin" and self.recoveries < 9 and self.camera.follow(pointer))
            )
        ):
            direction = sector(self.game, pointer)
            if self.game == "wuthering":
                from apps.wuthering.aim import approach

                op = approach(pointer)
            else:
                op = "field_" + direction
            return TargetPlan("SEEK", "offscreen", op, pointer=pointer)
        if self.entry_lane and opening:
            # The gallery's entry lane is known. A stable close group can
            # shorten it. The walk limit alone does not verify an enemy.
            centered = all(s.bar and abs(s.bar[0] - 960) < 325 for s in (a, b))
            if self.steps < 3:
                if not centered or min(a.bar[1], b.bar[1]) < 303:
                    return TargetPlan("APPROACH", "entry_lane", "field_walk", bar=bar)
            elif not centered:
                bar = None
        if self.game == "genshin":
            # Turning toward a chevron does not consume an approach step.
            # Once a tag is visible, steer from the new observations.
            permitted = now >= self.next_adjust
            protected = now < self.near_until or self.pursuit.recently_hit(now)
            label, op = self.camera.decide(
                a,
                b,
                now,
                planned,
                mobile=permitted,
                can_walk=not (protected or steer_only) and self.pursuit.steps < 2,
            )
            xy = (label.x, label.y) if label else None
            if op:
                if op == "field_walk":
                    return TargetPlan("APPROACH", "close_gap", op, level_xy=xy)
                from apps.genshin.aim import choose

                selected = choose(a.enemies, b.enemies) if xy and a.enemies and b.enemies else None
                if selected and abs(selected.enemy.x - xy[0]) > 155:
                    selected = None
                return TargetPlan(
                    "SEEK",
                    "level_flank" if xy else "last_flank",
                    op,
                    bar=selected.enemy.bar if selected else None,
                    focus=selected,
                    level_xy=xy,
                )
            if (
                permitted
                and planned
                and not label
                and not (a.enemies and b.enemies)
                and (sweep := self.camera.sweep(now))
            ):
                return TargetPlan("SEEK", "scan", sweep)
            if steer_only:
                return TargetPlan("FOLLOW", "slot_cover", bar=bar)
            if label and not (a.bar or b.bar):
                if (label.far or abs(label.x - 960) > 480) and not protected:
                    if permitted and (sweep := self.camera.sweep(now)):
                        return TargetPlan("SEEK", "scan", sweep, level_xy=xy)
                    return TargetPlan("PROBE", "level_outside", "field_attack", level_xy=xy)
                return TargetPlan("COMBO", "level_visible", level_xy=xy)
        if self.game == "genshin" and (a.enemies or b.enemies):
            from apps.genshin.aim import choose, correction

            previous = self.focus if now - self.focus_at < 1_800_000_000 else None
            focus = choose(a.enemies, b.enemies, previous)
            if focus:
                if permitted and len(a.enemies) == len(b.enemies):
                    # The near enemy's bar can be entirely above the top
                    # edge while a distant opponent's bar remains visible.
                    if not protected and self.pursuit.approach(
                        a.enemies, b.enemies, focus, planned, now, opening=opening
                    ):
                        op = "field_walk"
                    else:
                        op = correction(
                            focus,
                            previous,
                            planned,
                            walked=(self.walked or protected or self.pursuit.steps >= 2),
                        )
                    if op:
                        return TargetPlan(
                            "APPROACH",
                            "close_gap" if op == "field_walk" else "center",
                            op,
                            bar=focus.enemy.bar,
                            focus=focus,
                        )
                return TargetPlan("COMBO", "visible", bar=focus.enemy.bar, focus=focus)
            # Unrelated bars on successive frames cannot authorize a new opener.
        elif bar:
            if self.game == "wuthering" and now >= self.next_adjust and self.recoveries < 3:
                from apps.wuthering.aim import agrees, bearing

                if (
                    planned in ("wu_flurry", "wu_series", "wu_link", "wu_pair")
                    and agrees(a.bar, b.bar)
                    and bearing(bar) != "wu_flurry"
                ):
                    return TargetPlan("APPROACH", "bearing", bearing(bar), bar=bar)
            if a.bar and b.bar:
                return TargetPlan("COMBO", "visible", bar=bar)
        if self.game == "genshin" and planned:
            # Recovery is not permission to fire a full rotation. Enemy
            # confirmation, even after an actual turn receipt, comes first.
            if permitted and (sweep := self.camera.sweep(now)):
                return TargetPlan("SEEK", "scan", sweep)
            return TargetPlan("PROBE", "reacquire", "field_attack", bar=bar)
        # One missing reading during a rotation is common in hit effects.
        # Probe with a tap at a boundary, never spin or wait indefinitely.
        if (opening and self.obscured < 2) or (not opening and self.obscured == 2):
            return TargetPlan(
                "PROBE", "split" if a.split or b.split else "unconfirmed", "field_attack", bar=bar
            )
        return TargetPlan("FOLLOW", "soft_target" if opening else "occluded", bar=bar)

    def sent(self, plan, completed_ns):
        if completed_ns <= self.last or plan.phase == "STOP":
            raise ValueError("invalid_target_receipt")
        self.last = completed_ns
        if plan.phase == "DEFER":
            return
        if self.game == "genshin":
            self.pursuit.sent(
                plan, self.sights, self.basis, plan.operation or self.planned, completed_ns
            )
            self.camera.sent(plan, completed_ns)
            if plan.phase in ("SEEK", "APPROACH"):
                self.focus = None  # the camera or party moved
                if plan.reason == "close_gap":
                    self.walked = True
            elif plan.focus:
                self.focus = plan.focus
                self.focus_at = completed_ns
                if plan.focus.band == "near":
                    self.near_until = completed_ns + 2_500_000_000
                if plan.focus.band in ("near", "mid"):
                    self.walked = False
        if self.gallery_lock and plan.phase == "COMBO" and plan.bar:
            self.lost_since_lock = False
            self.recoveries = 0
        if plan.phase == "LOCK":
            self.lost_since_lock = True
            self.locks += 1
            self.lock_until = completed_ns + (3_000_000_000 if self.gallery_lock else 8_000_000_000)
            self.next_adjust = completed_ns + 350_000_000
        elif plan.reason == "entry_lane":
            self.steps += 1
        elif plan.phase in ("APPROACH", "SEEK"):
            if plan.reason == "bearing":
                self.started = True
            self.recoveries += 1
            self.next_adjust = completed_ns + (
                1_000_000_000 if self.game == "wuthering" else 120_000_000
            )
        elif plan.phase == "PROBE":
            self.obscured += 1
        else:
            self.started = True
            self.obscured = 0 if plan.phase == "COMBO" else (self.obscured + 1) % 5
            if plan.phase == "COMBO":
                self.recoveries = 0
