"""Verify a live WuWa alias proposal against prior independent archived exposures.

By default only replay. --remember stores the local non-actionable label after
verification. No model, launch, input, account reward or active ticket writes.
"""

from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from apps.growth import atomic, read
from apps.learning import HOME, Journal, capture, event_outcome
from apps.learning_repairs import alias, alias_path, calendar_proof
from apps.recheck_calendar import slot
from dataset_paths import DATASET
from types import SimpleNamespace as NS
from visual_processing.demonstration import load_image
from visual_processing.demonstration import events
from visual_processing.games.wuthering_daily import event_calendar


def check(condition, message):
    if not condition:
        raise ValueError(message)


def archived(path, entry, game):
    info = entry["frame"]
    check(info["game"] == game and info["is_foreground"], "foreign trace")
    return NS(
        session_id=info["session_id"],
        frame_id=info["frame_id"],
        captured_ns=info["captured_ns"],
        pixels=load_image(path, entry),
        origin="REPLAY",
        input_ready=False,
        window=NS(game=game),
    )


def cases(row):
    stamp = datetime.fromisoformat(row["at"]).timestamp()
    for directory in sorted((DATASET / "wuthering/daily").glob("*/*-view")):
        log = events(directory)
        if (
            not log
            or not 0 <= stamp - datetime.fromisoformat(log[0]["utc"]).timestamp() < 7 * 86400
        ):
            continue
        if not any(
            e.get("event_name") == row["subject"]
            or e.get("value", {}).get("event_name") == row["subject"]
            for e in log
            if isinstance(e.get("value", {}), dict)
        ):
            # Some views nest the page inside the observation.
            if row["subject"] not in str(log):
                continue
        samples = [e for e in log if e["event"] == "frame"][-2:]
        if len(samples) != 2:
            continue
        a, b = [archived(directory, e, "wuthering") for e in samples]
        if (
            a.session_id != b.session_id
            or a.frame_id + 1 != b.frame_id
            or not 0 < b.captured_ns - a.captured_ns <= 1_500_000_000
        ):
            continue
        one, two = event_calendar(a.pixels), event_calendar(b.pixels)
        if not one or one != two or one["event_name"] != row["subject"]:
            continue
        status = slot(one["calendar"])
        if status:
            yield b, one, status


def validate(path, remember):
    row = read(path)
    if (
        row.get("game") != "wuthering"
        or row.get("node") != "B1.events"
        or row.get("mode") != "live"
        or row.get("decision") != "EVENT_ALIAS"
        or not row.get("review", {}).get("frame_read")
        or not row.get("calendars")
        or row.get("until", 0) + 6 * 86400 <= time.time()
    ):
        return
    from hashlib import sha256

    original = row["calendars"][0]
    check(
        sha256((path.parent / (row["image"] + ".png")).read_bytes()).hexdigest() == row["image"],
        "changed reviewed preview",
    )
    report = read(path.parent / "report.json")
    check(
        all(report[k] == row[k] for k in ("game", "node", "image", "at", "key", "first", "subject"))
        and report["calendars"][0] == original,
        "changed live proof",
    )
    votes = [original]
    observed, bound = [], False
    for f, view, (day, status) in cases(row):
        proof = calendar_proof(f, view["calendar"])
        # WGC stores the raw surface hash. The independently digest-checked
        # JPEG cannot reproduce that hash. Bind the session, frame, exact
        # title and all seven slots to the original reviewed PNG record.
        if proof and all(proof[k] == original[k] for k in ("session", "frame", "states")):
            bound = True
        elif (
            status == "claimed"
            and proof
            and day <= original["states"].count(0)
            and all(
                p["session"] != proof["session"] and p["digest"] != proof["digest"] for p in votes
            )
        ):
            votes.append(proof)
        observed.append((f, view, day, status))
    check(bound and len(votes) >= 2, "no independent matching observation")
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        proposed = dict(row, calendars=votes)
        result = alias(proposed, home)
        check(result["state"] == "verified", "alias rejected")
        tally = {}
        for f, view, day, status in observed:
            with capture(Journal("wuthering", replay=True, home=home)) as journal:
                event_outcome(
                    "B1.events",
                    f,
                    "EVENTS",
                    status="skipped" if status == "claimable" else "claimed",
                    current=view["event_name"],
                    cards=view["calendar"],
                )
            if status == "claimable":
                check(
                    any(r["signal"] == "missed_reward" for r in journal.rows.values()),
                    "lost a claim",
                )
                key = "claim_visible"
            elif day >= original["states"].count(0):
                check(journal.filtered == 1 and not journal.rows, "missed duplicate")
                key = "duplicate_filtered"
            else:
                check(not journal.filtered, "calendar reset hidden")
                key = "reset_visible"
            tally[key] = tally.get(key, 0) + 1
        check(tally.get("claim_visible") and tally.get("duplicate_filtered"), "need both controls")
        if remember and row["status"] == "need_sample":
            from ext_intf.windows import launch_lock

            with launch_lock("learning.worker.wuthering"):
                check(read(path) == row, "proposal changed during replay")
                result = alias(proposed, HOME)
                check(result["state"] == "verified", "changed evidence")
                proposed.update(repair=result, status="localized", owner="local")
                proposed["proposal"] = dict(proposed["proposal"], state="verified")
                atomic(path, proposed)
        print(
            row["subject"],
            "independent sessions",
            len(votes),
            tally,
            "non_actionable",
            read(alias_path(home, "wuthering", row["node"], row["subject"]))["action_authority"]
            is False,
        )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--remember", action="store_true")
    args = parser.parse_args()
    for path in (HOME / "wuthering").glob("*/decision.json"):
        validate(path, args.remember)
