"""Offline accounting for completed Channels replays. No API calls."""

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


def _tool_notice(entry, blocks, prompt, search_result):
    """Claude can announce a newly loaded tool as a synthetic user message."""
    if not (
        prompt
        and search_result
        and entry.get("promptId") == prompt
        and entry.get("parentUuid") == search_result
        and entry.get("isMeta") is True
        and entry.get("turnCompanion") is True
    ):
        return False
    return blocks in {
        f"<system-reminder>\nBeing added to this conversation: {tool}. "
        "The announcement after this result says how to call it.\n</system-reminder>"
        for tool in ("Read", "WebSearch", "WebFetch")
    }


def measure(lines, session, receipts, *, mode="replay", citations=None):
    """Count each model response once, including intermediate tool turns.

    Only a channel event with the exact receipt, followed by its matching
    final JSON reply, owns a span. Never attribute another user's intervening
    message, a background task or compact summary to that span.
    """
    results, turns = {}, {}
    active = prompt = search_result = None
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
                if _tool_notice(entry, blocks, prompt, search_result):
                    search_result = None
                    continue
                raise ValueError("Concurrent conversation in a measured request")
            if not blocks.startswith(f'<channel source="{SERVER}"'):
                continue
            body, size = json.JSONDecoder().raw_decode(blocks.partition(">")[2].lstrip())
            ref = body["ref"]
            if ref not in receipts or ref in results:
                continue
            if (
                mode not in ("live", "replay")
                or body["mode"] != mode
                or receipts[ref]["session"] != session
            ):
                raise ValueError("Different session or mode")
            active = ref
            prompt = entry.get("promptId")
            search_result = None
            research = {}
            citation = (citations or {}).get(ref)
            fetch_match = set()
            stats = dict.fromkeys(FIELDS, 0)
            stats.update(
                game=body["game"],
                kind=body["kind"],
                chars=size,
                calls=0,
                reads=0,
                errors=0,
                research_tools={},
            )
            if citation:
                stats["source_matched"] = False
            continue
        if not active:
            continue
        if not isinstance(blocks, list):
            raise TypeError("Unsupported message format")
        search_result = None
        if role == "user":
            for part in blocks:
                if part["type"] != "tool_result":
                    raise ValueError("Unattributed user message")
                stats["errors"] += int(bool(part.get("is_error")))
                tool = research.pop(part.get("tool_use_id"), None)
                if tool and not part.get("is_error"):
                    if citation and tool in ("WebSearch", "WebFetch"):
                        # Check the cited URL only against this event's successful tool results.
                        # Do not persist tool arguments, URLs or search output in usage logs.
                        if tool == "WebFetch":
                            matched = part["tool_use_id"] in fetch_match
                        else:
                            matched = bool(
                                re.search(
                                    re.escape(citation) + r"""(?=$|[\s"'<>\]\)])""",
                                    str(part.get("content", "")),
                                )
                            )
                        stats["source_matched"] |= matched
                    if tool == "ToolSearch" and entry.get("promptId") == prompt:
                        search_result = entry.get("uuid")
                    tools = stats["research_tools"]
                    tools[tool] = tools.get(tool, 0) + 1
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
                if part["name"] in ("ToolSearch", "Read", "WebSearch", "WebFetch"):
                    # Count only correlated successful results. Never export queries or paths.
                    if not part.get("id") or part["id"] in research:
                        raise ValueError("Missing or duplicate research tool ID")
                    research[part["id"]] = part["name"]
                    if (
                        citation
                        and part["name"] == "WebFetch"
                        and part["input"].get("url") == citation
                    ):
                        fetch_match.add(part["id"])
                    continue
                params = part["input"]
                if part["name"] != f"mcp__{SERVER}__current_frame" or params.get("ref") != active:
                    raise ValueError("Unexpected tool or request")
                if params != {"ref": active}:
                    from apps.claude_frame_bridge import selection

                    selection(params, body["data"]["frame_source"]["frame_id"])
                stats["reads"] += 1
            if part["type"] == "text" and active in part["text"]:
                if (
                    research
                    or message.get("stop_reason") != "end_turn"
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
    from apps.claude_sessions import routes

    shared = str(UUID(read(BASE.parent / "claude-control.json")["session_id"]))
    registry = routes(shared)
    known = registry["sessions"]
    receipts, rows, groups = {}, [], {}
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
        session = str(UUID(receipts[ref]["session"]))
        if session not in (shared, known.get(row["game"])) and read(
            BASE / "retired" / (session + ".json")
        ) != {"game": row["game"], "owner": registry["owner"]}:
            raise ValueError("Wrong game for session")
        groups.setdefault(session, {})[ref] = receipts[ref]
        rows.append(row)
    project = re.sub("[^A-Za-z0-9]", "-", str(BASE.parents[1]))
    if not groups or (shared in groups and len(groups) > 1):
        raise ValueError("Missing or mixed session scopes")
    counts = {}
    for session, subset in groups.items():
        path = Path.home() / ".claude" / "projects" / project / f"{session}.jsonl"
        with path.open(encoding="utf8") as file:
            counts.update(measure(file, session, subset))
    metrics = []
    for row in rows:
        ref = row["channel_ref"]
        item = counts[ref]
        expected = "training" if (row["game"], row["kind"]) == ("genshin", "plan") else row["kind"]
        if item["game"] != row["game"] or item["kind"] != expected:
            raise ValueError("Game or task mismatch")
        elapsed = row["elapsed_ms"] if "elapsed_ms" in row else round(row["elapsed_s"] * 1000)
        metrics.append({**item, "elapsed_ms": elapsed})
    keys = (*FIELDS, "new_input", "chars", "calls", "reads", "errors", "elapsed_ms")
    totals = {k: sum(m[k] for m in metrics) for k in keys}
    totals["new_input_after_first"] = totals["new_input"] - metrics[0]["new_input"]
    totals["new_input_after_first_per_session"] = totals["new_input"] - sum(
        counts[next(iter(refs))]["new_input"] for refs in groups.values()
    )
    return {"events": metrics, "totals": totals, "session_count": len(groups)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report_id", help="Filename without .json in the private reports directory")
    result_id = parser.parse_args().report_id
    report = usage(result_id)
    atomic(BASE / "reports" / f"{result_id}.usage.json", report)
    print(json.dumps(report["totals"]))
