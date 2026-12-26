"""4.0 Chinese UHD. The game manages echo marks. Only select a farming route here."""

VERSION = "4.0.0"
TARGET = "莉莉"
SOURCE = "training_target"
DEFAULT = "余烬终课"
FARM = "沉心域无音区"
TARGET_SET = "茜染怀想之花"
STAGES = {FARM: ("echo", 60), DEFAULT: ("material", 40)}


def live_routes():
    """Only routes supported by the live travel, battle and receipt adapter."""
    from apps.field_match import STAGES as calibrated

    from apps.combo_library import HUMAN, demonstrated
    from visual_processing.games.human_cues import available

    stage = calibrated["wuthering", "DOMAIN"][0]
    routes = {stage: STAGES[stage][1]}
    if (
        HUMAN["tacet"].version == VERSION
        and HUMAN["tacet"].stage == FARM
        and demonstrated(HUMAN["tacet"])
        and available("wuthering")
    ):
        routes[FARM] = STAGES[FARM][1]
    return routes


def candidates(available=None):
    """Always reconstruct the echo candidate, including for material-only archives."""
    from apps.field_policy import RULES

    available = live_routes() if available is None else available
    return [
        dict(
            stage=stage,
            cost=cost,
            rules=RULES,
            executable=type(available.get(stage)) is int and available[stage] == cost,
        )
        for stage, (_, cost) in STAGES.items()
    ]


def tacet_name(name):
    """Name syntax is not evidence of admission. Entry rechecks the live row."""
    import re

    return isinstance(name, str) and bool(re.fullmatch(r"[\u4e00-\u9fff·]{2,12}无音区", name))


def stage_unit(stage):
    if tacet_name(stage):
        return STAGES[FARM][1]
    return STAGES.get(stage, (None, None))[1]


def resolve_tacet(preferred, rows):
    """Return a binding for this visit only. Never click an adjacent entry."""
    badges = [r["stage"] for r in rows if r.get("goal_badge")]
    if not preferred and len(badges) == 1:
        preferred = badges[0]
    matches = [r for r in rows if r["stage"] == preferred]
    if not preferred:
        return None, "unknown_target_route"
    if len(matches) != 1 or not tacet_name(preferred):
        return preferred, "ambiguous" if matches else "not_visible"
    action = matches[0]["action"]
    if action == "直接挑战":
        return preferred, "direct"
    return preferred, "travel" if action == "前往" else "unknown_action"


def guide_summary(rows):
    """Only labels are useful for research. Never persist action points in a plan."""
    return [
        dict(stage=r["stage"], action=r["action"], goal_badge=r.get("goal_badge") is True)
        for r in rows
        if isinstance(r, dict)
        and tacet_name(r.get("stage"))
        and r.get("action") in ("前往", "直接挑战")
    ]


def shortlist(training, routes, budget):
    """A guide recommendation does not imply that today's executor can pay it."""
    from apps.farm_advice import label

    echo = training.get("echo") if isinstance(training, dict) else None
    echo = echo if isinstance(echo, dict) else {}
    name, family = echo.get("domain"), echo.get("set")
    known = label(name) and "无音区" in name
    result = []
    if known and name != FARM:
        result.append(
            dict(
                stage=name,
                set=family if label(family) else None,
                executable=False,
                status="verify_in_game",
            )
        )
    for stage, (kind, cost) in STAGES.items():
        active = stage in routes and routes[stage].get("executable", stage == DEFAULT) is True
        fits = type(budget) is int and budget >= cost
        entry = dict(
            stage=stage,
            kind=kind,
            cost=cost,
            executable=active and fits,
            status="needs_calibration" if not active else "ready" if fits else "over_budget",
        )
        if kind == "echo":
            # A calibrated destination is only evidence of travel and payment.
            # Do not present a previously farmed set as another character's build.
            entry["target_fit"] = "matched" if name == FARM else "different" if known else "unknown"
            if name == FARM and label(family):
                entry["set"] = family
        result.append(entry)
    return dict(
        routes=result,
        preferred=result[0]["stage"],
        needs_research=not known or not label(family) or not result[0]["executable"],
    )


def preferred(target):
    if target.get("fillable") is True:
        echo = target.get("echo")
        if isinstance(echo, dict) and echo.get("set") == TARGET_SET and echo.get("domain") == FARM:
            return FARM
    if target.get("fillable") is False and target.get("domain") == DEFAULT:
        gold = target.get("gold")
        if (
            isinstance(gold, list)
            and len(gold) == 2
            and all(type(x) is int for x in gold)
            and 0 <= gold[0] < gold[1]
        ):
            return DEFAULT
    return None


def reward_multiplier(remaining, balance, budget, *, farm=False, stalled=0, unit=40):
    """Two reward shares from one clear. Never infer task completion from a payment."""
    if (
        type(unit) is not int
        or unit not in (40, 60)
        or type(balance) is not int
        or type(budget) is not int
        or min(balance, budget) < 2 * unit
        or max(balance, budget) > 240
        or stalled
    ):
        return 1
    if type(remaining) is int and remaining > unit:
        return 2
    # The sweep alone can farm without a readable task row, within its no-progress limit.
    return 2 if farm and remaining is None else 1


def next_step(s):
    n = s.get("claimed_tiers")
    if type(n) is not int or not 0 <= n <= 5:
        return "inspect_activity"
    if n == 5:
        return (
            "finish"
            if s.get("complete") is True
            and type(s.get("activity")) is int
            and s["activity"] >= 100
            and s.get("claimable") is False
            else "inspect_activity"
        )
    a = s.get("activity")
    if type(a) is not int or a < 0:
        return "inspect_activity"
    if (
        a < 100
        and s.get("task_ready") is True
        and s.get("ready_task") in ("liberation", "waveplate", "supply")
    ):
        return "claim_activity"
    if s.get("claimable") is True:
        return "claim_tiers"
    if s.get("task_ready") is True:
        return "claim_activity"
    if a >= 100 or s.get("claimable") is not False:
        return "inspect_activity"
    left = s.get("waveplate_task_remaining")
    if type(left) is not int or left < 0:
        return "inspect_activity"
    return "challenge" if left else "inspect_other_tasks"
