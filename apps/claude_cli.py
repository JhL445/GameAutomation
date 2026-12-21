"""Restricted Claude Code transport shared by the two offline and live paths."""

import json
import os
import subprocess
import time
from contextlib import contextmanager

from apps.terra import PROJECT


def decode(raw, session, ref):
    # Ignore intermediate model content. Only a final successful result is eligible.
    events = [json.loads(line) for line in raw.splitlines() if line.strip()]
    results = [e for e in events if e.get("type") == "result"]
    if len(results) != 1:
        raise ValueError("CLI did not return one result")
    result = results[0]
    if result.get("session_id") != session:
        raise ValueError("CLI did not resume the selected session")
    if result.get("is_error") or result.get("subtype") != "success":
        raise ValueError("CLI failure: " + str(result.get("result", ""))[:180])
    if any(
        b.get("type", "").endswith("tool_use")
        for e in events
        if e.get("type") == "assistant"
        for b in e["message"]["content"]
    ):
        raise ValueError("Unexpected tool call")
    answer = json.loads(result["result"])
    if (
        not isinstance(answer, dict)
        or set(answer) != {"ref", "scene", "choice", "reason"}
        or answer.pop("ref") != ref
    ):
        raise ValueError("Wrong response fields or request reference")
    usage = result.get("usage") or {}
    # The resumed CLI's duration_api_ms can exceed this process's wall time.
    # Only the mailbox clock measures the deadline the controller is waiting on.
    stats = dict(
        models=list(result.get("modelUsage", {})),
        session_verified=True,
        cli_reported_ms=result.get("duration_ms"),
        tokens={
            k: usage.get(k)
            for k in (
                "input_tokens",
                "output_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
            )
        },
    )
    return answer, stats


@contextmanager
def _session_lock(session):
    # The regular launcher, the offline job and a separate manual command may
    # belong to different processes. Allow only one framework writer at a time.
    if os.name != "nt":
        yield
        return
    from ext_intf import LaunchError
    from ext_intf.windows import launch_lock

    try:
        with launch_lock("claude." + session):
            yield
    except LaunchError as exc:
        raise BlockingIOError("Claude session already in use") from exc


def invoke(args, req, payload):
    cmd = [
        args.claude,
        "-p",
        "--resume",
        args.resume,
        "--model",
        args.model,
        "--effort",
        args.effort,
        "--restricted",
        "--tools",
        "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-chrome",
        "--permission-mode",
        "dontAsk",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    remaining = req["expires"] - time.time() - 0.5
    if remaining <= 0:
        raise TimeoutError("Expired before dispatch")
    start = time.perf_counter()
    with _session_lock(args.resume):
        run = subprocess.run(
            cmd,
            cwd=PROJECT,
            input=payload,
            capture_output=True,
            timeout=remaining,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    elapsed = round(1000 * (time.perf_counter() - start))
    if run.returncode and not run.stdout:
        raise RuntimeError("CLI failed: " + run.stderr.decode("utf8", "replace")[:240])
    answer, stats = decode(run.stdout, args.resume, req["id"][:12])
    if run.returncode:
        raise ValueError("CLI returned an error")
    return answer, dict(stats, cli_wall_ms=elapsed, request=req["id"])
