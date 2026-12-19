"""Resume a retained daily route by observing its successor. No input replay."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

from ext_intf import LaunchError
from visual_processing.games.zzz import POINTS

from .monitor import check_entries, game_day
from .submachines import LocalAgent


def require(ok):
    if not ok:
        raise LaunchError("RESUME_UNVERIFIED", "保留的日常现场或回执不匹配，禁止重新提交")


def restore_agent(agent, rows):
    """Restore intent guards, never replay commands or inherit a previous visual pair."""
    daily = agent.controller
    require(agent.route == "daily" and rows)
    last_end = 0
    previous = None
    for row in rows:
        scene = row["scene"]
        receipt = row.get("receipt") or {}
        cmd = row["command"]
        require(
            receipt.get("state") == "SENT"
            and cmd["origin"] == "WGC"
            and cmd["session_id"] == receipt["session_id"]
            and cmd["frame_id"] == row["frame"] == receipt["frame_id"]
            and row["pair"] + 1 == row["frame"]
            and last_end < cmd["captured_ns"] < receipt["completed_ns"]
            and (
                previous is None
                or (
                    previous["result"] == scene
                    and previous["result_frame"] == row["frame"]
                    and previous.get("result_session", previous["command"]["session_id"])
                    == cmd["session_id"]
                )
            )
        )
        obs = SimpleNamespace(
            scene=scene,
            frame=SimpleNamespace(captured_ns=cmd["captured_ns"]),
            facts={"engagement": POINTS[scene]} if scene in POINTS else {},
        )
        if scene == daily.agent.last and scene in daily.interactions:
            require(row.get("counter_retry") is True)
            obs.facts["counter_ready"] = True
        proposal = daily.propose(obs)
        require(
            proposal is not None
            and proposal.intent == row["intent"]
            and proposal.operation == cmd["operation"]
            and proposal.box == cmd["box_client"]
            and receipt["action"] == ("reviewed_click" if proposal.point else proposal.operation)
        )
        last_end = receipt["completed_ns"]
        daily.sent(obs, proposal, last_end)
        previous = row
    require("result" not in previous)
    loc = agent.workflow.locator
    loc.current = "daily." + ("WORLD" if proposal.operation == "f2" else scene)
    loc.after = last_end
    return last_end


def retained(ledger, runs, monitor, base, profile, window, budget, *, probe=False):
    """Only a previous production hold for this profile, game day and exact process."""
    old = json.loads(ledger.read_text(encoding="utf8"))
    current = monitor.view().get("current") or {}
    if probe:
        require(
            old.get("probe_menus")
            and old.get("mode") == "experiment"
            and current.get("daily")
            and current.get("node") == "A7"
            and (old.get("pending") or {}).get("intent") == "open_daily"
            and not old.get("menu_samples")
        )
    else:
        require(
            old.get("mode") == "production"
            and current.get("failure")
            and old.get("failure") == current["failure"]
            and not current.get("daily")
            and current.get("node") == "D6"
            and 0 <= budget <= current["budget"]
        )
    require(
        old.get("game") == "zzz"
        and old.get("version") == monitor.version
        and old.get("state") == "review"
        and old.get("retained")
        and old.get("closed") is False
        and old.get("disposition") == "hold"
        and old.get("active") == "daily"
        and old.get("pending")
        and not old.get("farm_pending")
        and not old.get("daily_verified")
        and not old.get("rewards", {}).get("pending")
        and current.get("day") == game_day().isoformat()
        and not current.get("rounds")
        and not current.get("spent")
        and re.fullmatch("[a-f0-9]{32}", old["run_id"])
        and Path(old["executable"]) == profile.executable
        and (old["pid"], old["hwnd"], old["process_started"])
        == (window.pid, window.hwnd, window.process_started)
        and old["client_size"] == list(window.client_size)
        and old["monitor"] == window.monitor
    )
    require((runs / old["run_id"] / "summary.json").read_bytes() == ledger.read_bytes())
    rows = old["runs"]["daily"]["actions"]
    require(rows and rows[-1] == old["pending"])
    restore_agent(LocalAgent(base), rows)
    check_entries(monitor.root, ledger=ledger, retained=old)
    return {
        "resumed_from": old["run_id"],
        "pending": old["pending"],
        "rewards": old["rewards"],
        "pid": old["pid"],
        "hwnd": old["hwnd"],
        "process_started": old["process_started"],
        "saved_plan": old.get("saved_plan"),
        "runs": {"daily": {"actions": rows, "inherited": len(rows)}},
    }
