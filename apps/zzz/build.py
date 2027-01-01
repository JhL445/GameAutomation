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
CORE = {"star": {"cr", "cd"}, "wing": {"cr", "cd"}}
GOOD = {
    "star": CORE["star"] | {"def%", "def", "pen"},
    "wing": CORE["wing"] | {"atk%", "atk", "pen"},
}
KNOWN = set.union(*GOOD.values()) | {"hp", "hp%", "ap"}
VARIABLE = {
    4: {"hp%", "atk%", "def%", "cr", "cd", "ap"},
    5: {"hp%", "atk%", "def%", "pen%", "fire", "ice", "physical", "electric", "ether"},
    6: {"hp%", "atk%", "def%", "impact", "regen", "mastery"},
}


def assess(plan, disc=None, *, slot=None, main=None, subs=None, rules=None):
    if plan.kind == "material":
        return "skip", "material"
    if (
        plan != SUNBRINGER
        or disc is None
        or disc.mark != "new"
        or disc.series not in MAINS
        or disc.lines not in (3, 4)
    ):
        return "review", "unverified_disc"
    from apps.gear_advice import discs, score

    if rules is None:
        rules = discs()["preset"]
    rule = rules.get(disc.series) if isinstance(rules, dict) else None
    if (
        type(slot) is not int
        or slot not in MAINS[disc.series]
        or not isinstance(main, str)
        or main not in FIXED.get(slot, VARIABLE.get(slot, set()))
        or not isinstance(subs, (list, tuple))
        or len(subs) != disc.lines
        or not all(isinstance(stat, str) and stat in KNOWN for stat in subs)
        or len(set(subs)) != disc.lines
        or main in subs
    ):
        return "review", "unreadable"
    if not isinstance(rule, dict):
        return "review", "policy_hold" if rule == "review" else "no_criteria"
    return score(rule, str(slot), main, subs, fixed=slot in FIXED)


def evaluate(plan, disc=None, **kwargs):
    return assess(plan, disc, **kwargs)[0]
