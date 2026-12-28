"""Distinguish the free daily from the optional battery run."""


def reward_source(actions):
    """Called only after a verified DONE frame pair with four claimed tiers."""
    claims = [row for row in actions if row.get("scene") == "DAILY_FULL"]
    if not claims:
        return "already_claimed"
    if any(row.get("result") in {"DAILY_REWARD", "DONE"} for row in claims):
        return "claimed_this_run"
    return "verified"


def reward_text(status, *, previous=False):
    return {
        "already_claimed": "进入时每日已领",
        "claimed_this_run": "此前已领每日" if previous else "本轮已领每日",
    }.get(status.get("activity_reward_source"), "每日已核实")


def campaign_result(run, *, previous=False, failed=False):
    """Report daily, battery and optional follow-ups independently.

    A7 ends the campaign even when no battle was authorized. For deferred
    disc checks the debits are in observed, not the settled-round counter.
    """
    if run.get("daily") is not True or run.get("activity") != 400:
        return "review", "每日四档未核实，请检查绝区零监督记录"
    details = [reward_text(run, previous=previous)]
    inbox = (run.get("extras") or {}).get("mail")
    if inbox:
        details.append(
            {
                "claimed": "邮件已领",
                "empty": "邮箱无待领",
                "submitted_unverified": "邮件已提交，待核实",
            }.get(inbox, "邮箱未核实")
        )
    farming = run.get("farming")
    spent = run.get("spent", 0)
    deferred = farming == "disc_review"
    rounds = (run.get("observed") or {}).get("rounds") if deferred else run.get("rounds")
    skipped = {
        "budget_low": "预算不足一场，跳过清电",
        "power_low": "电量或预算不足所选副本，跳过清电",
        "meter_unknown": "电量未核实，未进本",
    }
    if farming in skipped and not (spent or rounds or run.get("observed")):
        details.append(skipped[farming])
    elif (
        farming in ("settled", "disc_review")
        and type(spent) is int
        and spent > 0
        and type(rounds) is int
        and rounds > 0
    ):
        details.append(f"已核实 {rounds} 场扣电，共 {spent} 电量")
        if deferred:
            details.append("新盘保留待复核")
    else:
        details.append("清电记录待复核")
        failed = True
    if run.get("refresh") == "unverified":
        details.append("培养档案未刷新")
    if run.get("reward_review"):
        details.append("签到或城募待复核")
    if failed or run.get("node") != "A7":
        details.append(run.get("error") or "请检查监督记录")
        return "review", " · ".join(details)
    return ("skipped" if previous else "done"), " · ".join(details)
