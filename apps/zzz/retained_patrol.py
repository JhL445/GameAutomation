"""Reconcile an owned patrol from its receipts, never from saved click coordinates."""

import json
import re
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from apps.growth import read

from .build import SUNBRINGER
from .monitor import capacity_review, check_entries, final_meter_review, game_day
from .resume import require
from .strategy import Selection
from .submachines import LocalAgent, Proposal


def events(runs, start):
    found = {}
    seen = set()
    while start:
        require(re.fullmatch("[0-9a-f]{32}", start) and start not in seen)
        seen.add(start)
        folder = runs / start
        summary = read(folder / "summary.json")
        require(summary["run_id"] == start and summary["game"] == "zzz")
        with (folder / "disc" / "events.jsonl").open(encoding="utf8") as f:
            for line in f:
                row = json.loads(line)
                key = row["session"], row["source"]["frame"]
                require(key not in found)
                found[key] = row
        start = summary.get("resumed_from") if summary.get("resume_patrol") else None
    return found


def restore(agent, rows, runs, start):
    """Reconstruct the state *after* the last SENT. Never restore a visual pair."""
    require(agent.route == "disc" and rows)
    records = events(runs, start)
    patrol = agent.controller
    previous = None
    end = 0
    for row in rows:
        cmd = row["command"]
        rc = row.get("receipt") or {}
        sid = cmd["session_id"]
        rec = records[sid, row["frame"]]
        h = rec["handling"]
        scene = row["scene"]
        require(
            rc.get("state") == "SENT"
            and cmd["origin"] == "WGC"
            and row["frame"] == cmd["frame_id"] == rc["frame_id"]
            and rc["session_id"] == sid
            and h["receipt"] == rc
            and h["command"] == cmd
            and scene == rec["scene"]
            and (sid, row["pair"]) in records
            and row["pair"] == h["basis"]
            and rec["source"]["captured_ns"] == cmd["captured_ns"]
            and end < cmd["captured_ns"] < rc["completed_ns"]
        )
        if previous:
            require(
                previous["result"] == scene
                and previous["result_frame"] == row["frame"]
                and previous.get("result_session", previous["command"]["session_id"]) == sid
            )
        prop = Proposal(**h["proposal"])
        require(
            row["intent"] == prop.intent
            and cmd["operation"] == prop.operation
            and cmd["box_client"] == prop.box
        )
        obs = SimpleNamespace(
            scene=scene,
            facts=rec["facts"],
            frame=SimpleNamespace(frame_id=row["frame"], captured_ns=cmd["captured_ns"]),
        )
        if scene == "DISC_DETAIL":
            # A previous mark is an immutable fact, not a new opportunity to classify it.
            require(
                patrol.phase == "DETAIL" and prop.intent in {"lock", "discard", "back_to_rewards"}
            )
            if prop.intent == "back_to_rewards" and not patrol.mark:
                patrol.keep = h.get("intentional_keep") is True
                patrol.needs_review |= not patrol.keep
        else:
            proposed = patrol.propose(obs)
            require(
                proposed
                and proposed.intent == prop.intent
                and proposed.box == prop.box
                and proposed.operation == prop.operation
            )
        end = rc["completed_ns"]
        patrol.sent(obs, prop, end)
        if row.get("capacity_rejected"):
            from .recycle import restore_cursor

            restore_cursor(patrol, row["intent"], row["capacity_rejected"]["slots"])
        previous = row
    require("result" not in previous and not patrol.done)
    loc = agent.workflow.locator
    loc.current = h["node"]
    loc.after = end
    return end


