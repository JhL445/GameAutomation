"""Select a previous successful plan without treating a recommendation as a run."""

from datetime import date


def latest_plan(history, today, *, account, version, game, compatible):
    """Newest compatible settlement in the current or preceding seven game days.

    Game adapters check target evidence, cost, supported stages and equipment
    rules. A missing match means the caller should use its fixed daily route.
    Rows are supplied in journal order so the last settlement wins ties.
    """
    best = None
    best_day = None
    for row in history:
        if (
            not isinstance(row, dict)
            or row.get("game") != game
            or row.get("version") != version
            or row.get("account") != account
            or row.get("mode") != "production"
            or row.get("settled") is not True
            or row.get("pending") is not False
            or row.get("stop")
            or type(row.get("cost")) is not int
        ):
            continue
        try:
            day = date.fromisoformat(row["day"])
        except (ValueError, TypeError, KeyError):
            continue
        if not 0 <= (today - day).days <= 7 or (best_day and day < best_day):
            continue
        if compatible(row):
            best, best_day = row, day
    return best
