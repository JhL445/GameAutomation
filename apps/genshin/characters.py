"""Personal techniques learned on Steel. Domains and tree navigation are independent."""

from dataclasses import dataclass, field, replace
from itertools import groupby

from apps.combo_library import STEEL_TEAM
from apps.party import Character, TeamPlan
from visual_processing.games import genshin_domain as vp


@dataclass
class Adventurer(Character):
    attack = "gi_pair"
    burst_icon = None  # Template index, independent of the live roster position.
    burst_at: int | None = field(default=None, init=False)

    def compile_moves(self, key, style):
        if style != "macro":
            raise ValueError("unknown Genshin gesture style")
        result = []
        for op, group in groupby(self.moves(key), key=lambda row: row[0]):
            rows = list(group)
            if op == "field_attack":
                result.append((self.attack, 0.08))
            elif op == "field_heavy":
                result.append(self.charge(result, rows))
            else:
                result.extend(rows)
        return tuple(result)

    def charge(self, preceding, rows):
        raise ValueError("untrained heavy attack")

    def before_swap(self, move, pair, *, daily, macro, single_taps, lead):
        if not daily or self.burst_icon is None:
            return move
        if self.burst_at is not None and pair[-1].captured_ns - self.burst_at < 12_000_000_000:
            return move
        if all(
            vp.lit_party_burst(f.pixels, self.burst_icon) and (vp.health_ink(f.pixels) or 0) >= 0.56
            for f in pair
        ):
            return replace(move, operation="field_burst", delay=0.32, reason="ready_burst")
        return move

    def sent(self, move, completed_ns):
        if move.operation == "field_burst":
            self.burst_at = completed_ns


class Mavuika(Adventurer):
    name = "玛薇卡"
    attack = "gi_triple"

    def charge(self, preceding, rows):
        if len(rows) != 2 or not preceding or preceding[-1][0] != "field_burst":
            raise ValueError("unverified charge without burst")
        return "gi_charge", 0.10


@dataclass
class Xilonen(Adventurer):
    name = "希诺宁"
    attack = "gi_series"
    burst_icon = 2
    kicks: int = field(default=0, init=False)

    def before_swap(self, move, pair, *, daily, macro, single_taps, lead):
        if daily:
            return super().before_swap(
                move, pair, daily=daily, macro=macro, single_taps=single_taps, lead=lead
            )
        # Extra kicks are a practice-only experiment. Do not advance the swap.
        if not macro or not all((vp.health_ink(f.pixels) or 0) >= 0.56 for f in pair):
            return move
        elapsed = None if self.burst_at is None else pair[-1].captured_ns - self.burst_at
        if elapsed is not None and elapsed < 4_000_000_000:
            return move
        if not single_taps and self.kicks < 2 and all(vp.sampler_open(f.pixels) for f in pair):
            return replace(move, operation="gi_triple", delay=0.14, reason="finish_kicks")
        if (elapsed is None or elapsed > 15_000_000_000) and all(
            vp.support_ready(f.pixels, lead) for f in pair
        ):
            return replace(move, operation="field_burst", delay=0.25, reason="support_heal")
        return move

    def sent(self, move, completed_ns):
        super().sent(move, completed_ns)
        if move.reason == "finish_kicks":
            self.kicks += 1
        elif move.operation in ("field_1", "field_2", "field_3", "field_4"):
            self.kicks = 0


class Anastasia(Adventurer):
    name = "安娜丝塔夏"
    burst_icon = 3


class Mitiya(Adventurer):
    name = "米提亚"
    burst_icon = 4


CHARACTERS = {cls.name: cls for cls in (Mavuika, Xilonen, Anastasia, Mitiya)}


def steel_party(source, battle, *, macro=False, start_slot=None):
    """Bind by character, respecting the observed order rather than the training keys."""
    if source.battle.game != "genshin" or source.battle.slots != STEEL_TEAM:
        raise ValueError("unverified steel roster")
    plan = TeamPlan.from_demo(source, CHARACTERS)
    if macro:
        # Preserve the reviewed L1 intervals. A changed demonstration needs
        # recalibration before it can authorize a sustained gesture.
        if source.id != "genshin.steel.l1":
            raise ValueError("unverified steel demonstration")
        by_name = {actor.identity: actor for actor in plan.characters}
        for turn in plan.turns:
            actor = by_name[turn.actor]
            ops = [op for op, _ in actor.moves(turn.routine)]
            if turn.switch_delay is None:
                if not isinstance(actor, Mavuika) or ops != [
                    "field_burst",
                    "field_heavy",
                    "field_heavy",
                    "field_skill",
                ]:
                    raise ValueError("steel finisher changed")
            elif (
                len(ops) < 2
                or ops[0] != "field_skill"
                or any(op != "field_attack" for op in ops[1:])
            ):
                raise ValueError("steel opening changed")
    return plan.bind(battle, style="macro" if macro else "raw", start_slot=start_slot)


def estimate_health(pair, active):
    """Fast bars for telemetry only. Keep the existing paired OCR gate for low-HP swaps."""
    if active not in (1, 2, 3, 4) or any(
        getattr(f.pixels, "shape", ())[:2] != (1080, 1920) for f in pair
    ):
        return {}

    def level(image, slot):
        if active != slot:
            return vp.bench_percent(image, slot)
        ink = vp.health_ink(image)
        return round(ink * 100) if ink else None

    levels = []
    for slot in range(1, 5):
        a, b = (level(f.pixels, slot) for f in pair)
        levels.append(b if a and b and abs(a - b) <= 6 else None)
    return {
        "percentages": levels,
        "slots": ["unknown" if n is None else "low" if n < 55 else "ok" for n in levels],
    }
