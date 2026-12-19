"""3.8 Chinese UHD. The game manages echo marks. Only select a farming route here."""

VERSION = "3.8.0"
TARGET = "莉莉"
SOURCE = "training_target"
DEFAULT = "余烬终课"
FARM = "沉心域无音区"
TARGET_SET = "茜染怀想之花"
STAGES = {FARM: ("echo", 60), DEFAULT: ("material", 40)}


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


def reward_multiplier(remaining, balance, budget, *, farm=False, stalled=0):
    """Two reward shares from one clear. Never infer task completion from a payment."""
    if (
        type(balance) is not int
        or type(budget) is not int
        or min(balance, budget) < 80
        or max(balance, budget) > 240
        or stalled
    ):
        return 1
    if type(remaining) is int and remaining > 40:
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
