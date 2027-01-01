"""CN NTE daily. Dry plan by default. --execute starts an owned client."""

import argparse
import os
import json
import re
import time
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from apps.nte.agent import COSTS, STAGE, VERSION, Login, Routine, require
from apps.nte.session import ROOT, TRACES, Session
from apps.nte.strategy import DOVE, GALLERY_REFERENCE, choose, gallery_compatible
from ext_intf import FrameCapture, Manager, WindowManager, load_profile
from ext_intf.control import InputController


def check_version(profile):
    """Record the selected package. Only the official launch button admits entry."""
    from configparser import ConfigParser

    cfg = profile.launcher.parent / "NTELauncher" / "UserData" / "Config" / "Config.ini"
    parser = ConfigParser(interpolation=None, strict=False)
    parser.read_string(cfg.read_bytes().decode("utf-8-sig", errors="replace"))
    active = parser.get("MulClient", "Category", fallback="")
    value = (
        parser.get("Game_" + active, "Version", fallback="")
        if active
        else parser.get("Game", "Version_", fallback="")
    )
    return value if re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", value) else None


class Journal:
    """Leave uncertain claims pending across crashes, even across a reset."""

    def __init__(self, folder, *, resume_signin=False, resume_tasks=False, resume_city=False):
        self.path = folder / "latest.json"
        self.previous = (
            json.loads(self.path.read_text(encoding="utf8")) if self.path.exists() else {}
        )
        if resume_city:
            if self.previous.get("pending") == "refill":
                require(
                    self.previous.get("gallery_step") == "book"
                    and not self.previous.get("spent")
                    and self.previous.get("node") == "supply",
                    "CHECK_REFILL_OWNER",
                )
                self.data = dict(self.previous)
                return
            require(
                self.previous.get("pending")
                in (
                    None,
                    "collect_income",
                    "send_present",
                    "city_points",
                    "claim_80",
                    "claim_40",
                    "collect_points",
                    "all_boxes",
                    "claim_pass",
                    "free_levels",
                ),
                "PENDING_CLAIM",
            )
            self.data = dict(self.previous)
            return
        if resume_signin:
            require(gift_checkpoint(self.previous), "GIFT_CHECKPOINT")
            self.data = dict(self.previous)
            return
        if resume_tasks:
            require(
                self.previous.get("pending")
                in (
                    None,
                    "initial_claim",
                    "login_points",
                    "claim_80",
                    "collect_points",
                    "all_boxes",
                    "claim_pass",
                ),
                "PENDING_CLAIM",
            )
            self.data = dict(self.previous)
            return
        require(not self.previous.get("pending"), "PENDING_CLAIM")
        self.data = {
            "game": "nte",
            "version": VERSION,
            "stage": STAGE,
            "source": "local_fallback",
            "status": "running",
            "spent": 0,
            "restarts": 0,
            "pending": None,
        }
        folder.mkdir(exist_ok=True, parents=True)

    def __call__(self, **fields):
        if "pending" in fields and fields["pending"] is None and self.data.get("pending"):
            # Reaching the receipt screen is not yet reconciliation.
            for row in self.data.get("incidents", ()):
                proof = row.get("delegation", {})
                if (
                    row.get("status") == "open"
                    and proof.get("verified_pair")
                    and proof.get("awaiting_ledger") == self.data["pending"]
                ):
                    row.update(
                        status="recovered",
                        result=proof["verified_pair"][-1],
                        ended_at=datetime.now(UTC).isoformat(),
                    )
                    proof["settled"] = True
        self.data.update(fields, updated=datetime.now(UTC).isoformat())
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf8")
        # A short-lived reader may deny FILE_SHARE_DELETE on Windows. Retry
        # only the atomic rename, never the game operation that preceded it.
        for delay in (0.025, 0.05, 0.1, 0.2, 0.4, None):
            try:
                tmp.replace(self.path)
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
        if (
            getattr(self, "cancel", None)
            and self.cancel.is_set()
            and fields.get("status") != "review"
        ):
            require(False, "CANCELLED")
        print(json.dumps(fields, ensure_ascii=False), flush=True)


def game_day(now=None):
    # CN daily resets at 05:00 China time.
    return ((now or datetime.now(UTC)).astimezone(UTC) + timedelta(hours=3)).date().isoformat()


