"""Shared domain policy for ordinary runs and single-run no-resin practice."""

from dataclasses import asdict, replace

from apps.combo_library import (
    CATALOG,
    STEEL_TEAM,
    Battle,
    Unavailable,
    formation_combo,
    party_rotation,
    select,
)
from apps.human_rotation import Feedback
from apps.target_tracking import TargetTrackingController
from apps.field_routine import Review
from ext_intf.control import PULSED
from visual_processing.games.genshin_domain import current_party, protect_rotation, tree_direction
from visual_processing.games.genshin_rewards import agree


def paired(frames, reader):
    return agree(*(reader(f.pixels) for f in frames))


def approach(model, pair, index):
    return paired(pair, lambda im: tree_direction(model, im, index))


def entry_pair(pair, kind):
    """Accept a stable intersection only on the two-label start-team page."""
    from visual_processing.games.genshin_domain import entry_screen

    a, b = (entry_screen(f.pixels, kind) for f in pair)
    same = agree(a, b)
    if same or not (a and b and a.kind == b.kind == "TEAM" and a.box and b.box):
        return same
    left, top = max(a.box[0], b.box[0]), max(a.box[1], b.box[1])
    right, bottom = min(a.box[2], b.box[2]), min(a.box[3], b.box[3])
    if (
        1580 <= left < right <= 1890
        and 980 <= top < bottom <= 1050
        and right - left >= 65
        and bottom - top >= 16
    ):
        return replace(b, box=(left, top, right, bottom))


def entry_handoff(opened, reply, receipt, *, repeat, verified):
    """Carry only navigation history, never a scene, debit, or verified transition."""
    if (
        not verified
        or not receipt.get("completed_ns")
        or receipt.get("pending") is not False
        or receipt.get("delivery") != "sent_unverified"
        or receipt.get("operation") != "click_element"
        or reply.get("choice") != "control"
        or reply.get("command", {}).get("op") != "click_element"
    ):
        return None
    scene = reply.get("scene")
    if scene == "TEAM" and "SOLO" in opened:
        return "TEAM"
    if scene == "LOOT" and repeat:
        return "REPEAT"
    if scene in ("LEYLINE_NOTICE", "LEY") and opened.intersection({"REPEAT", "TEAM"}):
        return "LEY"


def near_tree_receipt(reply, receipt):
    """A last-step camera correction deserves fresh observations, not a new run."""
    op = receipt.get("operation")
    return bool(
        reply.get("scene") in ("STAIRS", "TRUNK")
        and reply.get("choice") == "control"
        and op in {"field_walk", "field_fine_left", "field_fine_right"}
        and reply.get("command", {}).get("op") == op
        and receipt.get("completed_ns")
        and receipt.get("delivery") == "sent_unverified"
        and receipt.get("pending") is False
    )


class SeekGuide:
    """A camera-only hint expires after two scene changes or one inconclusive read."""

    def __init__(self):
        self.direction = self.previous = None
        self.left = 0

    @staticmethod
    def crop(pixels):
        import cv2

        return cv2.resize(
            cv2.cvtColor(pixels[140:650, 260:1580, :3], cv2.COLOR_BGR2GRAY),
            (66, 26),
            interpolation=cv2.INTER_AREA,
        )

    def seed(self, reply, receipt, image):
        self.left = 0
        op = receipt.get("operation")
        if (
            reply.get("scene") == "ARENA_CLEAR"
            and reply.get("choice") == "control"
            and op in ("field_left", "field_right")
            and reply.get("command", {}).get("op") == op
            and receipt.get("completed_ns")
            and receipt.get("pending") is False
            and receipt.get("delivery") == "sent_unverified"
        ):
            self.direction, self.previous, self.left = op, self.crop(image), 2

    @staticmethod
    def bright_landmark(pixels):
        # A bright gate entering from the side can precede the staircase
        # match. Stop carrying a turn before rotating past it.
        import cv2
        import numpy as np

        b, g, r = cv2.split(cv2.resize(pixels[40:310, 318:1540, :3], (611, 135)).astype(np.int16))
        return int(((r > 231) & (g > 140) & (r - b > 14) & (r >= g)).sum()) >= 200

    def next(self, cue, pair):
        import cv2

        if (
            not self.left
            or not cue
            or cue.kind != "SCAN"
            or len(pair) != 2
            or any(self.bright_landmark(frame.pixels) for frame in pair)
        ):
            self.left = 0
            return None
        a, b = (self.crop(frame.pixels) for frame in pair)
        if cv2.absdiff(a, b).mean() > 9 or cv2.absdiff(b, self.previous).mean() < 11:
            self.left = 0
            return None
        self.previous = b
        self.left -= 1
        return replace(cue, value=self.direction)


