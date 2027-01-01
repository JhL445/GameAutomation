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


def benefits_link(previous, row, extras):
    """The first F2 offer is discarded for O and mail, then reacquired in WORLD."""
    if not extras or not (
        previous.get("result") == row["scene"] == "WORLD"
        and row["intent"] == "open_daily"
        and row["command"]["operation"] == "f2"
        and extras.get("signin") in ("claimed", "already_claimed", "absent")
        and extras.get("mail") in ("empty", "claimed")
    ):
        return False
    events = extras.get("events", [])
    if not events or events[0].get("step") != "zzz_benefits":
        return False
    last = previous["result_frame"]
    for item in events:
        pair = item.get("frames", [])
        if (
            not isinstance(pair, (tuple, list))
            or len(pair) != 2
            or not all(type(n) is int for n in pair)
            or pair[0] + 1 != pair[1]
            or not last <= pair[1] < row["pair"]
            or pair[0] <= previous["result_frame"]
        ):
            return False
        last = pair[1]
    return (
        events[0]["frames"][0] == previous["result_frame"] + 1
        and [(e["task"], e["step"]) for e in events if e.get("step") == "returned"]
        == [("signin", "returned"), ("mail", "returned")]
        and events[-1].get("step") == "returned"
        and last + 1 == row["pair"]
    )


def restore_agent(agent, rows, extras=None):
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
                    and (
                        previous["result_frame"] == row["frame"]
                        or benefits_link(previous, row, extras)
                    )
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
        if scene in {"ENTRY", "READY"} and row.get("login_prompt"):
            require(row["login_prompt"] in ("点击登录", "点击进入游戏"))
            obs.facts["login_prompt"] = row["login_prompt"]
        if scene == daily.agent.last and scene in daily.interactions:
            require(row.get("counter_retry") is True)
            obs.facts["counter_ready"] = True
        if scene == "CAFE_DIALOG" and row.get("cafe_continue") is True:
            obs.facts["cafe_continue"] = True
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


def after_closed_navigation(ledger, runs, monitor, base, profile):
    """Cold start only. An aborted teleport cannot spend or claim a reward."""
    old = json.loads(ledger.read_text(encoding="utf8"))
    current = monitor.view().get("current") or {}
    require(
        old.get("game") == "zzz"
        and old.get("version") == monitor.version
        and old.get("mode") == "production"
        and old.get("active") == "daily"
        and old.get("state") == "review"
        and old.get("closed") is True
        and old.get("disposition") == "abort"
        and not old.get("retained")
        and not old.get("daily_verified")
        and not old.get("farm_pending")
        and current.get("day") == game_day().isoformat()
        and current.get("node") == "D6"
        and not current.get("daily")
        and not current.get("spent")
        and not current.get("rounds")
        and current.get("failure")
        and current["failure"] == old.get("failure")
        and re.fullmatch("[a-f0-9]{32}", old["run_id"])
        and Path(old["executable"]) == profile.executable
    )
    require((runs / old["run_id"] / "summary.json").read_bytes() == ledger.read_bytes())
    rows = old["runs"]["daily"]["actions"]
    require(
        rows
        and rows[-1] == old["pending"]
        and (rows[-1]["scene"], rows[-1]["intent"])
        in {("DAILY_200", "go_lottery"), ("ENTRY", "enter")}
    )
    restore_agent(LocalAgent(base), rows, old.get("extras"))
    check_entries(monitor.root, ledger=ledger, closed_navigation=old)
    # Do not restore a command, a reward receipt or a control state. F2 must
    # determine the actual progress from the new instance.
    return {"closed_navigation_from": old["run_id"]}