def gift_checkpoint(row):
    """Only a held free login receipt can use this recovery path."""
    point = row.get("trace_point") or {}
    day = (row.get("gift") or {}).get("day")
    try:
        when = datetime.fromisoformat(row["updated"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        row.get("game") == "nte"
        and row.get("mode") == "production"
        and row.get("status") == "review"
        and row.get("node") == "world"
        and row.get("reason") == "GIFT_PROMPT"
        and row.get("preserved") is True
        and row.get("pending") == "claim_signin"
        and row.get("spent") == 0
        and point.get("event") == "result"
        and point.get("observed") == "GIFT_RECEIPT"
        and str(point.get("trace")).endswith("-claim_signin")
        and type(day) is int
        and 1 <= day <= 7
        and when.tzinfo is not None
        and game_day(when) == game_day()
    )


def resume_gift(manager, vision, advisor, journal):
    """Reconcile a delivered free gift on the same client. No claim is sent."""
    import psutil

    row, live = journal.previous, manager.status()
    require(
        advisor
        and live.get("state") == "ON_TARGET"
        and live["pid"] == row.get("owned_pid")
        and psutil.Process(live["pid"]).create_time() == row["owned_started"]
        and check_version(manager.p) == row["package"],
        "GIFT_OWNER",
    )
    with FrameCapture(manager.p, reference_1080=True, shared=advisor is not None, fps=3) as camera:
        probe = Session(camera, None, vision, None)
        a, b = camera.read(), camera.read()
        require(
            a.session_id == b.session_id
            and a.frame_id + 1 == b.frame_id
            and all(
                f.origin == "WGC"
                and f.input_ready
                and f.window.is_foreground
                and f.window.hwnd == live["hwnd"]
                and f.window.pid == live["pid"]
                and f.window.process_started == row["owned_started"]
                and vision.read(f.pixels) == "GIFT_RECEIPT"
                and probe.prompt(f, "GIFT_RECEIPT")
                for f in (a, b)
            ),
            "GIFT_CHANGED",
        )
        journal(
            gift_receipt=True,
            pending=None,
            prompt=probe.state["prompt"],
            gift_source=row["trace"],
            gift_point=row["trace_point"],
        )
        result = advisor.review(
            "nte",
            "world",
            "exhausted",
            1,
            1,
            b,
            control={
                "episode": b.session_id,
                "allowed": ["relocate", "hold", "escalate", "abort"],
                "targets": {"relocate": ["GIFT_RECEIPT"]},
                "observed": "GIFT_RECEIPT",
                "detail": "Confirmed obtained items and close prompt twice after a free event. No payment. Relocate only to dismiss receipt once, check same tile and resume daily.",
            },
        )
        journal(gift_review=result)
        if result and result["choice"] == "abort":
            require(psutil.Process(live["pid"]).create_time() == row["owned_started"], "GIFT_OWNER")
            manager.close(expected_pid=live["pid"])
            journal(preserved=False)
        require(
            result and result["choice"] == "relocate" and result["scene"] == "GIFT_RECEIPT",
            "GIFT_REVIEW",
        )
    return live


def already_complete(row, account, day):
    """Only trust this account's confirmed production result on the same CN day."""
    required = {
        "game": "nte",
        "version": VERSION,
        "mode": "production",
        "day": day,
        "account": account,
        "status": "complete",
        "activity": 100,
        "boxes": 5,
        "pass_tasks": 4,
    }
    if row.get("gallery_step") and (
        row["gallery_step"] != "done" or row.get("pass_rewards") != "verified"
    ):
        return False
    return (
        row.get("signin") in ("seven_claimed", "today_claimed")
        and row.get("pending") is None
        and all(row.get(k) == v for k, v in required.items())
    )


def dove_trial(port, journal, day, account):
    """An isolated single settlement. No production history, daily or pass claims."""
    from apps.nte.strategy import TARGET, Plan

    plan = Plan(account, day, TARGET, *DOVE, "experiment")
    journal(
        day=day,
        account=account,
        stage=DOVE,
        source=plan.source,
        trace=str(port.s.folder),
    )
    port.go("guide", "nte_guide", "INDEX", "DAILY_DONE", "LOGIN_TASK", "DAILY20")
    require(port.travel(plan) == "DOVE", "STAGE_CHANGED")
    result = Routine(port, journal, plan=plan).challenge("DOVE", costs=(40,))
    journal(scene=result, action="trial_verified")
    return "complete"


def stale_mail_return(prev):
    """The independent inbox reader advanced VI, but no phone navigation was sent."""
    from visual_processing.demonstration import events

    try:
        extra, point = prev["extras"], prev["trace_point"]
        if not (
            prev["node"] == "world"
            and prev["scene"] in ("WORLD", "DOOR")
            and prev["mode"] == "production"
            and prev["reason"] == "STALE_FRAME"
            and prev["day"] == extra["day"] == game_day()
            and not prev.get("city_phase")
            and not prev.get("pending")
            and not prev.get("spent")
            and not prev.get("signin")
            and extra["mail"] in ("claimed", "empty")
            and extra["events"][-1]["step"] == "returned"
            and point["intent"] == "phone"
            and point["event"] == "decision"
            and re.fullmatch(r"[0-9]+-phone", point["trace"])
        ):
            return False
        folder = Path(prev["trace"]) / point["trace"]
        if not folder.resolve().is_relative_to((TRACES / "daily").resolve()):
            return False
        rows = events(folder)
        if [r["event"] for r in rows] != ["begin", "frame", "frame", "decision", "error"]:
            return False
        cmd = rows[-2]["command"]
        return (
            rows[-1]["code"] == "STALE_FRAME"
            and cmd["operation"] == "escape"
            and cmd["session_id"] == point["session_id"]
            and cmd["frame_id"] == point["frame_id"]
            and cmd["frame_id"] < extra["events"][-1]["frames"][0]
        )
    except (KeyError, IndexError, OSError, ValueError, TypeError):
        return False


def resume_entry(manager, vision, advisor, journal):
    """Adopt only our preserved, idle login instance. Never resume a claim."""
    import psutil

    prev = journal.previous
    inbox = stale_mail_return(prev)
    live = manager.status()
    require(
        advisor
        and live["state"] == "ON_TARGET"
        and prev.get("preserved")
        and (prev.get("node") == "login" or inbox)
        and prev.get("status") == "review"
        and not prev.get("pending")
        and prev.get("spent") == 0
        and prev.get("scene") in (None, "ENTRY", "MONTHLY", "MONTHLY_RECEIPT", "WORLD", "DOOR")
        and live["pid"] == prev.get("owned_pid")
        and psutil.Process(live["pid"]).create_time() == prev.get("owned_started"),
        "ENTRY_OWNER",
    )
    with FrameCapture(manager.p, reference_1080=True, shared=advisor is not None, fps=3) as camera:

        def pair(scene=None):
            a, b = camera.read(), camera.read()
            scene = scene or vision.read(a.pixels)
            possible = {
                None: ("ENTRY", "MONTHLY", "WORLD", "DOOR"),
                "ENTRY": ("MONTHLY", "MONTHLY_RECEIPT", "WORLD", "DOOR"),
                "MONTHLY": ("MONTHLY_RECEIPT", "WORLD", "DOOR"),
                "MONTHLY_RECEIPT": ("WORLD", "DOOR"),
                "WORLD": ("WORLD", "DOOR"),
                "DOOR": ("WORLD", "DOOR"),
            }
            require(scene in possible[prev.get("scene")], "ENTRY_UNKNOWN")
            require(
                a.session_id == b.session_id
                and a.frame_id + 1 == b.frame_id
                and all(
                    f.origin == "WGC"
                    and f.input_ready
                    and f.window.pid == live["pid"]
                    and f.window.process_started == prev["owned_started"]
                    and f.window.hwnd == live["hwnd"]
                    and vision.read(f.pixels) == scene
                    for f in (a, b)
                ),
                "ENTRY_CHANGED",
            )
            return b, scene

        f, scene = pair()
        if inbox:
            require(
                scene in ("WORLD", "DOOR") and prev["package"] == check_version(manager.p),
                "MAIL_CHANGED",
            )
            journal.data.update(
                entry_review="verified_mail_return",
                entry_source=prev["trace"],
                extras=prev["extras"],
            )
            return live
        # No claim was sent. The normal login loop will check a fresh pair,
        # including the free prompt, before it can perform an input.
        if (
            prev.get("scene") == "ENTRY"
            and scene in ("MONTHLY", "MONTHLY_RECEIPT", "WORLD", "DOOR")
            and prev.get("day") == game_day()
            and prev.get("package") == check_version(manager.p)
            and (prev.get("trace_point") or {}).get("event") == "stop"
            and prev.get("reason") == "UNVERIFIED"
        ):
            journal.data.update(entry_review="reobserved_login_panel", entry_source=prev["trace"])
            return live
        # A prior verified world observation may be resumed locally. The normal
        # login guard still requires eight continuous seconds before navigation.
        prior = (prev.get("external_reviews") or [{}])[-1]
        if (
            scene in ("WORLD", "DOOR")
            and prev.get("scene") == scene
            and prev.get("day") == game_day()
            and prev.get("package") == check_version(manager.p)
            and prior.get("choice") == "observe"
            and prior.get("scene") == scene
            and prior.get("session_id") == prev.get("trace_point", {}).get("session_id")
        ):
            journal.data.update(entry_review="reobserved_world", entry_source=prev["trace"])
            return live
        result = advisor.review(
            "nte",
            "login",
            "timeout",
            1,
            1,
            f,
            control={
                "episode": f.session_id,
                "allowed": ["relocate", "hold", "escalate", "abort"],
                "targets": {"relocate": [scene]},
                "observed": scene,
                "previous": prev.get("scene"),
                "detail": "New anchors agree. Confirm candidate to resume. MONTHLY_RECEIPT is obtained items; close only, never re-claim.",
            },
        )
        if result and result["choice"] == "abort":
            require(
                manager.status().get("pid") == live["pid"]
                and psutil.Process(live["pid"]).create_time() == prev["owned_started"],
                "ENTRY_OWNER",
            )
            manager.close(expected_pid=live["pid"])
        require(
            result and result["choice"] == "relocate" and result["scene"] == scene, "ENTRY_REVIEW"
        )
        after, _ = pair(scene)
        require(after.captured_ns > f.captured_ns, "STALE_ENTRY")
        journal.data.update(entry_review=result, entry_source=prev.get("trace"))
    return live


def coin_trial(vision, source, session, pid, proposal):
    """A one-session proposal can select only the existing bounded key sequence.

    The changed lead portrait comes from a verified pre-entry pair. Do not train
    the shared templates or infer permission to repeat from that observation.
    """
    from apps.combo_data import HOUDINI
    from apps.combo_library import Battle, Combo, NTE_TEAM
    from visual_processing.demonstration import events, load_image
    from visual_processing.games.field import patch
    from copy import copy
    import hashlib

    require(
        proposal.get("choice") == "trial"
        and proposal.get("steps") == [list(s) for s in HOUDINI]
        and proposal.get("reason"),
        "TRIAL_PLAN",
    )
    rows = events(source)
    basis = [e for e in rows if e["event"] == "frame"][:2]
    require(
        len(basis) == 2
        and all(
            e["frame"]["session_id"] == session and e["frame"]["pid"] == pid and e["input_ready"]
            for e in basis
        )
        and basis[1]["frame"]["frame_id"] == basis[0]["frame"]["frame_id"] + 1
        and rows[-1].get("scene") == "DOOR",
        "TRIAL_SOURCE",
    )
    images = [load_image(source, e) for e in basis]
    require(all(vision.read(im) == "ARRIVED" for im in images), "TRIAL_SCENE")
    box = vision.portraits[0][0]
    lead = patch(images[0], box).copy()
    candidate = copy(vision)
    candidate.portraits = [(box, lead), *vision.portraits[1:]]
    require(all(candidate.team(im) for im in images), "TRIAL_PARTY")
    identity = hashlib.sha256(lead.tobytes()).hexdigest()[:16]
    party = ("lead-" + identity, *NTE_TEAM[1:])
    return Combo(
        "nte.houdini.vi.trial",
        Battle("nte", "1.6.8", *STAGE, party, 1),
        HOUDINI,
        session,
        approved=False,
    ), candidate.portraits


def resume_free_tasks(manager, vision, advisor, previous, account, team_plan=None):
    """Reconstruct a proven successor, never replay the original action."""
    import psutil
    from visual_processing.demonstration import events, load_image
    from apps.nte.agent import ROUTE, Step, settlement

    live = manager.status()
    paths = {
        "tasks": ("PASS", "TASKS_READY"),
        "initial_claim": ("TASKS_READY", "TASKS_OPEN"),
        "to_daily": ("TASKS_OPEN", "LOGIN_TASK"),
        "login_points": ("LOGIN_TASK", "DAILY20"),
        "find_energy": ("DAILY20", "MATERIALS"),
        "map": ("MATERIALS", "MAP"),
        "teleport": ("MAP", "ARRIVED"),
        "approach": ("ARRIVED", "DOOR"),
        "open_book": ("DOOR", "BOOK"),
        "coins": ("BOOK", "COIN"),
        "enter": ("COIN", "FIGHT"),
        "claim_80": ("PAY", "DOUBLE"),
    }
    action = previous.get("action")
    after_farm = previous.get("spent") == sum(COSTS)
    failed_write = after_farm and previous.get("reason") == "PermissionError" and action == "tasks"
    if after_farm:
        paths = {
            "leave": ("SINGLE", "WORLD"),
            "open_pass": ("WORLD", "PASS"),
            "tasks": ("PASS", "TASKS_RETURN"),
            "check_progress": ("TASKS_RETURN", "TASKS_EARNED"),
            "collect_points": ("TASKS_EARNED", "BOXES"),
            "all_boxes": ("BOXES", "PRIZES"),
            "dismiss": ("PRIZES", "DAILY_DONE"),
            "back": ("DAILY_DONE", "TASKS_FINAL"),
            "claim_pass": ("TASKS_FINAL", "PASS_DONE"),
        }
        require(
            previous.get("plan", {}).get("stage") == STAGE[0]
            and type(previous.get("balance")) is int
            and previous.get("team_review", {}).get("choice") == "recover",
            "TRIAL_LEDGER",
        )
        live["confirmed_spend"] = sum(COSTS)
    require(action in paths, "TASK_ACTION")
    prior, target = paths[action]
    if action in (
        "map",
        "find_energy",
        "teleport",
        "approach",
        "open_book",
        "coins",
        "enter",
        "claim_80",
    ):
        require(previous.get("plan", {}).get("stage") == STAGE[0], "TASK_PLAN")
    step = (
        Step("claim_80", (632, 350), ("DOUBLE",), True)
        if prior == "PAY"
        else Step("leave", (360, 465), ("WORLD", "DOOR"))
        if prior == "SINGLE"
        else ROUTE[prior]
    )
    expected_node = {
        "FIGHT": "entry",
        "DOUBLE": "pay",
        "BOXES": "boxes",
        "PRIZES": "boxes",
        "DAILY_DONE": "boxes",
        "TASKS_FINAL": "pass",
        "PASS_DONE": "pass",
    }.get(target, "daily")
    require(
        previous.get("day") == game_day()
        and previous.get("account") == account
        and previous.get("mode") == "production"
        and previous.get("status") == "review"
        and previous.get("preserved")
        and previous.get("pending") == (action if step.claim else None)
        and (after_farm or previous.get("spent") in ((0, 80) if target == "DOUBLE" else (0,)))
        and (
            previous.get("node") == expected_node
            or (
                action == "collect_points"
                and previous.get("node") == "daily"
                and previous.get("task_review", {}).get("scene") == "TASKS_EARNED"
            )
        )
        and (failed_write or previous.get("reason") in ("UNVERIFIED", "NODE_REVIEW"))
        and previous.get("package") == check_version(manager.p)
        and live["state"] == "ON_TARGET"
        and live["pid"] == previous["owned_pid"]
        and psutil.Process(live["pid"]).create_time() == previous["owned_started"],
        "TASK_OWNER",
    )
    folder = (Path(previous["trace"]) / previous["trace_point"]["trace"]).resolve()
    require(
        folder.is_relative_to((TRACES / "daily").resolve()) and folder.name.endswith("-" + action),
        "TASK_TRACE",
    )
    rows = events(folder)
    if action == "collect_points":
        require(rows[-1].get("prior_view") == "boxes.TASKS_EARNED", "BOX_ORIGIN")
    sent = [e for e in rows if e["event"] == "receipt"]
    finished = (
        rows[-1]["event"] == "result" and rows[-1]["scene"] in ("TASKS_OPEN", "TASKS_RETURN")
        if failed_write
        else rows[-1]["event"] == "stop" and rows[-1]["action"] == action
    )
    require(len(sent) == 1 and sent[0]["state"] == "SENT" and finished, "TASK_RECEIPT")
    commands = [e for e in rows if e["event"] == "decision"]
    if isinstance(step.move, tuple):
        x, y = step.move
        location = (
            commands[0]["command"].get("box_client") == [2 * x - 5, 2 * y - 5, 2 * x + 5, 2 * y + 5]
            if commands
            else False
        )
    else:
        location = bool(commands and commands[0]["command"].get("operation") == step.move)
    pre = [
        e for e in rows if e["event"] == "frame" and e["frame"]["frame_id"] <= sent[0]["frame_id"]
    ][-2:]
    require(
        len(commands) == 1
        and commands[0]["intent"] == action
        and len(pre) == 2
        and location
        and commands[0]["command"]["session_id"] == sent[0]["session_id"]
        and commands[0]["command"]["frame_id"] == sent[0]["frame_id"]
        and all(
            e["frame"]["session_id"] == sent[0]["session_id"]
            and vision.read(load_image(folder, e)) == prior
            for e in pre
        ),
        "TASK_BASIS",
    )
    pair = [e for e in rows if e["event"] == "frame"][-2:]
    require(
        len(pair) == 2
        and all(
            e["frame"]["pid"] == live["pid"]
            and e["frame"]["hwnd"] == live["hwnd"]
            and e["frame"]["session_id"] == sent[0]["session_id"]
            and sent[0]["completed_ns"] < e["frame"]["captured_ns"] < time.perf_counter_ns()
            and vision.read(load_image(folder, e)) == target
            for e in pair
        )
        and time.perf_counter_ns() - sent[0]["completed_ns"] < 900_000_000_000,
        "TASK_PROOF",
    )
    if target == "DOUBLE":
        from visual_processing.games.resource import Counter

        meta = previous.get("team_trial") or {}
        if previous["spent"]:
            require(
                previous.get("team_review", {}).get("choice") == "recover"
                and previous.get("reconciled", {}).get("session_id") != sent[0]["session_id"]
                and previous.get("reconciled", {}).get("node") == "pay",
                "TRIAL_LEDGER",
            )
        live["confirmed_spend"] = previous["spent"] + 80
        remaining = "40" if previous["spent"] else "80+40"
        require(
            team_plan
            and previous.get("package") == "1.6.8"
            and meta.get("evidence")
            and previous.get("scene") == "PAY"
            and previous.get("stage") == list(STAGE),
            "TRIAL_RESULT",
        )
        amount = vision.balance(Counter(), target, [load_image(folder, e) for e in pair])
        settlement(previous["balance"], 80, target, amount)
        live["first_receipt"] = amount
        sources = [
            q
            for q in (TRACES / "daily").glob("*/001-approach")
            if q.resolve().is_relative_to((TRACES / "daily").resolve())
            and any(e.get("frame", {}).get("session_id") == meta["evidence"] for e in events(q))
        ]
        require(len(sources) == 1, "TRIAL_SOURCE")
        combo, portraits = coin_trial(vision, sources[0], meta["evidence"], live["pid"], team_plan)
        require(json.loads(json.dumps(combo.metadata())) == meta, "TRIAL_CHANGED")
        live["coin_trial"] = combo, portraits
    elif target == "FIGHT":
        from visual_processing.games.resource import Counter

        meta = previous.get("team_trial") or {}
        require(
            team_plan
            and previous["package"] == "1.6.8"
            and meta.get("evidence")
            and vision.balance(Counter(), "COIN", [load_image(folder, e) for e in pre])
            == previous.get("balance")
            and type(previous.get("balance")) is int
            and previous["balance"] >= sum(COSTS),
            "TRIAL_BASIS",
        )
        source = (Path(previous["resumed_from"]) / "001-approach").resolve()
        require(source.is_relative_to((TRACES / "daily").resolve()), "TRIAL_SOURCE")
        combo, portraits = coin_trial(vision, source, meta["evidence"], live["pid"], team_plan)
        require(json.loads(json.dumps(combo.metadata())) == meta, "TRIAL_CHANGED")
        live["coin_trial"] = combo, portraits
        vision.portraits = portraits
        require(all(vision.fresh(load_image(folder, e)) for e in pair), "TRIAL_CHANGED")
    elif team_plan is not None:
        require(target == "COIN" and previous.get("package") == "1.6.8", "TRIAL_SCOPE")
        source = (folder.parent / "001-approach").resolve()
        require(source.parent == folder.parent, "TRIAL_SOURCE")
        live["coin_trial"] = coin_trial(
            vision, source, sent[0]["session_id"], live["pid"], team_plan
        )
    with FrameCapture(manager.p, reference_1080=True, shared=advisor is not None, fps=3) as camera:
        a, b = camera.read(), camera.read()
        require(
            a.session_id == b.session_id
            and a.frame_id + 1 == b.frame_id
            and all(
                x.input_ready
                and x.origin == "WGC"
                and x.window.is_foreground
                and x.window.pid == live["pid"]
                and x.window.hwnd == live["hwnd"]
                and x.window.process_started == previous["owned_started"]
                and vision.read(x.pixels) == target
                and (target != "FIGHT" or vision.fresh(x.pixels))
                for x in (a, b)
            ),
            "TASK_CHANGED",
        )
        if target == "DOUBLE":
            current = vision.balance(Counter(), target, [a.pixels, b.pixels])
            require(current in (amount, amount + 1), "TRIAL_BALANCE")
            settlement(previous["balance"], 80, target, current)
            live.update(first_receipt=current, paid_balance=amount)
        phase = (
            "pay"
            if target == "DOUBLE"
            else "combat"
            if target == "FIGHT"
            else "plan"
            if target == "MATERIALS"
            else "entry"
            if target in ("MAP", "ARRIVED", "DOOR", "BOOK", "COIN")
            else "daily"
        )
        if after_farm:
            phase = "world" if target == "WORLD" else expected_node
        result = advisor.review(
            "nte",
            phase,
            "timeout",
            1,
            1,
            b,
            control={
                "episode": b.session_id,
                "state": phase + "." + target,
                "observed": target,
                "allowed": ["recover", "hold", "escalate"],
                "targets": {"recover": [target]},
                "detail": (
                    "已核销三次共200，副本结束，只继续免费活跃和赏令收尾，禁止再次刷本。"
                    if after_farm
                    else f"新队通关，双份已核实，原单次回执前{previous['balance']}后{amount}，当前{current}，绝不重付。是否同意接续余下{remaining}？"
                    if target == "DOUBLE"
                    else "硬币记VI进入已核实，首场四人开局与计数已双帧确认。仅接续战斗，绝不重发进入。"
                    if target == "FIGHT"
                    else "硬币记 VI，核对本性像素与单价。新一号位仅试一场，双倍80结算复核后再申请是否继续。"
                    if team_plan
                    else "本地已核实原输入及前后双帧。核对目标页面与当前可用按钮。只从目标状态继续，不重复领取或购买等级。"
                ),
            },
        )
    require(result and result["choice"] == "recover" and result["scene"] == target, "TASK_REVIEW")
    return dict(live, task_review=result, task_scene=target)


def attempt(
    manager,
    vision,
    policy,
    journal,
    account,
    external,
    *,
    trial=False,
    advisor=None,
    resume=None,
    city=False,
):
    import psutil

    from apps.nte.live import Live

    p = manager.p
    if resume is None:
        require(manager.status()["state"] == "NOT_RUNNING", "ALREADY_RUNNING")
        start = (
            manager.launch(cancel=journal.cancel)
            if getattr(journal, "cancel", None)
            else manager.launch()
        )
        require(start.get("action") == "launched" and start.get("pid"), "CHECK_LAUNCH")
    else:
        start = resume
        require(
            psutil.Process(start["pid"]).create_time() == journal.previous["owned_started"],
            "ENTRY_OWNER",
        )
    pid = start["pid"]
    proc = psutil.Process(pid)
    born = proc.create_time()
    require(Path(proc.exe()) == p.executable, "INSTANCE_CHANGED")
    keep, s = False, None
    try:
        require(start["state"] == "ON_TARGET", "CHECK_WINDOW")
        journal(
            package=check_version(p),
            reference_version=GALLERY_REFERENCE if city else VERSION,
            owned_pid=pid,
            owned_started=born,
        )
        if city:
            require(gallery_compatible(journal.data["package"]), "UNSUPPORTED_CITY_PACKAGE")
        w = WindowManager(p).get_info()
        require(
            (w.pid, w.process_started, w.monitor) == (pid, born, start["target"]),
            "INSTANCE_CHANGED",
        )
        owner = (pid, w.hwnd, born, w.monitor, w.display_key)
        with (
            InputController(p, allow_elevation=True) as ctrl,
            # Keep trigger + predecessor available even under commit pressure.
            FrameCapture(
                p,
                reference_1080=True,
                shared=advisor is not None,
                fps=20,
                realtime=True,
                history_capacity=3 if os.environ.get("GA_NTE_LOW_MEMORY") == "1" else 12,
            ) as camera,
        ):
            from visual_processing.processor import VisualProcessor

            processor = VisualProcessor()
            adapter = processor.prepare("nte")
            if resume and resume.get("coin_trial"):
                combo, portraits = resume["coin_trial"]
                # All three observers must agree on the complete new lineup.
                for model in (vision, adapter.model, adapter.arena):
                    model.portraits = portraits
                vision.coin_trial = combo
                journal(team_trial=combo.metadata())
            s = Session(
                camera,
                ctrl,
                vision,
                owner,
                TRACES / ("dove" if trial else "daily") / str(time.time_ns()),
                processor=processor,
                state=journal.data,
            )
            # This attempt has a fresh camera session, including on a login restart.
            from apps.recovery import Supervisor

            s.supervisor = Supervisor(
                "nte",
                advisor,
                owned=True,
                restarts=policy.restarts,
                incidents=journal.data.setdefault("incidents", []),
                reviews=journal.data.setdefault("external_reviews", []),
            )
            s.supervisor.on_change = lambda: journal()
            s.supervisor.context.update(
                spent=journal.data["spent"], recovery="现场复核后回到原节点，未决操作只核账"
            )
            journal.data.pop("trace_point", None)
            gift = resume is not None and journal.data.get("gift_receipt") is True
            journal(trace=str(s.folder), node="world" if gift else "login")
            port = Live(s, journal)
            if resume and resume.get("task_review"):
                day = game_day()
                s.guard = lambda: require(game_day() == day, "DAY_CHANGED")
                s.supervisor.check = s.guard
                plan = choose(account, day, journal.data["target"], external=journal.data["plan"])
                journal(node=journal.previous["node"], task_review=resume["task_review"])
                target_scene = resume["task_scene"]
                require(
                    s.observe(12, expected=(target_scene,), opening=target_scene == "FIGHT")
                    == target_scene,
                    "TASK_CHANGED",
                )
                if target_scene == "DOUBLE":
                    require(port.balance(target_scene) == resume["first_receipt"], "TRIAL_BALANCE")
                    journal(
                        spent=resume["confirmed_spend"],
                        balance=resume["first_receipt"],
                        paid_balance=resume["paid_balance"],
                        pending=None,
                        scene=target_scene,
                        team_review=resume["task_review"],
                        reconciled=journal.previous["trace_point"],
                    )
                else:
                    journal(scene=target_scene, pending=None)
                if target_scene in ("TASKS_FINAL", "PASS_DONE"):
                    require(
                        journal.data.get("activity") == 100 and journal.data.get("boxes") == 5,
                        "CHECK_DAILY_BOXES",
                    )
                Routine(port, journal, plan=plan).run(
                    start=target_scene,
                    first_receipt=resume.get("first_receipt"),
                    confirmed_spend=resume.get("confirmed_spend", 0),
                    opening_balance=journal.previous["balance"]
                    if target_scene == "FIGHT"
                    else None,
                )
                s.guard()
                if journal.data["spent"] > 0:
                    row = dict(asdict(plan), mode="production", settled=True, pending=False)
                    journal(history=(journal.data["history"] + [row])[-32:])
                return "complete"
            continuing = bool(resume and resume.get("city"))
            if city:
                s.vision.city = adapter.model.city = True
            from apps.nte.strategy import preload, resolve_plan, screen_scope

            if (
                advisor
                and city
                and not trial
                and not resume
                and not external
                and not hasattr(journal, "screen_job")
            ):
                journal.screen_job = preload(
                    advisor, journal.previous, account, game_day(), journal.data["package"]
                )
            if not continuing and not gift and port.login(policy) == "restart":
                return "restart"
            journal(node="world")
            day = game_day()
            s.guard = lambda: require(game_day() == day, "DAY_CHANGED")
            s.supervisor.check = s.guard
            if trial:
                return dove_trial(port, journal, day, account)
            if (
                not continuing
                and not gift
                and not resume
                and not journal.data.get("pending")
                and "extras" not in journal.data
                and s.observed is not None
            ):
                from apps.daily_extras import Visit

                def inbox_frame():
                    current = camera.read()
                    return current, vision.read(current.pixels)

                Visit(
                    "nte",
                    inbox_frame,
                    ctrl,
                    advisor,
                    s.guard,
                    journal.data,
                    lambda: journal(),
                    s.observed,
                ).visit("mail")
                # Visit consumes its own frames. Never use the pre-mail pair for phone input.
                require(
                    s.observe(12, expected=("WORLD", "DOOR")) in ("WORLD", "DOOR"), "MAIL_RETURN"
                )
            if continuing and (
                journal.data.get("gallery_step")
                or (
                    journal.previous.get("node") == "supply"
                    and journal.previous.get("plan")
                    and journal.previous.get("city_phase") == "inspect_gallery"
                    and not journal.previous.get("pending")
                    and not journal.previous.get("spent")
                )
            ):
                from apps.nte.gallery import Gallery

                plan = choose(account, day, journal.data["target"], external=journal.data["plan"])
                Gallery(port, journal, plan=plan).run_city()
                s.guard()
                row = dict(journal.data["plan"], mode="production", settled=True, pending=False)
                journal(history=(journal.data["history"] + [row])[-32:])
                return "complete"
            if continuing:
                pass
            elif gift:
                require(s.observe(8, expected=("GIFT_RECEIPT",)) == "GIFT_RECEIPT", "GIFT_CHANGED")
                port.finish_gift("GIFT_RECEIPT", journal.previous["gift"]["day"])
            elif (
                journal.previous.get("game") == "nte"
                and journal.previous.get("day") == day
                and journal.previous.get("account") == account
                and not journal.previous.get("pending")
                and journal.previous.get("package") == journal.data.get("package")
                and journal.previous.get("gift_receipt") is True
                and journal.previous.get("signin") == "today_claimed"
            ):
                journal(
                    signin="today_claimed",
                    gift_receipt=True,
                    gift=journal.previous.get("gift"),
                    signin_source=journal.previous.get("signin_source")
                    or journal.previous.get("trace"),
                )
            else:
                port.signin()
            if city:
                from apps.nte.city import prepare, city_memory

                if not continuing:
                    journal(**city_memory(journal.previous, account, day, journal.data["package"]))
                target = dict(prepare(port, continuing), package=journal.data["package"])
            else:
                target = port.snapshot()
            history = journal.previous.get("history", [])
            plan = choose(
                account,
                day,
                target,
                external=external,
                history=history,
                bag_full=journal.previous.get("reason") == "BAG_FULL",
            )
            if advisor:
                try:
                    plan = resolve_plan(
                        getattr(journal, "screen_job", None),
                        advisor,
                        account,
                        day,
                        target,
                        plan,
                        bag_full=journal.previous.get("reason") == "BAG_FULL",
                        report=journal,
                        **port.plan_evidence,
                    )
                finally:
                    port.plan_evidence.clear()
            journal(screening_scope=screen_scope(plan))
            journal(
                day=day,
                account=account,
                stage=plan.key,
                source=plan.source,
                target=target,
                plan=asdict(plan),
            )
            # Planning can outlive the input frame. Reacquire without
            # repeating the navigation or relaxing the freshness guard.
            if city:
                from apps.nte.gallery import Gallery

                Gallery(port, journal, plan=plan).run_city()
            else:
                require(
                    s.observe(12, expected=("WORLD", "DOOR")) in ("WORLD", "DOOR"),
                    "PLAN_VIEW_CHANGED",
                )
                Routine(port, journal, plan=plan).run()
            s.guard()
            if journal.data["spent"] > 0:
                row = dict(asdict(plan), mode="production", settled=True, pending=False)
                journal(history=(history + [row])[-32:])
            return "complete"
    except Exception as exc:
        if city and s and journal.data.get("city_phase"):
            keep = True
            journal(preserved=True, city_error=getattr(exc, "code", type(exc).__name__))
        if (
            city
            and journal.data.get("city_phase")
            and (
                not advisor
                or journal.data.get("calibration_needed")
                or getattr(exc, "code", None) in ("INCOME_UNVERIFIED", "BOND_UNVERIFIED")
            )
        ):
            # Do not ask the reviewer to send a second gift or collect income again.
            journal(disposition="calibrate")
        elif s and s.supervisor and s.review and s.review.attempted:
            keep = bool(advisor) and s.supervisor.disposition != "abort"
            journal(preserved=keep, disposition=s.supervisor.disposition or "hold")
        elif (
            advisor
            and s
            and s.observed is not None
            and s.supervisor
            and journal.data.get("external_reviews")
            and journal.data["external_reviews"][-1].get("frame_id") == s.observed.frame_id
        ):
            keep = s.supervisor.disposition != "abort"
            journal(preserved=keep, disposition=s.supervisor.disposition or "hold")
        elif advisor and s and s.observed is not None:
            f = s.observed
            pending = bool(journal.data.get("pending"))
            keep = True
            started = time.monotonic()
            result = advisor.review(
                "nte",
                journal.data.get("node", "login"),
                "exhausted",
                1,
                1,
                f,
                pending=pending,
                issues=[getattr(exc, "code", type(exc).__name__)],
                control={
                    "episode": f.session_id,
                    "last_intent": s.intent,
                    "frame": f.frame_id,
                    "allowed": ["hold", "escalate"] if pending else ["abort", "hold", "escalate"],
                    "targets": {},
                    "owned": True,
                    "scene": journal.data.get("scene"),
                    "spent": journal.data["spent"],
                    "restarts": policy.restarts,
                },
            )
            keep = not result or result["choice"] != "abort"
            from apps.incidents import begin

            begin(
                s.supervisor.incidents,
                journal.data.get("node", "login"),
                f,
                journal.data.get("scene", "UNKNOWN"),
                "invariant" if pending else "exhausted",
                getattr(exc, "code", type(exc).__name__),
                pending=pending,
                external=(result or {}).get("choice", "hold"),
                elapsed_s=round(time.monotonic() - started, 3),
                reply_valid=bool(result) and not result.get("unavailable"),
                reason=(result or {}).get("reason", ""),
            )
            journal(review=result, preserved=keep)
        elif s and s.supervisor and s.observed and not s.supervisor.incidents:
            from apps.incidents import begin

            begin(
                s.supervisor.incidents,
                journal.data.get("node", "login"),
                s.observed,
                journal.data.get("scene", "UNKNOWN"),
                "invariant" if journal.data.get("pending") else "unknown",
                getattr(exc, "code", type(exc).__name__),
                reason=getattr(exc, "code", type(exc).__name__),
            )
        raise
    finally:
        if not keep and manager.status()["state"] != "NOT_RUNNING":
            require(
                proc.is_running() and psutil.Process(pid).create_time() == born,
                "INSTANCE_CHANGED",
            )
            manager.close(expected_pid=pid)
        if not keep:
            require(manager.status()["state"] == "NOT_RUNNING", "CHECK_CLOSE")


def run(
    account="local",
    external=None,
    *,
    trial=False,
    terra_session=None,
    claude=False,
    resume_login=False,
    resume_signin=False,
    resume_tasks=False,
    team_plan=None,
    city=False,
    round_journal=None,
    cancel=None,
):
    from ext_intf.windows import launch_lock
    from visual_processing.games.nte_growth import GrowthVision

    from apps.learning import standalone, after_close
    from contextlib import nullcontext

    journal_scope = nullcontext(round_journal) if round_journal else standalone("nte")
    with journal_scope as discoveries, launch_lock("nte_daily"):
        discoveries.account = account
        advisor = None
        if terra_session or claude:
            from apps.terra import live_advisor

            require(not trial and external is None, "PLAN_CONFLICT")
            advisor = live_advisor("nte", claude=claude, session=terra_session)
        manager = Manager(load_profile("nte"))
        require(not resume_signin or (advisor and not resume_login and not trial), "GIFT_CONFLICT")
        require(
            not resume_tasks or (advisor and not trial and not resume_login and not resume_signin),
            "TASK_CONFLICT",
        )
        require(team_plan is None or resume_tasks, "TRIAL_SCOPE")
        city_resume = (
            city
            and not round_journal
            and not resume_login
            and manager.status()["state"] != "NOT_RUNNING"
        )
        if city:
            require(advisor is not None, "CITY_ADVISOR")
            require(not (trial or resume_tasks or resume_signin or team_plan), "CITY_CONFLICT")
        require(
            city_resume
            or resume_tasks
            or resume_login
            or resume_signin
            or manager.status()["state"] == "NOT_RUNNING",
            "ALREADY_RUNNING",
        )
        require(not (trial and external is not None), "TRIAL_PLAN")
        root = ROOT / "state" / "nte"
        daily, experiment = (
            Journal(
                root,
                resume_signin=resume_signin,
                resume_tasks=resume_tasks,
                resume_city=city_resume,
            ),
            Journal(root / "dove"),
        )
        journal = experiment if trial else daily
        journal.cancel = cancel
        if not trial and already_complete(journal.previous, account, game_day()):
            print(json.dumps({"action": "already_complete", "day": journal.previous["day"]}))
            return
        policy = Login()

        def milestone(label, elapsed):
            timeline = journal.data.setdefault("launch_times", {})
            timeline[label] = elapsed
            journal(launch_state=label, launch_times=timeline)

        manager.on_state = milestone
        if advisor:

            def launcher_review(frame, observed):
                # A publisher launcher is not a valid recipient of in-game commands.
                result = advisor.review(
                    "nte",
                    "login",
                    "timeout",
                    1,
                    1,
                    frame.pixels,
                    issues=["LAUNCHER_PENDING"],
                    control={
                        "episode": frame.session_id,
                        "state": "login.launcher",
                        "observed": observed,
                        "allowed": ["wait", "hold", "escalate"],
                        "targets": {},
                        "detail": "异环启动器。开始更新和开始游戏均由本地执行。下载或加载中选 wait。独立弹窗可能不在截图内。",
                    },
                )
                journal(launcher_review=result, launcher_observed=observed)
                return bool(result and result["choice"] == "wait")

            manager.launcher_review = launcher_review
        vision = GrowthVision(TRACES)
        if resume_login and journal.previous.get("node") == "world":
            vision.city = True
            require(
                city
                and journal.previous.get("account") == account
                and stale_mail_return(journal.previous),
                "MAIL_OWNER",
            )
        resume = resume_entry(manager, vision, advisor, journal) if resume_login else None
        if city and not city_resume and not resume_login:
            from apps.nte.city import city_memory

            # Refuse to overwrite an outstanding same-day ledger before starting the client.
            daily.data.update(
                city_memory(daily.previous, account, game_day(), check_version(manager.p))
            )
        if city_resume:
            prev, live = journal.previous, manager.status()
            require(
                advisor
                and prev.get("preserved")
                and prev.get("city_phase")
                and (not prev["spent"] or prev.get("gallery_step"))
                and prev.get("account") == account
                and prev["day"] == game_day()
                and live["state"] == "ON_TARGET"
                and live.get("pid") == prev.get("owned_pid")
                and check_version(manager.p) == prev.get("package"),
                "CITY_OWNER",
            )
            resume = dict(live, city=True)
            journal.data = dict(
                prev,
                status="running",
                reason=None,
                preserved=False,
                review=None,
                resumed_from=prev["trace"],
            )
        if resume_tasks:
            resume = resume_free_tasks(
                manager, vision, advisor, journal.previous, account, team_plan
            )
            journal.data = dict(
                journal.previous,
                status="running",
                reason=None,
                preserved=False,
                resumed_from=journal.previous["trace"],
                review=None,
            )
        if resume_signin:
            resume = resume_gift(manager, vision, advisor, journal)
            journal(status="running", reason=None, preserved=False, review=None)
        incident_history = []
        if journal.previous.get("account") == account:
            incident_history = list(journal.previous.get("incident_history", []))
            if not (resume_signin or city_resume) and journal.previous.get("incidents"):
                incident_history.append(
                    {"day": journal.previous.get("day"), "incidents": journal.previous["incidents"]}
                )
        journal(
            action="prepare",
            mode="experiment" if trial else "production",
            day=game_day(),
            account=account,
            incident_history=incident_history[-32:],
            history=journal.previous.get("history", []),
        )
        try:
            while (
                attempt(
                    manager,
                    vision,
                    policy,
                    journal,
                    account,
                    external,
                    trial=trial,
                    advisor=advisor,
                    resume=resume,
                    city=city,
                )
                == "restart"
            ):
                resume = None
                journal(action="restart", restarts=policy.restarts)
                time.sleep(4)
        except BaseException as exc:
            from apps.incidents import finish

            finish(journal.data.get("incidents", []))
            journal(status="review", reason=getattr(exc, "code", type(exc).__name__))
            raise
        from apps.incidents import finish

        finish(journal.data.get("incidents", []))
        journal(
            status="daily_complete_event_review"
            if journal.data.get("signin") == "review_event"
            else "complete"
        )
    if round_journal:
        if journal.data["status"] == "complete":
            return "done", "异环每日已完成"
        return "review", "每日已完成，签到待复查"
    if claude and not trial:
        after_close(
            discoveries,
            manager=manager,
            outcome="done" if journal.data["status"] == "complete" else "review",
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--execute", action="store_true")
    cli.add_argument("--city", action="store_true", help="每日先核对一咖舍与羁遇，支持同实例接续")
    cli.add_argument("--trial-dove", action="store_true", help="单场小心鸽子 VII，仅结算 40")
    cli.add_argument("--account", default="local", help="本机账号别名。切换账号时使用不同别名")
    cli.add_argument("--plan", type=Path, help="当天的外部养成方案 JSON")
    cli.add_argument("--terra-session", help="既有 Terra 常驻会话，用于养成选本和异常复核")
    cli.add_argument("--claude", action="store_true", help="用 Claude 监督正式每日")
    cli.add_argument(
        "--resume-login", action="store_true", help="由 Terra 复核本轮未操作的原登录窗口后继续"
    )
    cli.add_argument(
        "--resume-tasks", action="store_true", help="由 Ext Agent 核对保留的环期免费任务页"
    )
    cli.add_argument("--team-plan", type=Path, help="硬币记新编队的一次性 Ext Agent 试用方案")
    cli.add_argument(
        "--resume-signin", action="store_true", help="核验保留的免费签到回执后继续，禁止重领"
    )
    args = cli.parse_args()
    if args.city and args.execute and not (args.claude or args.terra_session):
        cli.error("--city 需要选定一个 Ext Agent，例 --claude")
    if args.claude and (args.terra_session or not args.execute or args.plan or args.trial_dove):
        cli.error("--claude 仅用于正式每日，不能并用其他代理或方案")
    if args.execute:
        run(
            args.account,
            json.loads(args.plan.read_text(encoding="utf-8-sig")) if args.plan else None,
            trial=args.trial_dove,
            terra_session=args.terra_session,
            claude=args.claude,
            city=args.city,
            resume_login=args.resume_login,
            resume_tasks=args.resume_tasks,
            team_plan=json.loads(args.team_plan.read_text(encoding="utf-8-sig"))
            if args.team_plan
            else None,
            resume_signin=args.resume_signin,
        )
    else:
        print(
            json.dumps(
                {
                    "mode": "plan",
                    "version": "installed" if args.city else VERSION,
                    "stage": "guide_recommendation"
                    if args.city
                    else DOVE
                    if args.trial_dove
                    else STAGE,
                    "costs": "balance / 40" if args.city else (40,) if args.trial_dove else COSTS,
                    "refill": ["reserve", "vial_60"],
                    "strategy": "experiment"
                    if args.trial_dove
                    else "verified_guide/agent"
                    if args.city
                    else "external/history/daily_only",
                },
                ensure_ascii=False,
            )
        )
