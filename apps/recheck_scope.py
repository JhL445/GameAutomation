"""Local release binding. No account names, UID or path in tickets."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from apps.growth import read
from apps.recheck_calendar import NODES
from dataset_paths import PROJECT


def game_day(game, at):
    # CN servers reset at 04:00, except NTE at 05:00.
    return (
        (at.astimezone(timezone.utc) + timedelta(hours=3 if game == "nte" else 4))
        .date()
        .isoformat()
    )


def ledger(game, day, root, account=None):
    """Only resume the original local daily profile. Require immutable closed
    journals at release and check the same revision again immediately before input.
    """
    keys = []
    if game in ("wuthering", "genshin"):
        folder = root / "field" / game
        if account:
            files = [folder / sha256(account.encode()).hexdigest()[:24] / "daily.json"]
        else:
            files = folder.glob("*/daily.json")
        for f in files:
            rows = read(f)
            row = next(reversed(rows.values()), {})
            if (
                row.get("game") == game
                and row.get("day") == day
                and row.get("account")
                and sha256(row["account"].encode()).hexdigest()[:24] == f.parent.name
            ):
                keys.append(row)
    elif game == "zzz":
        row = read(root / game / "live-v2.json")
        if row.get("game") != game:
            return None
        for f in (root / game / "monitor").glob("profile-*/summary.json"):
            current = read(f).get("current") or {}
            if current.get("day") == day:
                keys.append(dict(row, profile=f.parent.name, current=current))
    else:
        row = read(root / game / ("latest.json" if game == "nte" else "daily.json"))
        if (
            row.get("day" if game == "nte" else "game_day") == day
            and row.get("account")
            and (not account or row["account"] == account)
        ):
            keys.append(row)
    if len(keys) != 1:
        return None
    entry = keys[0]
    if any(
        row.get(name)
        for row in (entry, entry.get("rewards") or {}, entry.get("current") or {})
        for name in (
            "pending",
            "pending_action",
            "pending_battle",
            "farm_pending",
            "restore_random",
            "gift_receipt_pending",
        )
    ):
        return None
    return sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()


def bind(row, account=None, *, root=PROJECT / "state"):
    game, slot = row["game"], row.get("calendar_day")
    if (
        row.get("mode") != "live"
        or row["node"] != NODES[game]
        or not row.get("subject")
        or type(slot) is not int
        or not 1 <= slot <= 7
    ):
        return None
    day = game_day(game, datetime.fromisoformat(row["at"]))
    fingerprint = ledger(game, day, root, account)
    if fingerprint:
        return dict(day=day, slot=slot, ledger=fingerprint)


def valid(ticket, *, root=PROJECT / "state", now=None):
    game, scope = ticket["game"], ticket.get("scope") or {}
    at = now or datetime.now(timezone.utc)
    return bool(
        ticket.get("action") == "recheck_only"
        and ticket.get("budget") == 0
        and ticket["initiated_by"] == "ext_agent"
        and ticket["node"] == NODES[game]
        and ticket["until"] > at.timestamp()
        and scope.get("ledger")
        and scope["day"]
        == game_day(game, at)
        == game_day(game, datetime.fromisoformat(ticket["observed_at"]))
        and type(scope["slot"]) is int
        and 1 <= scope["slot"] <= 7
        and ledger(game, scope["day"], root) == scope["ledger"]
    )