def entry_only(old):
    """Only a supervised login can be discarded for a new recording."""
    rows = old["runs"]["daily"]["actions"]
    require(
        rows
        and rows[-1] == old["pending"]
        and not old["rewards"].get("claims")
        and not old["rewards"].get("actions")
        and not old.get("fund_steps")
        and all(
            (r["scene"], r["intent"]) in {("ENTRY", "enter"), ("READY", "enter_world")}
            for r in rows
        )
    )
    for incident in old.get("incidents", []):
        audit = incident.get("delegation") or {}
        decision = audit.get("decision") or {}
        if decision.get("choice") == "control":
            require(
                audit.get("operation") == "scene_changed"
                and not audit.get("completed_ns")
                or (
                    decision.get("scene") == "DATA_UPDATE_DIALOG"
                    and audit.get("operation") == "click_element"
                    and audit.get("completed_ns")
                )
            )


def ticket(old, window):
    return dict(
        prior=old["run_id"],
        day=game_day().isoformat(),
        pid=window.pid,
        hwnd=window.hwnd,
        process_started=window.process_started,
    )


def retained(ledger, runs, monitor, base, profile, window, budget, *, probe=False, recording=False):
    """Only a previous production hold for this profile, game day and exact process."""
    old = json.loads(ledger.read_text(encoding="utf8"))
    current = monitor.view().get("current") or {}
    if not probe and not recording and old.get("daily_verified"):
        return after_meter_hold(old, current, ledger, runs, monitor, profile, window, budget)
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
        and (
            old.get("pending")
            or (
                not probe
                and not old.get("runs", {}).get("daily", {}).get("actions")
                and old.get("code") == "LOCAL_REVIEW"
                and any(
                    x.get("choice") == "recover" and x.get("scene") == "ENTRY"
                    for x in old.get("external_reviews", [])
                )
            )
        )
        and not old.get("farm_pending")
        and not old.get("daily_verified")
        and not old.get("rewards", {}).get("pending")
        and current.get("day") == game_day().isoformat()
        and not current.get("rounds")
        and not current.get("spent")
        and re.fullmatch("[a-f0-9]{32}", old["run_id"])
        and Path(old["executable"]) == profile.executable
        and (
            recording
            or (old["pid"], old["hwnd"], old["process_started"])
            == (window.pid, window.hwnd, window.process_started)
        )
        and old["client_size"] == list(window.client_size)
        and old["monitor"] == window.monitor
    )
    require((runs / old["run_id"] / "summary.json").read_bytes() == ledger.read_bytes())
    rows = old["runs"]["daily"]["actions"]
    if rows:
        require(rows[-1] == old["pending"])
        # Older journals omitted the prompt. Restore it only from both
        # archived source frames and the exact sent command and receipt.
        if len(rows) == 1 and rows[0]["scene"] == "ENTRY" and "login_prompt" not in rows[0]:
            import copy

            row = rows[0]
            key = row["command"]["session_id"]
            log = runs / old["run_id"] / "daily" / "events.jsonl"
            if log.is_file():
                pair = [
                    e
                    for line in log.read_text(encoding="utf8").splitlines()
                    if (e := json.loads(line))["session"] == key
                    and e["source"]["frame"] in (row["pair"], row["frame"])
                ]
                if (
                    len(pair) == 2
                    and all(
                        e["scene"] == "ENTRY" and e["facts"].get("login_prompt") == "点击登录"
                        for e in pair
                    )
                    and pair[-1]["handling"].get("command") == row["command"]
                    and pair[-1]["handling"].get("receipt") == row["receipt"]
                ):
                    rows = copy.deepcopy(rows)
                    rows[0]["login_prompt"] = "点击登录"
        restore_agent(LocalAgent(base), rows, old.get("extras"))
    else:
        require(not old.get("pending") and not old["rewards"].get("claims"))
    check_entries(monitor.root, ledger=ledger, retained=old)
    if recording:
        require(
            not probe
            and (old["pid"], old["process_started"]) != (window.pid, window.process_started)
        )
        entry_only(old)
        stamp = ticket(old, window)
        require(json.loads((monitor.root / "recording.json").read_text("utf8")) == stamp)
        # A fresh HSM and fresh evidence. Never import the preceding login commands.
        return {**stamp, "resumed_from": old["run_id"], "saved_plan": old.get("saved_plan")}
    return {
        "resumed_from": old["run_id"],
        "pending": rows[-1] if rows else None,
        "rewards": old["rewards"],
        **{k: old[k] for k in ("extras", "login_gift") if k in old},
        "pid": old["pid"],
        "hwnd": old["hwnd"],
        "process_started": old["process_started"],
        "saved_plan": old.get("saved_plan"),
        "runs": {"daily": {"actions": rows, "inherited": len(rows)}},
    }


