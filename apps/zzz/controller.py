"""Distinguish the free daily from the optional battery run."""


def reward_source(actions):
    """Called only after a verified DONE frame pair with four claimed tiers."""
    claims = [row for row in actions if row.get("scene") == "DAILY_FULL"]
    if not claims:
        return "already_claimed"
    if any(row.get("result") in {"DAILY_REWARD", "DONE"} for row in claims):
        return "claimed_this_run"
    return "verified"


def reward_text(status):
    return {
        "already_claimed": "进入时每日已领",
        "claimed_this_run": "本轮已领每日",
    }.get(status.get("activity_reward_source"), "每日已核实")