def retained(ledger, runs, monitor, base, profile, window, budget):
    old = read(ledger)
    current = monitor.view().get("current") or {}
    c = old.get("campaign") or {}
    require(
        old.get("game") == "zzz"
        and old.get("version") == monitor.version
        and old.get("state") == "review"
        and old.get("mode") == "production"
        and (not c.get("disc_recycle") or c["disc_recycle"].get("state") == "verified")
        and old.get("retained")
        and old.get("closed") is False
        and (old.get("disposition") == "hold" or final_meter_review(old) or capacity_review(old))
        and old.get("active") == "disc"
        and old.get("daily_verified")
        and old.get("pending")
        and not old["rewards"].get("pending")
        and old["failure"]["phase"] == "patrol"
        and c.get("failure") == current.get("failure") == old["failure"]
        and current["id"] == c["id"]
        and current["node"] == c["node"] == "D6"
        and c["day"] == game_day().isoformat()
        and c["activity"] == 400
        and c["daily"]
        and c["budget"] == budget
        and c["farming"] == "running"
        and not c["spent"]
        and not c["rounds"]
        and c["kind"] == "disc"
        and c["stage"] == SUNBRINGER.stage
        and c["cost"] == SUNBRINGER.cost
        and c["target"] == monitor.view()["snapshot"]["target"] == SUNBRINGER.target
        and c["rules"] == "perfect-v1"
        and c["source"] in {"external", "history"}
        and old["plan"] == asdict(Selection(SUNBRINGER, c["source"]))
        and (
            "daily" in old["runs"]
            or (
                old.get("meter_verified", {}).get("power") == c["before"]
                and old.get("resume_meter")
                and old.get("meter_return")
            )
        )
        and c["planned"] == min(c["before"], budget) // c["cost"]
        and c["planned"] > 0
        and re.fullmatch("[0-9a-f]{32}", old["run_id"])
        and Path(old["executable"]) == profile.executable
        and (old["pid"], old["hwnd"], old["process_started"])
        == (window.pid, window.hwnd, window.process_started)
        and old["client_size"] == list(window.client_size)
        and old["monitor"] == window.monitor
    )
    root = runs / old["run_id"]
    require(
        not (root / "stop").exists() and (root / "summary.json").read_bytes() == ledger.read_bytes()
    )
    rows = old["runs"]["disc"]["actions"]
    require(rows and rows[-1] == old["pending"])
    agent = LocalAgent(base, "disc", budget=c["planned"] * c["cost"])
    restore(agent, rows, runs, old["run_id"])
    require([list(x) for x in agent.controller.rounds] == c.get("observed", {}).get("pairs", []))
    check_entries(monitor.root, ledger=ledger, retained=old)
    data = {
        k: old[k]
        for k in (
            "pid",
            "hwnd",
            "process_started",
            "pending",
            "rewards",
            "daily_verified",
            "farm_pending",
            "activity_reward_source",
            "plan",
            "campaign",
        )
    }
    data.update(
        {
            k: old[k]
            for k in ("extras", "login_gift", "resume_meter", "meter_verified", "meter_return")
            if k in old
        }
    )
    if capacity_review(old):
        data["check_capacity"] = True
    if "capacity_ack" in old:
        ack = old["capacity_ack"]
        require(
            c.get("stop_reason") == "disc_inventory_full"
            and rows[-1]["intent"] == "DISC_AGAIN"
            and ack["receipt"]["state"] == "SENT"
            and ack["receipt"]["frame_id"] == ack["frame"] == ack["command"]["frame_id"]
            and ack["receipt"]["session_id"] == ack["command"]["session_id"]
            and ack["command"]["box_client"] == [1127, 623, 1135, 631]
        )
        data["capacity_ack"] = ack
        data["check_capacity"] = True
    data.update(
        resume_patrol=True,
        resumed_from=old["run_id"],
        runs={
            **({"daily": old["runs"]["daily"]} if "daily" in old["runs"] else {}),
            "disc": {"actions": rows, "inherited": len(rows)},
        },
    )
    return data


def capacity_dialog(image):
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(image)
    return all(
        lines.line("capacity." + name, rect, ("light", 165), score=0.93) == label
        for name, rect, label in (
            ("body", (750, 502, 1170, 550), "驱动盘数量已达到可拥有上限"),
            ("left", (750, 605, 902, 652), "前往拆解"),
            ("right", (1083, 602, 1180, 653), "确定"),
        )
    )


def rejected_repeat(patrol, count):
    """Return to an already inspected result. Its next action can only be Finish."""
    require(
        patrol.phase == "CHARGED"
        and patrol.runs
        and patrol.slots is None
        and type(count) is int
        and 0 < count < 8
        and len(patrol.history) >= count
        and patrol.rounds[-1][1] == patrol.power
        and not patrol.item
        and not patrol.mark
    )
    patrol.phase, patrol.budget = "RESULT", 0
    patrol.slots, patrol.index = list(range(count)), count


def finish_after_capacity(o, patrol, ack):
    """Verify the only allowed exit when the grey repeat button breaks the result template."""
    receipt = (ack or {}).get("receipt") or {}
    cmd = (ack or {}).get("command") or {}
    return bool(
        receipt.get("state") == "SENT"
        and receipt.get("action") == "reviewed_click"
        and cmd.get("operation") == "click_element"
        and cmd.get("session_id")
        and receipt.get("session_id") == cmd["session_id"]
        and type(ack.get("frame")) is int
        and receipt.get("frame_id") == ack.get("frame") == cmd.get("frame_id")
        and list(cmd.get("box_client") or ()) == [1127, 623, 1135, 631]
        and type(receipt.get("completed_ns")) is int
        and o.frame.captured_ns > receipt["completed_ns"]
        and o.scene == "DISC_RESULT"
        and patrol.phase == "RESULT"
        and patrol.budget == 0
        and patrol.slots
        and patrol.index == len(patrol.slots)
        and o.detail == "L3"
        and set(o.issues) == {"disc_slots_unverified"}
        and o.confidence.scene == "high"
        and not set(o.confidence.reasons) - {"disc_slots_unverified"}
        and o.facts.get("cost") == 60
        and o.facts.get("finish_only_drops") == patrol.slots
        and o.facts.get("power") in (patrol.power, patrol.power + 1)
    )


def supervised(provider):
    """Either a listening mailbox or a game-bound synchronous Claude session."""
    from apps.claude_control import ClaudeControl

    if isinstance(provider, ClaudeControl):
        return (
            provider.mode == "live"
            and provider.bound_game == "zzz"
            and bool(provider.thread)
            and provider.thread == provider.cfg.resume
        )
    return bool(provider and getattr(provider, "session", None))


def resume_campaign(campaign, provider, status):
    """Keep the frozen plan, original day, cost and batch ceiling."""
    require(supervised(provider))
    campaign.advisor = provider
    campaign.run = status["campaign"]
    campaign.limit = campaign.run["planned"]
    campaign.target = campaign.run["target"]
    campaign.selection = Selection(SUNBRINGER, campaign.run["source"])
    for key in ("disposition", "error", "failure"):
        campaign.run.pop(key, None)
    if "observed" in campaign.run:
        record = campaign.run["observed"]
        record["pairs"] = [tuple(pair) for pair in record["pairs"]]
    campaign.check_day()
    for step in ("full", "daily_verified", "disc"):
        campaign.run["node"] = campaign.workflow.signal(step)
    campaign.run.update(refresh="pending")
    campaign.monitor.update(campaign.run)
