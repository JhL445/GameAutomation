"""Wuthering Waves character techniques learned from the L1 tacet and boss runs."""

from dataclasses import dataclass, field, replace
from itertools import groupby

from apps.combo_library import ASH_TEAM
from apps.party import Character, TeamPlan


class Resonator(Character):
    cue_index = None

    def hold(self, rows):
        return rows

    def taps(self, previous, key, style):
        return "wu_flurry"

    def compile_moves(self, key, style):
        if style not in ("cadence", "flurry", "adaptive", "macro"):
            raise ValueError("unknown tacet style")
        adaptive = style in ("adaptive", "macro")
        expanded = []
        for op, group in groupby(self.moves(key), key=lambda row: row[0]):
            rows = list(group)
            expanded.extend(self.hold(rows) if op == "field_heavy" else rows)
        if style == "cadence":
            return expanded
        result = []
        for op, group in groupby(expanded, key=lambda row: row[0]):
            rows = list(group)
            if op != "field_attack":
                result.extend(rows)
                continue
            previous = result[-1][0] if result else None
            gesture = self.taps(previous, key, style)
            if gesture is not None:
                count = 1 if adaptive else min(3, (len(rows) + 1) // 2)
                result.extend([(gesture, 0.16)] * count)
        return result

    def adjust(self, move, cue):
        return move

    def sent(self, move):
        """Only a delivered move can update a character's local cooldown flags."""


@dataclass
class Xin(Resonator):
    name = "心"
    cue_index = 1
    prepared_form: bool = field(default=False, init=False)

    def hold(self, rows):
        # The recording encoded one long press as two heavy observations.
        if len(rows) == 2:
            return [("wu_charge", 0.14)]
        return [("field_attack", 0.16)] if len(rows) == 1 else rows

    def taps(self, previous, key, style):
        if style == "macro":
            return "wu_pair" if previous is None and key.endswith(":0") else "wu_series"
        return "wu_flurry"

    def compile_moves(self, key, style):
        moves = super().compile_moves(key, style)
        if (
            style in ("adaptive", "macro")
            and key == "wuthering.tacet.l1:1"
            and moves
            and moves[-1][0] == "wu_charge"
        ):
            # The last hold is the start of the next cycle in this demonstration.
            moves = moves[:-1]
        return moves

    def adjust(self, move, cue):
        if move.operation == "wu_charge" and cue == "blue_form" and not self.prepared_form:
            return replace(move, operation="field_echo", delay=0.45, reason="prepare_form")
        return move

    def sent(self, move):
        if move.operation[-1].isdigit():
            self.prepared_form = False
        elif move.reason == "prepare_form":
            self.prepared_form = True


@dataclass
class Suoming(Resonator):
    name = "锁暝"
    cue_index = 2
    used_e: bool = field(default=False, init=False)
    delayed_q: bool = field(default=False, init=False)

    def taps(self, previous, key, style):
        if style in ("adaptive", "macro") and previous == "field_burst":
            return None  # R flows directly into the next teammate.
        return "wu_flurry"

    def adjust(self, move, cue):
        if move.operation == "field_echo" and cue in ("dark_q", "dark_q_only"):
            if not self.used_e and cue == "dark_q":
                return replace(move, operation="field_skill", delay=0.35, reason="charge_second")
            return replace(move, operation="wu_flurry", delay=0.16, reason="defer_q")
        if self.delayed_q and cue == "lit_q" and move.operation == "wu_flurry":
            return replace(move, operation="field_echo", delay=0.46, reason="late_q")
        return move

    def sent(self, move):
        if move.operation[-1].isdigit():
            self.used_e = self.delayed_q = False
        elif move.reason == "charge_second":
            self.used_e = True
        elif move.reason in ("defer_q", "late_q"):
            self.delayed_q = move.reason == "defer_q"


class Lili(Resonator):
    name = "莉莉"

    def hold(self, rows):
        return [("wu_sustain", 0.14)] if len(rows) == 2 else rows

    def taps(self, previous, key, style):
        if style == "macro":
            if previous is None:
                return "wu_pair"
            if previous == "field_skill":
                return "wu_link"
        return "wu_flurry"

    def relay(self, steps, cursor):
        """Only skip optional taps, and only up to this turn's verified switch."""
        for index in range(cursor, len(steps)):
            _, source, op, delay = steps[index]
            if source != self.slot:
                break
            if op in ("field_1", "field_2", "field_3") and op != f"field_{source}":
                return index, op, delay
            if op != "wu_flurry":
                break


CHARACTERS = {cls.name: cls for cls in (Xin, Suoming, Lili)}


def resonator_party(source, battle, *, style="raw", start_slot=None):
    if source.battle.game != "wuthering" or source.battle.slots != ASH_TEAM:
        raise ValueError("unverified resonators")
    if style != "raw" and source.id != "wuthering.tacet.l1":
        raise ValueError("only tacet intervals have calibrated holds")
    return TeamPlan.from_demo(source, CHARACTERS).bind(battle, style=style, start_slot=start_slot)
