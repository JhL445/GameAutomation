"""Turn a recorded team rotation into reusable character moves and a switch order."""

from dataclasses import asdict, dataclass, field, replace
from typing import ClassVar

from apps.combo_library import Battle, Combo
from apps.human_rotation import DAMAGE

Moves = tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class Turn:
    """Switch timing belongs to the team, never to a character's attack list."""

    actor: str
    routine: str
    switch_delay: float | None


@dataclass(frozen=True)
class Segment:
    start: int
    stop: int  # Exclusive, includes the switch command when present.
    routine: str
    next_slot: int | None


@dataclass
class Character:
    """One character, potentially used in multiple lineups and multiple turns."""

    identity: str | None
    routines: dict[str, Moves] = field(default_factory=dict)
    slot: int = 0
    segments: tuple[Segment, ...] = ()
    health: str = "unknown"
    hp_percent: int | None = None
    last_hp: int | None = field(default=None, init=False)
    last_hp_frame: int | None = field(default=None, init=False)
    name: ClassVar[str | None] = None

    def moves(self, key: str) -> Moves:
        return self.routines[key]

    def compile_moves(self, key, style):
        """Transform personal actions only. The team owns every swap."""
        return self.moves(key)

    def opener(self, key, state):
        """Optionally replace a move sequence with a game-specific feedback policy."""
        return

    def at_slot(self, slot):
        # Never copy another fight's HP or switch index into a new instance.
        return replace(
            self,
            slot=slot,
            routines=self.routines.copy(),
            segments=(),
            health="unknown",
            hp_percent=None,
        )

    def snapshot(self):
        return {
            "slot": self.slot,
            "identity": self.identity,
            "name": self.name,
            "segments": [asdict(s) for s in self.segments],
            "health": self.health,
            "hp_percent": self.hp_percent,
            "last_hp": self.last_hp,
            "last_hp_frame": self.last_hp_frame,
        }


class RecordedCharacter(Character):
    """A reviewed portrait with demonstrated moves and no hand-written special skill."""


@dataclass(frozen=True)
class TeamPlan:
    """Reusable character prototypes plus a team-specific sequence of turns."""

    game: str
    name: str
    characters: tuple[Character, ...]
    turns: tuple[Turn, ...]
    evidence: str
    source_version: str | None = None
    # A short supervised fragment may stop immediately after a switch.
    terminal: str | None = None

    @classmethod
    def from_demo(cls, source: Combo, types=None):
        """Split a verified demonstration by switch boundaries, preserving every delay."""
        roster = source.battle.slots
        if (
            not source.steps
            or source.finisher
            or not all(roster)
            or len(set(roster)) != len(roster)
            or source.battle.mode != "standard"
        ):
            raise ValueError("invalid combat demonstration")
        members = tuple((types or {}).get(key, RecordedCharacter)(key) for key in roster)
        turns, actions = [], []
        allowed = (*DAMAGE, "field_echo") if source.battle.game == "wuthering" else DAMAGE
        expected = source.battle.opener
        for i, step in enumerate(source.steps):
            if len(step) != 4:
                raise ValueError("expected a slot-conditioned step")
            scene, slot, op, delay = step
            if (
                scene != "FIGHT"
                or type(slot) is not int
                or not 1 <= slot <= len(roster)
                or slot != expected
            ):
                raise ValueError("unexpected actor")
            if (
                not isinstance(op, str)
                or not isinstance(delay, (int, float))
                or not 0.08 <= delay <= 1
            ):
                raise ValueError("invalid demonstration action")
            actor = members[slot - 1]
            switch = op.removeprefix("field_")
            if switch.isdecimal():
                expected = int(switch)
                if not 1 <= expected <= len(roster) or op != f"field_{expected}":
                    raise ValueError("invalid switch")
            else:
                if op not in allowed:
                    raise ValueError("expected primitive combat input")
                actions.append((op, delay))
                if i + 1 < len(source.steps):
                    continue
            key = f"{source.id}:{len(actor.routines)}"
            actor.routines[key] = tuple(actions)
            turns.append(Turn(actor.identity, key, delay if switch.isdecimal() else None))
            actions.clear()
        terminal = roster[expected - 1] if expected != source.battle.opener else None
        return cls(
            source.battle.game,
            source.id,
            members,
            tuple(turns),
            source.evidence,
            source.battle.version,
            terminal,
        )

    def with_member(self, old: str, new: Character, *, turns, name, evidence):
        """Replace one role and its team axis without sharing any live observations."""
        keys = {actor.identity for actor in self.characters}
        if old not in keys or not new.identity or new.identity in keys:
            raise ValueError("invalid substitution")
        return replace(
            self,
            name=name,
            evidence=evidence,
            terminal=None,
            characters=tuple(new if actor.identity == old else actor for actor in self.characters),
            turns=tuple(turns),
        )

    def bind(self, battle: Battle, *, style="raw", start_slot=None):
        """Compile independently verified identities into this fight's physical keys."""
        slots = battle.slots
        by_id = {c.identity: c for c in self.characters}
        if (
            battle.game != self.game
            or not (
                battle.mode == "standard" or (self.game == "wuthering" and battle.mode == "main")
            )
            or not self.turns
            or not all(slots)
            or len(by_id) != len(self.characters)
            or len(set(slots)) != len(slots)
            or set(slots) != set(by_id)
        ):
            raise ValueError("unverified party")
        party = PartyState(self.game, len(slots))
        party.members = tuple(by_id[key].at_slot(n) for n, key in enumerate(slots, 1))
        actors = {m.identity: m for m in party.members}
        permitted = (*DAMAGE, "field_echo") if self.game == "wuthering" else DAMAGE
        turns = self.turns
        if start_slot is not None:
            if type(start_slot) is not int or not 1 <= start_slot <= len(slots) or self.terminal:
                raise ValueError("invalid opening")
            pos = next(
                (i for i, t in enumerate(turns) if t.actor == slots[start_slot - 1]),
                None,
            )
            if pos is None:
                raise ValueError("no segment for opener")
            turns = turns[pos:] + turns[:pos]
        # Only character compilers may emit bounded gestures, never navigation,
        # interaction or a switch. The recorded input itself stays a primitive.
        if style != "raw":
            permitted += {
                "genshin": ("gi_pair", "gi_triple", "gi_series", "gi_charge"),
                "wuthering": (
                    "wu_pair",
                    "wu_flurry",
                    "wu_series",
                    "wu_charge",
                    "wu_link",
                    "wu_sustain",
                ),
            }.get(self.game, ())
        steps = []
        for i, turn in enumerate(turns):
            actor = actors[turn.actor]
            start = len(steps)
            actions = (
                actor.moves(turn.routine)
                if style == "raw"
                else actor.compile_moves(turn.routine, style)
            )
            for op, delay in actions:
                if op not in permitted or not 0.08 <= delay <= 1:
                    raise ValueError("character move must be a bounded combat action")
                steps.append(("FIGHT", actor.slot, op, delay))
            next_slot = None
            following = (
                turns[i + 1].actor if i + 1 < len(turns) else self.terminal or turns[0].actor
            )
            if turn.switch_delay is not None:
                if not 0.08 <= turn.switch_delay <= 1:
                    raise ValueError("invalid swap delay")
                next_slot = actors[following].slot
                steps.append(("FIGHT", actor.slot, f"field_{next_slot}", turn.switch_delay))
            elif following != turn.actor:
                raise ValueError("missing team switch")
            actor.segments += (Segment(start, len(steps), turn.routine, next_slot),)
        if not 1 <= len(steps) <= 64 or not any(step[2] in permitted for step in steps):
            raise ValueError("empty or oversized rotation")
        party.combo = Combo(
            self.name,
            replace(battle, opener=steps[0][1]),
            tuple(steps),
            self.evidence,
            approved=False,
        )
        party.source_version = self.source_version
        return party