def agree_roster(a, b):
    """One HUD may include a stray key glyph, e.g. a prefixed Y. Require an exact peer."""
    if not a or not b or len(a) != 4 or len(b) != 4:
        return None
    if a == b:
        return a
    if sum(x != y for x, y in zip(a, b)) != 1:
        return None
    for x, y in zip(a, b):
        if x != y:
            long, short = sorted((x, y), key=len, reverse=True)
            if len(short) >= 2 and long[0].isascii() and long[0].isalpha() and long[1:] == short:
                return a if short == x else b


class Rotation:
    """Bind the rotation to a fresh roster independently of domain navigation."""

    def __init__(self, version, domain=None, *, practice=False, macro=False):
        if macro and not practice:
            raise ValueError("steel macro is practice-only")
        self.macro = macro
        self.single_taps = False
        self.targets = TargetTrackingController("genshin")
        self.target = None
        self.fight_seen = None
        self.version, self.domain = version, domain
        self.practice = practice
        self.combo = None
        self.index = self.retries = 0
        self.preparations = 0
        self.extra_kicks = 0
        self.support_at = None
        self.burst_at = {}
        self.checked = False
        self.policy = self.pending = self.roster = None
        self.steps = ()

    def observe(self, pair):
        if self.combo or (self.practice and not self.domain):
            return
        roster = agree_roster(*(current_party(f.pixels) for f in pair))
        if not roster:
            return
        self.checked = True
        self.roster = roster
        battle = Battle("genshin", self.version, *self.domain, roster, 1) if self.domain else None
        # In supervised daily runs the advisor may have handled the entire
        # entrance. Absence of a local difficulty read must not disable swaps.
        fitted = (
            party_rotation(battle)
            if self.macro
            else formation_combo("genshin", self.version, roster)
        )
        if fitted:
            self.policy = Feedback(fitted)
            self.combo = fitted.id
            self.steps = tuple(row[1:] for row in fitted.steps)
            self.index = 0
            return
        if self.macro or not battle:
            return
        try:
            combo = select(battle)
        except Unavailable:
            combo = next(
                (c for c in CATALOG if c.id == "genshin.steel.iv.human" and c.battle == battle),
                None,
            )
            if not self.practice or combo is None:
                return
        self.combo = combo.id
        self.steps = tuple(row[1:] for row in combo.steps)
        self.index = 0

    def prepare(self, model, pair):
        """Only at the verified START prompt. Keep pre-fight taps out of the rotation."""
        if self.policy and self.preparations < 2:
            a, b = [model.slot(f.pixels) for f in pair]
            target = self.policy.combo.battle.opener
            if a == b and a in (1, 2, 3, 4) and a != target:
                self.preparations += 1
                return f"field_{target}"

    def group_attacks(self):
        """Run only before the opener, after identifying the demonstrated roster."""
        if self.practice or not self.policy or self.policy.last is not None or self.pending:
            raise Review("bad_segment_start")
        from .steel import cadence

        fitted = cadence(self.policy.combo)
        self.policy = Feedback(fitted)
        self.steps = tuple(row[1:] for row in fitted.steps)

    def propose(self, model, pair):
        """The practice loop and the formal executor consume the same paired HUD."""
        a, b = [model.slot(f.pixels) for f in pair]
        if not self.policy:
            return self.next(b)
        self.pending = self.policy.propose(b if a == b else None, pair[-1].captured_ns)
        if self.pending is None:
            return None, None
        if (
            a == b
            and a in (1, 2, 3, 4)
            and self.pending.reason in ("combo", "rejoin")
            and self.pending.operation not in ("field_1", "field_2", "field_3", "field_4")
        ):
            # Health outranks aiming even on ordinary skill and tap steps.
            # Skip to the next swap in this lineup only.
            # Keep the cursor unchanged until the swap has a sent receipt.
            for offset in range(1, len(self.steps)):
                j = (self.pending.index + offset) % len(self.steps)
                slot, op, delay = self.steps[j]
                if slot != a:
                    break
                if op in ("field_1", "field_2", "field_3", "field_4"):
                    target = int(op[-1])
                    if target != a and protect_rotation(pair, target):
                        self.pending = replace(
                            self.pending, operation=op, delay=delay, index=j, reason="protect_slot"
                        )
                    break
        if (
            self.macro
            and a == b == 2
            and self.pending.reason == "combo"
            and self.pending.operation == "field_4"
            and self.policy.combo.battle.slots == STEEL_TEAM
        ):
            self.finish_support(pair)
        if (
            not self.practice
            and a == b
            and self.policy.combo.battle.slots == STEEL_TEAM
            and self.pending.reason == "combo"
            and self.pending.operation in ("field_1", "field_3", "field_4")
            and a in (2, 3, 4)
            and self.steps[self.pending.index][0] == a
            and self.pending.operation != f"field_{a}"
        ):
            self.before_swap(pair, a)
        if self.single_taps and self.pending.operation in PULSED["genshin"]:
            # Preserve the cursor, swap feedback and original evidence.
            self.pending = replace(self.pending, operation="field_attack", delay=0.15)
        return self.pending.operation, self.pending.delay

    def before_swap(self, pair, slot):
        from visual_processing.games.genshin_domain import health_ink, lit_party_burst

        if slot in self.burst_at and pair[-1].captured_ns - self.burst_at[slot] < 12_000_000_000:
            return
        if all(
            lit_party_burst(f.pixels, slot) and (health_ink(f.pixels) or 0) >= 0.56 for f in pair
        ):
            # Feedback deliberately keeps the swap at the cursor until a fresh pair
            # confirms the HUD again. A burst is never proof of a successful swap.
            self.pending = replace(
                self.pending, operation="field_burst", delay=0.32, reason="ready_burst"
            )

    def finish_support(self, pair):
        # Input receipts are not hit confirmations. Never advance past the
        # switch on a supplemental attack. Slot feedback is checked again.
        from visual_processing.games.genshin_domain import health_ink, sampler_open, support_ready

        if not all((health_ink(f.pixels) or 0) >= 0.56 for f in pair):
            return
        now = pair[-1].captured_ns
        if self.support_at is not None and 0 <= now - self.support_at < 4_000_000_000:
            return
        if (
            not self.single_taps
            and self.extra_kicks < 2
            and all(sampler_open(f.pixels) for f in pair)
        ):
            self.pending = replace(
                self.pending, operation="gi_triple", delay=0.14, reason="finish_kicks"
            )
        elif (self.support_at is None or now - self.support_at > 15_000_000_000) and all(
            support_ready(f.pixels) for f in pair
        ):
            self.pending = replace(
                self.pending, operation="field_burst", delay=0.25, reason="support_heal"
            )

    def continue_contact(self, scene, model, pair, trace):
        """Only bridge a briefly occluded tally inside a known ongoing fight."""
        if scene == "FIGHT":
            self.fight_seen = (pair[-1].session_id, pair[-1].captured_ns)
            return scene
        if scene != "UNKNOWN" or not self.combo or not self.fight_seen:
            self.fight_seen = None
            return scene
        a, b = pair
        session, at = self.fight_seen
        if (
            not session
            or session != a.session_id
            or session != b.session_id
            or a.frame_id + 1 != b.frame_id
            or not at < a.captured_ns < b.captured_ns
            or b.captured_ns - at > 2_100_000_000
            or b.captured_ns - a.captured_ns > 450_000_000
            or not all(model.match(f.pixels, "TIMER", 0.83) for f in pair)
        ):
            return scene
        slot = model.slot(a.pixels)
        if slot not in (1, 2, 3, 4) or slot != model.slot(b.pixels):
            return scene
        from visual_processing.games.combat_targets import observe
        from apps.genshin.aim import choose
        from apps.genshin.camera import bearing

        first, second = (observe("genshin", f.pixels) for f in pair)
        focus = choose(first.enemies, second.enemies)
        if not (
            focus and focus.band != "unknown" and focus.enemy.span >= 56 or bearing(first, second)
        ):
            return scene
        trace.append(
            "combat_continuity",
            basis="timer_slot_enemy",
            frame_id=b.frame_id,
            previous_ns=at,
            slot=slot,
            matched=focus.matched if focus else 0,
        )
        return "FIGHT"

    def tracked(self, model, pair, trace):
        """Called by both executors only on a verified live FIGHT pair."""
        self.target = None
        op, delay = self.propose(model, pair)
        if (
            not op
            or not self.pending
            or self.pending.reason not in ("combo", "rejoin", "slot_unknown", "finish_kicks")
        ):
            return op, delay
        if op in ("field_1", "field_2", "field_3", "field_4"):
            return op, delay
        # A missing number key forbids spending a skill, but does not
        # disable looking around. Keep the cover attack and cursor intact.
        steer_only = self.pending.reason == "slot_unknown"
        decision = self.targets.paired(pair, scene="FIGHT", planned=op, steer_only=steer_only)
        trace.append(
            "combat_target",
            frame_id=pair[-1].frame_id,
            planned=op,
            sights=[asdict(s) for s in self.targets.sights],
            impact=self.targets.pursuit.feedback if self.targets.sights else None,
            steer_only=steer_only,
            **decision.log(),
        )
        if decision.phase == "STOP":
            self.pending = None
            return None, None
        self.target = decision
        if decision.operation:
            # A turn or probe leaves the next skill and swap feedback intact.
            delay = 0.12 if decision.phase == "SEEK" else 0.16
            self.pending = replace(
                self.pending, operation=decision.operation, delay=delay, reason="target"
            )
            return decision.operation, delay
        return op, delay

    def sent(self, completed_ns):
        if self.target is not None:
            self.targets.sent(self.target, completed_ns)
            self.target = None
        if self.policy and self.pending:
            sent = (
                replace(self.pending, reason="combo")
                if self.pending.reason == "protect_slot"
                else self.pending
            )
            self.policy.sent(sent, completed_ns)
            if sent.reason == "ready_burst":
                self.burst_at[self.steps[sent.index][0]] = completed_ns
            if sent.reason == "finish_kicks":
                self.extra_kicks += 1
            elif sent.reason == "support_heal":
                self.support_at = completed_ns
            elif sent.operation == "field_4":
                self.extra_kicks = 0
            self.index, self.pending = self.policy.cursor, None

    def next(self, slot):
        if not self.steps:
            return None, None
        target, op, delay = self.steps[self.index]
        if slot != target and self.retries < 2:
            self.retries += 1
            return f"field_{target}", 0.22
        self.retries = 0
        self.index = (self.index + 1) % len(self.steps)
        if slot is not None and slot != target:
            # A blocked swap does not justify waiting in a live fight.
            return "field_attack", 0.13
        return op, delay


