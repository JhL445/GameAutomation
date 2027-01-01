"""Escalate lost equipment evidence even when the UI is advancing normally."""

from hashlib import sha256
from pathlib import Path

from apps.growth import atomic, read
from apps.incidents import reference, stamp

INBOX = Path(__file__).resolve().parents[1] / ".local" / "screening-feedback"


def gap(incidents, game, phase, batch, reason, frame, scene, *, item, expected=None):
    """Aggregate distinct items, not repeated observations. Never infer failure from zero locks."""
    from apps.learning import Finding, observe

    observe(phase, frame, scene, Finding("unknown_item", reason))
    key = str(batch)
    point = reference(frame, scene) or {}
    row = next(
        (
            r
            for r in incidents
            if r.get("trigger") == "screening_gap"
            and r.get("game") == game
            and r.get("phase") == phase
            and (r.get("frame") or {}).get("session_id") == point.get("session_id")
            and r.get("screening_batch") == key
            and r.get("cause") == reason
        ),
        None,
    )
    if row is None:
        row = dict(
            kind="drops",
            phase=phase,
            trigger="screening_gap",
            screening_batch=key,
            game=game,
            status="unresolved",
            cause=reason,
            at=stamp(),
            frame=reference(frame, scene),
            samples=[],
            expected=expected,
            owner="design",
            action="保留未确认物品，交开发复盘",
        )
        incidents.append(row)
    if not any(x["item"] == item for x in row["samples"]):
        row["samples"].append(dict(item=item, frame=reference(frame, scene)))
    count = len(row["samples"])
    row["attempts"] = count
    whole = item == 0
    row["severity"] = "batch" if whole or count >= 2 or count == expected else "item"
    affected = "整批待核" if whole else f"{count}" + (f"/{expected}" if expected else "") + " 件"
    row["reason"] = f"{reason} · {affected}"
    return row


def publish(incidents, root=INBOX):
    """One local work item per batch/cause. Reporting must not interrupt a receipt."""
    for row in incidents:
        if row.get("trigger") != "screening_gap" or row.get("owner") != "design":
            continue
        key = (
            row["game"],
            row["screening_batch"],
            row["cause"],
            (row.get("frame") or {}).get("session_id"),
        )
        path = root / (sha256(repr(key).encode()).hexdigest() + ".json")
        try:
            old = read(path)
            if len(old.get("samples", [])) < len(row["samples"]):
                atomic(path, row)
        except OSError:
            row["report_error"] = "feedback_write_failed"


def pending(root=INBOX):
    for path in sorted(root.glob("*.json")):
        row = read(path)
        if row.get("owner") == "design" and row.get("status") == "unresolved":
            yield row
