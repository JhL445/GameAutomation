"""Receipt evidence shared by production and archived Star Rail observations."""


def _verify(value, reason):
    if not value:
        raise ValueError(reason)


def confirmed_gain(old, new):
    """Two independent counters must agree, including over a level boundary."""
    _verify(
        old["tab"] == new["tab"] == "任务"
        and old["claim_active"] is True
        and old["missions_badge"] is True
        and new["missions_badge"] is False
        and new["claim_active"] is False
        and new["claim_all"] is False,
        "mission_badge",
    )
    for row in (old, new):
        _verify(type(row.get("level")) is int and row["level"] > 0, "level")
        for key in ("weekly_xp", "xp"):
            counter = row.get(key)
            _verify(
                isinstance(counter, dict)
                and type(counter.get("current")) is int
                and type(counter.get("target")) is int
                and 0 <= counter["current"] <= counter["target"]
                and counter["target"] > 0,
                "counter",
            )
    gain = new["weekly_xp"]["current"] - old["weekly_xp"]["current"]
    _verify(
        old["weekly_xp"]["target"] == new["weekly_xp"]["target"]
        and old["xp"]["target"] == new["xp"]["target"]
        and gain > 0
        and new["level"] >= old["level"]
        and (new["level"] - old["level"]) * old["xp"]["target"]
        + new["xp"]["current"]
        - old["xp"]["current"]
        == gain,
        "xp_disagreement",
    )
    return gain
