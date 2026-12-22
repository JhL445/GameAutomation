"""Offline accounting for a completed five-game Channels replay. No API calls."""

import argparse
import json
import re
from pathlib import Path
from uuid import UUID

from apps.claude_channel import BASE, REF, SERVER
from apps.growth import atomic, read

FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


def measure(lines, session, receipts):
    """Count each model response once, including intermediate tool turns.

    Only a channel event with the exact receipt, followed by its matching
    final JSON reply, owns a span. Never attribute another user's intervening
    message, a background task or compact summary to that span.
    """
    results, turns = {}, {}
    active = None
    for line in lines:
        if not active and not any(ref in line for ref in receipts):
            continue
        entry = json.loads(line)
        role = entry.get("type")
        if (
            entry.get("sessionId") != session
            or role not in ("assistant", "user")
            or entry.get("isSidechain")
            or entry.get("isCompactSummary")
        ):
            continue
        message = entry["message"]
        blocks = message["content"]
        if role == "user" and isinstance(blocks, str):
            if active:
                raise ValueError("Concurrent conversation in a measured request")
            if not blocks.startswith(f'<channel source="{SERVER}"'):
                continue
            body, size = json.JSONDecoder().raw_decode(blocks.partition(">")[2].lstrip())
            ref = body["ref"]
            if ref not in receipts or ref in results:
                continue
            if body["mode"] != "replay" or receipts[ref]["session"] != session:
                raise ValueError("Different session or mode")
            active = ref
            stats = dict.fromkeys(FIELDS, 0)
            stats.update(
                game=body["game"],
                kind=body["kind"],
                chars=size,
                calls=0,
                reads=0,
                errors=0,
            )
            continue
        if not active:
            continue
        if not isinstance(blocks, list):
            raise TypeError("Unsupported message format")
        if role == "user":
            for part in blocks:
                if part["type"] != "tool_result":
                    raise ValueError("Unattributed user message")
                stats["errors"] += int(bool(part.get("is_error")))
            continue
        key = entry["requestId"], message["id"]
        usage = {k: message["usage"][k] for k in FIELDS}
        meta = active, message["model"], usage
        if key not in turns:
            turns[key] = meta
            stats["calls"] += 1
            for k in FIELDS:
                stats[k] += usage[k]
        if turns[key] != meta or stats.setdefault("model", message["model"]) != message["model"]:
            raise ValueError("Inconsistent model usage")
        for part in blocks:
            if part["type"] == "tool_use":
                params = part["input"]
                if part["name"] != f"mcp__{SERVER}__current_frame" or params.get("ref") != active:
                    raise ValueError("Unexpected tool or request")
                if params != {"ref": active}:
                    from apps.claude_frame_bridge import selection

                    selection(params, body["data"]["frame_source"]["frame_id"])
                stats["reads"] += 1
            if part["type"] == "text" and active in part["text"]:
                if (
                    message.get("stop_reason") != "end_turn"
                    or json.loads(part["text"]) != receipts[active]["response"]
                ):
                    raise ValueError("Reply differs from channel receipt")
                stats["new_input"] = stats[FIELDS[0]] + stats[FIELDS[1]]
                results[active] = stats
                active = None
                break
        if len(results) == len(receipts):
            break
    if not receipts or results.keys() != receipts.keys():
        raise ValueError("Missing transcript evidence")
    return results


def usage(report_id):
    """Read only the project's bound local session. Export counters, never contents."""
    if not re.fullmatch("[a-f0-9]{32}", report_id):
        raise ValueError("Expected a replay report ID")
    report = read(BASE / "reports" / f"{report_id}.json")
    if report.get("mode") != "replay" or report.get("game_input") is not False:
        raise ValueError("Expected an offline report")
    session = str(UUID(read(BASE.parent / "claude-control.json")["session_id"]))
    receipts, rows = {}, []
    for row in report["records"]:
        if row.get("transport") == "local" and row.get("external_calls") == 0:
            continue
        ref = row.get("channel_ref", "")
        if (
            row.get("transport") != "channels"
            or not row.get("verified")
            or not REF.fullmatch(ref)
            or ref in receipts
        ):
            raise ValueError("Unverified or duplicate event")
        (receipt,) = BASE.glob(f"*/{ref}.json")
        receipts[ref] = read(receipt)
        rows.append(row)
    project = re.sub("[^A-Za-z0-9]", "-", str(BASE.parents[1]))
    path = Path.home() / ".claude" / "projects" / project / f"{session}.jsonl"
    with path.open(encoding="utf8") as file:
        counts = measure(file, session, receipts)
    metrics = []
    for row in rows:
        ref = row["channel_ref"]
        item = counts[ref]
        expected = "training" if (row["game"], row["kind"]) == ("genshin", "plan") else row["kind"]
        if item["game"] != row["game"] or item["kind"] != expected:
            raise ValueError("Game or task mismatch")
        metrics.append({**item, "elapsed_ms": row["elapsed_ms"]})
    keys = (*FIELDS, "new_input", "chars", "calls", "reads", "errors", "elapsed_ms")
    totals = {k: sum(m[k] for m in metrics) for k in keys}
    totals["new_input_after_first"] = totals["new_input"] - metrics[0]["new_input"]
    return {"events": metrics, "totals": totals}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report_id", help="Filename without .json in the private reports directory")
    result_id = parser.parse_args().report_id
    report = usage(result_id)
    atomic(BASE / "reports" / f"{result_id}.usage.json", report)
    print(json.dumps(report["totals"]))
