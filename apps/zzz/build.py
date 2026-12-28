"""Reviewed ZZZ-only farming decisions. Never dismantle or change existing gear."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Plan:
    target: str
    stage: str
    cost: int
    kind: str
    leader: str


SUNBRINGER = Plan("挽昼", "扈从与私兵", 60, "disc", "蕾米埃尔")


def choose(target, stage, energy, leader, *, completed, refine=False):
    if completed and not refine:
        return None
    if (
        (target, stage, leader) == (SUNBRINGER.target, SUNBRINGER.stage, SUNBRINGER.leader)
        and type(energy) is int
        and energy >= SUNBRINGER.cost
    ):
        return SUNBRINGER
    return None


# Semantic fields for a verified Lv0 S disc. Main stat cannot repeat as a substat.
FIXED = {1: {"hp"}, 2: {"atk"}, 3: {"def"}}
MAINS = {
    "star": {**FIXED, 4: {"cr"}, 5: {"fire", "def%"}, 6: {"def%"}},
    "wing": {**FIXED, 4: {"cr"}, 5: {"fire", "atk%", "pen%"}, 6: {"impact", "regen"}},
}
CORE = {"star": {"cr", "cd", "def%"}, "wing": {"cr", "cd", "atk%"}}
GOOD = {"star": CORE["star"] | {"def", "pen"}, "wing": CORE["wing"] | {"atk", "pen"}}
KNOWN = set.union(*GOOD.values()) | {"hp", "hp%", "ap"}
VARIABLE = {
    4: {"hp%", "atk%", "def%", "cr", "cd", "ap"},
    5: {"hp%", "atk%", "def%", "pen%", "fire", "ice", "physical", "electric", "ether"},
    6: {"hp%", "atk%", "def%", "impact", "regen", "mastery"},
}


def evaluate(plan, disc=None, *, slot=None, main=None, subs=None, rules=None):
    if plan.kind == "material":
        return "skip"
    if (
        plan != SUNBRINGER
        or disc is None
        or disc.mark != "new"
        or disc.series not in MAINS
        or disc.lines not in (3, 4)
    ):
        return "review"
    rule = rules.get(disc.series) if isinstance(rules, dict) else None
    if rules is not None and not isinstance(rule, dict):
        return "review"
    if disc.lines == 3:
        if rule and (rule["three"] == "review" or rule.get("hold_if") and not subs):
            return "review"
        if not rule or not rule.get("hold_if"):
            return "discard"
    if type(slot) is not int or slot not in MAINS[disc.series]:
        return "review"
    if main not in FIXED.get(slot, VARIABLE.get(slot, set())):
        return "review"
    allowed = rule["main"][str(slot)] if rule and slot > 3 else MAINS[disc.series][slot]
    if main not in allowed and not (rule and rule.get("hold_if")):
        return "discard"
    if (
        not isinstance(subs, (list, tuple))
        or len(subs) != disc.lines
        or not all(isinstance(stat, str) for stat in subs)
        or len(set(subs)) != disc.lines
        or main in subs
        or not set(subs) <= KNOWN
    ):
        return "review"
    if rule:
        from apps.gear_advice import score

        return score(rule, str(slot), main, subs, fixed=slot in FIXED)[0]
    if CORE[disc.series] - {main} <= set(subs) <= GOOD[disc.series]:
        return "lock"
    return "discard"