class PartyState:
    """A single session's live HUD. No health is inferred from a switch receipt."""

    def __init__(self, game: str, size: int):
        self.game = game
        self.members = tuple(Character(None, slot=n) for n in range(1, size + 1))
        self.combo = self.source_version = None
        self.health = None
        self.session_id = self.frame_id = self.captured_ns = self.active_slot = None

    def observe(self, frame, active_slot, health):
        """Only accept newer observations. A faded bar invalidates the old reading."""
        if self.session_id is not None and (
            self.session_id != frame.session_id
            or self.frame_id >= frame.frame_id
            or self.captured_ns >= frame.captured_ns
        ):
            return False
        self.session_id, self.frame_id = frame.session_id, frame.frame_id
        self.captured_ns = frame.captured_ns
        self.active_slot = (
            active_slot
            if type(active_slot) is int and 1 <= active_slot <= len(self.members)
            else None
        )
        self.health = health
        slots = health.get("slots", ())
        levels = health.get("percentages", ())
        for i, member in enumerate(self.members):
            member.health = slots[i] if len(slots) == len(self.members) else "unknown"
            member.hp_percent = (
                levels[i]
                if len(levels) == len(self.members) and member.health != "unknown"
                else None
            )
            if member.hp_percent is not None:
                member.last_hp, member.last_hp_frame = member.hp_percent, self.frame_id
        return True

    def record(self, index):
        """Compact observation for an action trace, separate from the input receipt."""
        return {
            **self.step(index),
            "observed_slot": self.active_slot,
            "hp_percent": [c.hp_percent for c in self.members],
            "hp_frame": self.frame_id,
            "source_version": self.source_version,
            "last_hp": [(c.last_hp, c.last_hp_frame) for c in self.members],
        }

    def opening(self, state):
        lead = self.members[self.combo.battle.opener - 1]
        first = lead.segments[0]
        if first.next_slot and first.stop > 1:
            special = lead.opener(first.routine, state)
            if special is not None:
                return special, first.stop - 1
        return None, None

    def moves_for(self, identity):
        """Return all segments in rotation order, not just the first visit."""
        member = next((m for m in self.members if m.identity == identity), None)
        if member is None or self.combo is None:
            return ()
        return tuple(self.combo.steps[s.start : s.stop] for s in member.segments)

    def step(self, index):
        """Link a planned step to its owner and successor, even on a rejoin."""
        slot = self.combo.steps[index][1]
        owner = self.members[slot - 1]
        segment = next(s for s in owner.segments if s.start <= index < s.stop)
        return {
            "owner": owner.identity,
            "routine": segment.routine,
            "segment": segment.start,
            "next_slot": segment.next_slot,
            "next_member": self.members[segment.next_slot - 1].identity
            if segment.next_slot
            else None,
        }

    def snapshot(self):
        return {
            "game": self.game,
            "combo": self.combo.id if self.combo else None,
            "session_id": self.session_id,
            "frame_id": self.frame_id,
            "captured_ns": self.captured_ns,
            "active_slot": self.active_slot,
            "members": [m.snapshot() for m in self.members],
        }