class Practice:
    """An isolated exit-only branch. No advisor, payment, journey or journal port."""

    def __init__(self, *, seek=True):
        self.seek = seek
        self.phase = "start"
        self.attempts = self.moves = self.scans = 0

    def advance(self, scene, cue=None):
        if scene in ("DOWN", "PAUSED", "LOOT") or self.phase == "done":
            raise Review("practice_interrupted")
        if self.phase == "start":
            if scene == "START" and self.attempts < 3:
                self.attempts += 1
                return "field_interact", None
            if scene == "FIGHT":
                self.phase = "combat"
        if self.phase == "combat":
            if scene == "FIGHT":
                return "rotate", None
            if scene == "CLEAR":
                self.phase = "seek" if self.seek else "leave"
        if self.phase in ("seek", "leave", "confirm"):
            if cue and cue.kind == "UNCLAIMED_EXIT":
                if self.phase != "confirm" or not cue.box:
                    raise Review("practice_unexpected_modal")
                self.phase = "return"
                return "click_element", cue.box
            if cue and cue.kind in ("TREE_MENU", "DOUBLE"):
                if self.phase != "seek":
                    raise Review("practice_unexpected_offer")
                self.phase = "leave"
                return "escape", None
            if scene == "CLEAR":
                if self.phase == "leave" or (
                    self.phase == "seek"
                    and (
                        self.moves - self.scans >= 16
                        or (cue and cue.kind == "SCAN" and self.scans >= 18)
                        or (cue and cue.kind == "IN_RANGE")
                    )
                ):
                    self.phase = "confirm"
                    return "escape", None
                if self.phase == "seek" and cue and cue.kind in ("SCAN", "TRUNK", "STAIRS"):
                    if cue.value not in (
                        "field_left",
                        "field_right",
                        "field_fine_left",
                        "field_fine_right",
                        "field_walk",
                    ):
                        raise Review("practice_unsafe_move")
                    self.moves += 1
                    self.scans += int(cue.kind == "SCAN")
                    return cue.value, None
        if self.phase == "return" and scene == "WORLD":
            self.phase = "done"
        return None, None
