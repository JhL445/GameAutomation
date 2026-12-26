"""Small, slot-conditioned imitation policy. This module never issues inputs."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path

from visual_processing.games.human_cues import ROOT as MODELS

DAMAGE = ("field_attack", "field_skill", "field_heavy", "field_burst")
# Only compiled segments can contain these. Never accept a native macro
# from a model file, and never rejoin directly on a long hold or ultimate.
REJOIN = DAMAGE[:3] + (
    "gi_pair",
    "gi_triple",
    "gi_series",
    "wu_pair",
    "wu_series",
    "wu_link",
    "wu_flurry",
)


def read_combo(key, battle, directory=None):
    from apps.combo_library import Combo

    p = Path(directory or MODELS) / battle.game / (key + ".json")
    try:
        row = json.loads(p.read_text(encoding="utf-8"))
        if (
            row["schema"] != 1
            or row["battle"] != {**asdict(battle), "slots": list(battle.slots)}
            or not 3 <= len(row["steps"]) <= 64
        ):
            return None
        slots = range(1, len(battle.slots) + 1)
        allowed = set(DAMAGE) | {f"field_{i}" for i in slots}
        if battle.game == "wuthering":
            allowed.add("field_echo")
        expected = battle.opener
        steps = []
        for slot, op, delay in row["steps"]:
            if (
                type(slot) is not int
                or slot != expected
                or op not in allowed
                or type(delay) not in (int, float)
                or not 0.08 <= delay <= 1.0
            ):
                return None
            steps.append(("FIGHT", slot, op, delay))
            if op[-1].isdigit():
                expected = int(op[-1])
        if expected != battle.opener or not any(s[2] in DAMAGE for s in steps):
            return None
        return Combo(
            f"{battle.game}.{key}.l1",
            battle,
            tuple(steps),
            "human demonstration, local fit v1, pending client verification",
            approved=False,
        )
    except (OSError, KeyError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Action:
    operation: str
    delay: float
    reason: str
    index: int


class Feedback:
    """Use the observed slot after every action. Only sent actions consume a step."""

    def __init__(self, combo):
        self.combo = combo
        self.cursor = 0
        self.tries = self.cover = 0
        self.last = self.switched = None
        self.source = None

    def propose(self, slot, now):
        if self.last is not None and now <= self.last:
            return None
        steps = self.combo.steps
        index = self.cursor
        target = steps[index][1]
        # Caller has already verified a fight. Hidden HUD/animation is handled
        # by the caller, an unreadable *slot* alone permits basic attacks only.
        if type(slot) is not int or not 1 <= slot <= len(self.combo.battle.slots):
            return Action("field_attack", 0.16, "slot_unknown", index)
        if slot != target:
            # If the pair shows a *third* character after a switch, the team
            # changed slots successfully but took another branch. Rejoin it now.
            changed = self.source is not None and slot != self.source
            if not changed and self.switched is not None and now - self.switched < 850_000_000:
                return Action("field_attack", 0.15, "cover_swap", index)
            if not changed and self.tries < 2:
                return Action(
                    f"field_{target}",
                    0.21,
                    "retry_swap"
                    if self.tries
                    else "restore_opener"
                    if not self.cursor
                    else "restore_slot",
                    index,
                )
            # Choose the nearest segment for the character actually on screen.
            # Never borrow an ultimate from the missing character's rotation.
            for offset in range(1, len(steps) + 1):
                j = (index + offset) % len(steps)
                if steps[j][1] == slot and steps[j][2] in REJOIN:
                    return Action(*steps[j][2:], "rejoin", j)
            return Action(
                "field_skill" if self.cover % 4 == 3 else "field_attack",
                0.18,
                "cover_unseen",
                index,
            )
        return Action(*steps[index][2:], "combo", index)

    def sent(self, move, completed_ns):
        if self.last is not None and completed_ns <= self.last:
            raise ValueError("stale combat receipt")
        self.last = completed_ns
        if move.reason in ("cover_swap", "cover_unseen", "slot_unknown"):
            self.cover += 1
            if self.cover >= 6 and move.reason == "cover_unseen":
                self.tries = self.cover = 0
                self.source = None
            return
        self.cover = 0
        if move.reason in ("combo", "rejoin"):
            self.cursor = (move.index + 1) % len(self.combo.steps)
            self.tries, self.switched, self.source = 0, None, None
        if move.operation[-1].isdigit():
            if move.reason == "combo":
                self.source = self.combo.steps[move.index][1]
            self.tries += 1
            self.switched = completed_ns