def after_meter_hold(old, current, ledger, runs, monitor, profile, window, budget):
    """Resume only the reversible DONE -> training navigation, before any farm."""
    top = old
    if old.get("resume_meter"):
        # The former trace adapter could fail before the first command.
        # Only walk back one such journal, with its unchanged navigation receipt.
        parent = old.get("resumed_from", "")
        require(
            re.fullmatch("[a-f0-9]{32}", parent)
            and old.get("code") == "UNSUPPORTED_GAME"
            and current.get("day") == game_day().isoformat()
            and current.get("node") == "D6"
            and current.get("failure") == old.get("failure")
            and current.get("extras") == old.get("extras")
            and current.get("rounds") == current.get("spent") == 0
            and not current.get("observed")
            and not any(
                k in old for k in ("runs", "plan", "meter_return", "meter_verified", "campaign")
            )
        )
        original = json.loads((runs / parent / "summary.json").read_text("utf8"))
        require(
            original["run_id"] == parent
            and all(
                original.get(k) == v
                for k, v in old.items()
                if k
                not in (
                    "run_id",
                    "resumed_from",
                    "resume_meter",
                    "code",
                    "message",
                    "failure",
                    "incidents",
                )
            )
        )
        old, current = original, original["campaign"]
    last = old.get("runs", {}).get("daily", {})
    nav = old.get("closing") or []
    command = old.get("pending") or {}
    rid = old.get("run_id", "")
    require(
        old.get("mode") == "production"
        and old.get("game") == "zzz"
        and old.get("version") == monitor.version
        and old.get("state") == "review"
        and old.get("closed") is False
        and old.get("retained") is True
        and old.get("disposition") == "hold"
        and old.get("code") == "F2_REVIEW"
        and old.get("active") == "daily"
        and old.get("daily_verified") is True
        and old.get("free_fund") is True
        and not old.get("resume_meter")
        and old.get("farm_pending") is False
        and not old.get("rewards", {}).get("pending")
        and not old.get("restore_random")
        and not old.get("plan")
        and current == old.get("campaign")
        and current.get("node") == "D6"
        and current.get("day") == game_day().isoformat()
        and current.get("daily") is True
        and current.get("activity") == 400
        and current.get("farming") == "meter_unknown"
        and current.get("failure") == old.get("failure")
        and current.get("planned") == 0
        and current.get("rounds") == current.get("spent") == 0
        and not current.get("observed")
        and 0 <= budget <= current["budget"]
        and last.get("verified") is True
        and last.get("meter_exhausted") is True
        and last.get("power_after") is None
        and (last.get("last") or {}).get("scene") == "DONE"
        and len(nav) == 1
        and nav[0].get("scene") == "DONE"
        and nav[0].get("step") == "click_element"
        and command == {"phase": "closing", "step": "click_element", "frame": nav[0]["frame"]}
        and re.fullmatch("[a-f0-9]{32}", rid)
        and Path(old["executable"]) == profile.executable
        and (old["pid"], old["hwnd"], old["process_started"])
        == (window.pid, window.hwnd, window.process_started)
        and old["client_size"] == list(window.client_size)
        and old["monitor"] == window.monitor
    )
    require(
        re.fullmatch("[a-f0-9]{32}", top["run_id"])
        and (runs / top["run_id"] / "summary.json").read_bytes() == ledger.read_bytes()
    )
    check_entries(monitor.root, ledger=ledger, retained=top)
    return dict(
        resumed_from=top["run_id"],
        resume_meter=True,
        active="daily",
        pending=command,
        **{
            k: old[k]
            for k in (
                "pid",
                "hwnd",
                "process_started",
                "rewards",
                "extras",
                "login_gift",
                "activity_reward_source",
                "daily_verified",
                "farm_pending",
            )
            if k in old
        },
    )
