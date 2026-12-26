"""Recover a *sent* guild exchange without opening another resource budget."""

from copy import deepcopy
import re

from apps.field_routine import Review
from apps.growth import atomic, read
from dataset_paths import DATASET
from visual_processing.demonstration import events, load_image
from visual_processing.games.genshin_rewards import agree, guild


def held_commission(journal, day, identity=None):
    """Only the last stopped run may be continued, under its original owner."""
    key = next(reversed(journal.log), "")
    r = journal.log.get(key, {})
    if (
        not re.fullmatch("[0-9a-f]{32}", key)
        or r.get("run_id") != key
        or journal.game != "genshin"
        or r.get("game") != journal.game
        or r.get("mode") != "production"
        or r.get("account") != journal.account
        or r.get("day") != day
        or r.get("stop") != "external_escalate"
        or r.get("disposition") != "escalate"
        or r.get("node") != "daily"
        or r.get("daily")
        or r.get("pending") != "commission"
        or r.get("commission_receipt")
        or not r.get("launch_owner")
        or r.get("closeout_only")
        or (identity is not None and r["launch_owner"] != list(identity))
        or any(
            x.get("pending")
            or x.get("stop") == "running"
            or (x.get("day") == day and x.get("stop") == "finish")
            for k, x in journal.log.items()
            if k != key
        )
    ):
        raise Review("no_pending_guild_exchange")
    folder = DATASET / "genshin" / "daily" / key
    if read(folder / "review.json") != r:
        raise Review("commission_checkpoint_changed")
    return r


def sent_exchange(folder):
    """Old traces predate exchange_count. Reconstruct it from the last input."""
    for segment in sorted(folder.glob("*-daily"), reverse=True):
        rows = events(segment)
        if not any(
            e["event"] in ("decision", "receipt", "local_action", "recovery_input") for e in rows
        ):
            continue
        if [e["event"] for e in rows] != [
            "begin",
            "frame",
            "frame",
            "local_action",
            "decision",
            "receipt",
        ]:
            break
        _, a, b, local, decision, receipt = rows
        command = decision["command"]
        if (
            local.get("basis") != "EXCHANGE"
            or local.get("node") != "daily"
            or command.get("operation") != "click_element"
            or receipt.get("state") != "SENT"
            or local.get("frame_id") != b["frame"]["frame_id"]
            or any(
                b["frame"][k] != command.get(k) or b["frame"][k] != receipt.get(k)
                for k in ("session_id", "frame_id")
            )
        ):
            break
        cue = agree(*(guild(load_image(segment, e)) for e in (a, b)))
        if cue and cue.kind == "EXCHANGE" and list(cue.box) == command.get("box_client"):
            return cue.value
        break
    raise Review("missing_commission_receipt")


def continue_report(journal, previous, supervisor):
    """Keep one debit ledger and append new traces after the original failure."""
    folder = DATASET / "genshin" / "daily" / previous["run_id"]
    count = sent_exchange(folder)
    if count != previous.get("exchange_count", count):
        raise Review("exchange_count_changed")
    first = (
        max(
            int(p.name.split("-")[0])
            for p in folder.iterdir()
            if p.is_dir() and p.name.split("-")[0].isdigit()
        )
        + 1
    )
    r = deepcopy(previous)
    atomic(folder / "before-commission.json", previous)
    journal.run_id = previous["run_id"]
    supervisor.reviews.extend(r.get("external_reviews", ()))
    supervisor.incidents.extend(r.get("incidents", ()))
    r.pop("failure", None)
    r.pop("disposition", None)
    r.update(stop="running", closeout_only=True, exchange_count=count)
    return r, folder, first
