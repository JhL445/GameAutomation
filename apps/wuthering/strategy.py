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


def next_step(s):
    n = s.get("claimed_tiers")
    if type(n) is not int or not 0 <= n <= 5:
        return "inspect_activity"
    if n == 5:
        return "finish" if s.get("complete") is True else "inspect_activity"
    a = s.get("activity")
    if type(a) is not int or a < 0:
        return "inspect_activity"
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
