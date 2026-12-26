"""Bounded Channels context telemetry. Never post a prompt or mutate the CLI transcript."""

import json
import re
from pathlib import Path
from uuid import UUID

from apps.growth import atomic, read
from dataset_paths import PROJECT


def transcript(session):
    project = re.sub("[^A-Za-z0-9]", "-", str(PROJECT))
    return Path.home() / ".claude" / "projects" / project / (str(UUID(session)) + ".jsonl")


def context_snapshot(session, *, tail_bytes=16 * 1024 * 1024):
    """Read native boundaries, including manual compacts between Channels requests.

    postTokens is Claude's compaction estimate. The assistant's next usage record
    measures the actual next input, which may also include tools and instructions.
    No message text, images, user identifiers or session ids leave this function.
    """
    path = transcript(session)
    boundaries = []
    latest = None
    with path.open("rb") as stream:
        start = max(0, stream.seek(0, 2) - tail_bytes)
        stream.seek(start)
        if start:
            stream.readline()
        for raw in stream:
            if b'"compact_boundary"' not in raw and b'"input_tokens"' not in raw:
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if (
                not isinstance(row, dict)
                or row.get("sessionId") != session
                or row.get("isSidechain")
                or row.get("isCompactSummary")
            ):
                continue
            if row.get("subtype") == "compact_boundary":
                meta = row.get("compactMetadata") or {}
                if meta.get("trigger") not in ("manual", "auto"):
                    continue
                boundaries.append(
                    {k: meta.get(k) for k in ("trigger", "preTokens", "postTokens", "durationMs")}
                )
                latest = None
            elif row.get("type") == "assistant":
                usage = (row.get("message") or {}).get("usage") or {}
                nums = [
                    usage.get(k)
                    for k in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                    )
                ]
                if not all(type(n) is int and n >= 0 for n in nums) or not sum(nums):
                    continue
                latest = sum(nums)
                if boundaries:
                    boundaries[-1].setdefault("next_input", latest)
    return {"partial": bool(start), "last_input": latest, "boundaries": boundaries[-5:]}


def compact_stats(rows, session, ref):
    """Only attribute a complete event, stopping at another user prompt or event."""
    active = False
    durations = []
    calls = {}
    for raw in rows:
        if not active and ref not in raw:
            continue
        row = json.loads(raw)
        if row.get("sessionId") != session or row.get("isSidechain") or row.get("isCompactSummary"):
            continue
        msg = row.get("message", {})
        blocks = msg.get("content")
        if row.get("type") == "user" and isinstance(blocks, str):
            if active:
                return None
            if blocks.startswith('<channel source="ga_control"') and ref in blocks:
                body, _ = json.JSONDecoder().raw_decode(blocks.partition(">")[2].lstrip())
                active = body.get("ref") == ref
            continue
        if not active:
            continue
        if row.get("subtype") == "compact_boundary":
            meta = row.get("compactMetadata", {})
            if meta.get("trigger") == "auto":
                durations.append(int(meta["durationMs"]))
        if row.get("type") != "assistant" or not isinstance(blocks, list):
            continue
        usage = msg["usage"]
        calls[msg["id"]] = usage
        if any(b.get("type") == "text" and ref in b.get("text", "") for b in blocks):
            return {
                "context_input": sum(
                    usage[k]
                    for k in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                    )
                ),
                "new_input": sum(
                    v["input_tokens"] + v["cache_creation_input_tokens"] for v in calls.values()
                ),
                "cache_read": sum(v["cache_read_input_tokens"] for v in calls.values()),
                "output": sum(v["output_tokens"] for v in calls.values()),
                "auto_compacts": len(durations),
                "compact_ms": sum(durations),
            }
    return None


def update(state, event, stats):
    """Keep one snapshot per game/mode and five compact flags, never raw evidence."""
    scope = event["game"] + "/" + event["mode"]
    flags = (state.get("recent", []) + [int(stats["auto_compacts"] > 0)])[-5:]
    games = state.get("games", {}).copy()
    games[scope] = {"ref": event["ref"], "kind": event["kind"], **stats}
    return {"scope": scope, "games": games, "recent": flags, "pressure": sum(flags) >= 2}


def narrow(event, state):
    """On a switch, make the ownership boundary explicit. Preserve every receipt and constraint."""
    scope = event["game"] + "/" + event["mode"]
    d = event["data"]
    if (
        state.get("scope")
        and state["scope"] != scope
        and len(json.dumps(d, ensure_ascii=False)) < 23500
    ):
        d["rules"] = "已切换任务。只使用本请求的游戏、目标、证据和授权。" + d["rules"]
    if not state.get("pressure") or event["kind"] != "review" or d.get("pending") is not False:
        return
    ctrl = d.get("control", {})
    recent = ctrl.get("recent")
    if (
        isinstance(recent, list)
        and len(recent) > 2
        and not ctrl.get("receipt_views")
        and set(event["options"]) <= {"observe", "hold", "wait", "escalate", "rescan"}
    ):
        ctrl["recent"] = recent[-2:]


def observe(root, session, event):
    """Best effort. Missing session accounting must not invalidate an action receipt."""
    try:
        path = transcript(session)
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 6 * 1024 * 1024))
            contents = stream.read()
        ref = event["ref"]
        token = ref.encode("ascii")
        lines = contents.splitlines()
        # Avoid decoding previous screenshots. Start at the exact channel message.
        start = next(
            i
            for i, line in enumerate(lines)
            if token in line and b"<channel source=" in line and b'"user"' in line
        )
        stats = compact_stats([line.decode("utf8") for line in lines[start:]], session, ref)
        if stats:
            target = root / "context.json"
            atomic(target, update(read(target), event, stats))
            return stats
    except (StopIteration, ValueError, TypeError, KeyError, AttributeError, OSError):
        pass
    return None
