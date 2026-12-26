"""Shared domain policy for ordinary runs and single-run no-resin practice."""

from dataclasses import replace

from apps.combo_library import CATALOG, Battle, Unavailable, formation_combo, party_rotation, select
from apps.human_rotation import Feedback
from apps.field_routine import Review
from ext_intf.control import PULSED
from visual_processing.games.genshin_domain import current_party, protect_rotation, tree_direction
from visual_processing.games.genshin_rewards import agree


def paired(frames, reader):
    return agree(*(reader(f.pixels) for f in frames))


def approach(model, pair, index):
    return paired(pair, lambda im: tree_direction(model, im, index))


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
        self.version, self.domain = version, domain
        self.practice = practice
        self.combo = None
        self.index = self.retries = 0
        self.preparations = 0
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
            and self.pending.operation in PULSED["genshin"]
            and self.pending.reason == "combo"
        ):
            # Skip a vulnerable hold only to the next swap *in this lineup*.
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
        if self.single_taps and self.pending.operation in PULSED["genshin"]:
            # Preserve the cursor, swap feedback and original evidence.
            self.pending = replace(self.pending, operation="field_attack", delay=0.15)
        return self.pending.operation, self.pending.delay

    def sent(self, completed_ns):
        if self.policy and self.pending:
            sent = (
                replace(self.pending, reason="combo")
                if self.pending.reason == "protect_slot"
                else self.pending
            )
            self.policy.sent(sent, completed_ns)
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
        self.attempts = self.moves = 0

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
                    self.phase == "seek" and (self.moves >= 18 or (cue and cue.kind == "IN_RANGE"))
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
                    return cue.value, None
        if self.phase == "return" and scene == "WORLD":
            self.phase = "done"
        return None, None
