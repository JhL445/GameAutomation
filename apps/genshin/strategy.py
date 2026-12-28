"""7.2 Chinese client. Build rules are proposals for fresh five-star drops only."""

VERSION = "7.2.0"
TARGET = "米提亚"
SOURCE = "training_plan"
DEFAULT = "逆悬的冰河"
FARM = "山风的荆冕"
SETS = {FARM: ("影中沉凝的幻灭", "天之美赐"), DEFAULT: ("血红之证", "炉火融炼之心")}
STAGES = {FARM: ("artifact", 40), DEFAULT: ("artifact", 40)}
SLOTS = ("生之花", "死之羽", "时之沙", "空之杯", "理之冠")
PERCENT = {"hp%", "atk%", "def%"}
ELEMENTS = {"pyro", "cryo", "electro", "dendro", "hydro", "geo", "anemo", "physical"}
LEGAL = (
    {"hp"},
    {"atk"},
    PERCENT | {"em", "er"},
    PERCENT | ELEMENTS | {"em"},
    PERCENT | {"em", "cr", "cd", "heal"},
)
SUBS = PERCENT | {"hp", "atk", "def", "cr", "cd", "em", "er"}
# Sands, goblet, circlet. Companions have their own baseline.
MAINS = {
    "影中沉凝的幻灭": ({"em"}, {"em"}, {"em", "cd"}),
    "天之美赐": ({"er", "atk%"}, {"atk%"}, {"cr", "atk%"}),
    "血红之证": ({"atk%", "em"}, {"atk%", "pyro", "em"}, {"cr", "cd", "em"}),
    "炉火融炼之心": ({"er", "em"}, {"em"}, {"cr", "em"}),
}


def preferred(target):
    if type(target.get("count")) is not int or target.get("count") != 1:
        return None
    mats = target.get("materials")
    if not isinstance(mats, list) or len(mats) != 3:
        return None
    if all(
        isinstance(row, list)
        and len(row) == 2
        and all(type(v) is int for v in row)
        and row[0] >= row[1] > 0
        for row in mats
    ):
        return FARM
    return None


def grade(item, *, rules=None):
    series, slot, main = item.get("set"), item.get("slot"), item.get("main")
    if slot not in SLOTS or not isinstance(main, str):
        return "review", "slot_or_stat"
    i = SLOTS.index(slot)
    if main not in LEGAL[i]:
        return "review", "impossible_main"
    if rules is None and series not in MAINS:
        return "review", "unknown_set"
    if rules is None and i >= 2 and main not in MAINS[series][i - 2]:
        return "discard", "wrong_main"
    subs = item.get("subs")
    if (
        not isinstance(subs, list)
        or len(subs) not in (3, 4)
        or not all(isinstance(s, str) for s in subs)
    ):
        return "review", "incomplete_subs"
    stats = set(subs)
    if len(stats) != len(subs) or main in stats or not stats <= SUBS:
        return "review", "conflicting_subs"
    if rules is not None:
        from apps.gear_advice import score

        if (
            type(item.get("level")) is not int
            or item["level"] != 0
            or item.get("rarity") != 5
            or item.get("mark") != "new"
            or item.get("equipped") is not False
            or item.get("verified") is not True
        ):
            return "review", "unverified_identity"
        if item.get("preview") is not None and (
            len(stats) != 3
            or not isinstance(item["preview"], str)
            or item["preview"] not in SUBS - stats - {main}
        ):
            return "review", "conflicting_preview"
        return score(rules.get(series), slot, main, stats, fixed=i < 2)
    if "preview" not in item:
        return "review", "unknown_preview"
    preview = item["preview"]
    if len(subs) == 3:
        if not isinstance(preview, str) or preview not in SUBS or preview in stats | {main}:
            return "review", "missing_fourth"
        return "discard", "three_initial_lines"
    if preview is not None:
        return "review", "conflicting_preview"
    core = {"cr", "cd", "em"}
    good = core | {"atk%", "er"}
    if series == "天之美赐":
        core = {"er", "atk%", "cr"}
    elif series == "血红之证":
        core = {"cr", "cd", "atk%"}
    if core - {main} <= stats <= good:
        return "lock", "four_effective"
    return "discard", "not_perfect"


def next_step(s):
    count = s.get("commission_rewards")
    bonus = s.get("bonus_claimed")
    if type(count) is not int or not 0 <= count <= 4 or type(bonus) is not bool:
        return "inspect_commissions"
    if count == 4:
        if not bonus:
            return "claim_bonus"
        return "finish" if s.get("complete") is True else "inspect_commissions"
    if bonus:
        return "inspect_commissions"
    if s.get("claimable") is True:
        return "claim_commissions"
    progress = s.get("resin_progress")
    if type(progress) is not int or not 0 <= progress < 120 or s.get("claimable") is not False:
        return "inspect_commissions"
    points = s.get("long_term_points")
    if type(points) not in (int, float) or not (120 - progress) / 30 <= points < 1e6:
        return "inspect_points"
    return "challenge"
