"""Reconcile a supervised WuWa stop using archived and live pairs, never replay input."""

import argparse
import time
from types import SimpleNamespace

from apps.field_live import LivePort
from apps.field_route import traverse
from apps.field_routine import Review
from apps.field_single import tab_balance
from apps.recovery import Supervisor
from apps.terra import Terra
from apps.wuthering.agent import DAILY
from dataset_paths import DATASET
from ext_intf import Manager
from ext_intf.windows import launch_lock
from scripts.field_daily import ROOT, Journal, game_day, live
from visual_processing.demonstration import events, load_image
from visual_processing.games.resource import Counter


def require(ok, reason):
    if not ok:
        raise Review(reason)


def preflight(report, root, port):
    """Distinguish a planned run from a command or unsettled payment."""
    failure = report.get("failure") or {}
    last = report["events"][-1]
    require(
        report["mode"] == "production"
        and report["game"] == "wuthering"
        and report["version"] == port.model.version
        and not report["daily"]
        and report["pending"] == last["action"] == "challenge"
        and not last.get("checkpoints")
        and not last.get("batch")
        and failure.get("expected") == "BUDGET"
        and failure.get("node") == "B6"
        and report["stop"] == "UNVERIFIED"
        and report["disposition"] == "hold"
        and report["selection"]["stage"] == last["stage"] == port.agent_stage,
        "not_pre_entry",
    )
    path = (root / failure["trace"]).resolve()
    require(
        path.is_relative_to(root.resolve())
        and path.parts[-3:] == ("one", "pre", "00")
        and path.parents[2].name.endswith("-single"),
        "bad_pre_entry_path",
    )
    require(
        set(path.parents[1].iterdir()) == {path.parent} and set(path.parent.iterdir()) == {path},
        "later_stage_exists",
    )
    rows = events(path)
    require(
        rows[-1].get("event") == "route_timeout"
        and rows[-1]["scene"] == "BUDGET"
        and all(
            x["event"] in ("begin", "frame", "prediction", "external_review", "route_timeout")
            for x in rows
        ),
        "possible_input",
    )
    frames = [x for x in rows if x["event"] == "frame"]
    require(
        len(frames) >= 2
        and all(
            x["frame"]["source"] == "WGC"
            and x["frame"]["session_id"] == failure["session_id"]
            and (x["frame"]["pid"], x["frame"]["hwnd"]) == port.owner[:2]
            for x in frames
        )
        and frames[-1]["frame"]["frame_id"] == failure["frame_id"]
        and frames[-1]["frame"]["captured_ns"] == failure["captured_ns"],
        "changed_instance",
    )
    age = (time.perf_counter_ns() - failure["captured_ns"]) / 1e9
    require(0 <= age <= 3600 and port.owner[2] < time.time() - age, "stale_preflight")
    reader = Counter()
    for frame in frames[-2:]:
        im = load_image(path, frame)
        require(
            port.model.match(im, "SUPPORTED_TARGET")
            and tab_balance(port.model, im, reader) == last["balance"],
            "prior_budget_not_verified",
        )
    return last["balance"], failure["captured_ns"]


def verify_tier(report, root, port):
    """A sent tier claim and dismissal need independent checks before proceeding."""
    from apps.field_live import menu_pair
    from visual_processing.games.wuthering_daily import tiers

    f = report["failure"]
    require(
        report["game"] == "wuthering"
        and report["version"] == port.model.version
        and report["mode"] == "production"
        and not report["daily"]
        and report["disposition"] == "hold"
        and report["stop"] == "missing_page_evidence"
        and report["pending"] == report["events"][-1]["action"] == "claim_tiers"
        and report["last"]["label"] == "tier80_ready"
        and report["activity"] == 90
        and f["expected"] == "tier80_done"
        and f["node"] == "B1",
        "not_tier_return",
    )
    idx = int(f["trace"].split("-")[0])
    require(idx >= 3 and f["trace"] == f"{idx:03}-view", "invalid_trace")
    pages, moves = port.steps.routes["claim_tiers", "tier80_ready"]
    for n, box in enumerate(moves):
        hist = events(root / f"{idx - 2 + n:03}-view")
        obs, cmd, receipt = hist[-3:]
        require(
            obs["event"] == "observation"
            and obs["facts"]["label"] in ({pages[0]} if not n else {pages[1], "tier_popup"})
            and cmd["event"] == "decision"
            and cmd["intent"] == "claim_tiers"
            and cmd["command"]["box_client"] == list(box)
            and cmd["command"]["session_id"] == f["session_id"] == receipt["session_id"]
            and receipt["event"] == "receipt"
            and receipt["state"] == "SENT"
            and cmd["command"]["frame_id"] == receipt["frame_id"],
            "unverified_tier_receipt",
        )
    folder = root / f["trace"]
    hist = events(folder)
    pair = [x for x in hist if x["event"] == "frame"][-2:]
    stamp = pair[-1]["frame"]["captured_ns"]
    age = (time.perf_counter_ns() - stamp) / 1e9
    require(
        0 <= age < 3600
        and port.owner[2] < time.time() - age
        and hist[-1]["event"] == "stop"
        and len(pair) == 2
        and f["basis_frame_id"] == receipt["frame_id"]
        and f["input_pending"]
        and all(
            x["event"] in {"begin", "frame", "external_review", "stop", "recheck"} for x in hist
        ),
        "unexpected_input",
    )
    images = []
    for i, row in enumerate(pair):
        frame = row["frame"]
        require(
            frame["source"] == "WGC"
            and frame["session_id"] == f["session_id"]
            and (frame["pid"], frame["hwnd"]) == port.owner[:2]
            and frame["frame_id"] == f["frame_id"] - 1 + i
            and receipt["completed_ns"] < frame["captured_ns"] <= stamp,
            "changed_instance",
        )
        im = load_image(folder, row)
        require(
            port.steps.identify(im) == pages[-1]
            and tiers(im, port.steps.pages["tier100_done"][2], 90) == (4, []),
            "unverified_marks",
        )
        images.append(im)
    facts = menu_pair(port.reader, port.steps, port.menu_evidence, *images, pages[-1])
    require(
        facts
        and facts["activity"] == 90
        and facts["claimed_tiers"] == 4
        and facts["claimable"] is False,
        "missing_tier_evidence",
    )
    return facts


def supplement(report, root, port, journal):
    from apps.wuthering.echo_box import echo_gap, obtain

    f = report["failure"]
    require(
        report["mode"] == "production"
        and report["game"] == "wuthering"
        and report["version"] == port.model.version
        and report["disposition"] == "hold"
        and report["pending"] == report["events"][-1]["action"] == "scan_tasks"
        and f["expected"] == "task_middle"
        and report["activity"] == 90
        and not report["daily"]
        and report["last"]["label"] == "tier80_done"
        and f["trace"] == "003-view"
        and report["stop"] == "missing_page_evidence",
        "not_task_scroll",
    )
    obs, cmd, sent = events(root / "002-view")[-3:]
    require(
        obs["facts"]["label"] == "tier80_done"
        and cmd["intent"] == "scan_tasks"
        and cmd["command"]["box_client"]
        == list(port.steps.routes["scan_tasks", "tier80_done"][1][0])
        and sent["state"] == "SENT"
        and sent["session_id"] == f["session_id"]
        and sent["frame_id"] == f["basis_frame_id"],
        "unknown_scroll",
    )
    trace = root / f["trace"]
    pair = [row for row in events(trace) if row["event"] == "frame"][-2:]
    require(len(pair) == 2, "no_pair")
    for i, row in enumerate(pair):
        frame = row["frame"]
        age = (time.perf_counter_ns() - frame["captured_ns"]) / 1e9
        require(
            0 <= age < 3600
            and port.owner[2] < time.time() - age
            and frame["source"] == "WGC"
            and frame["session_id"] == f["session_id"]
            and sent["completed_ns"] < frame["captured_ns"]
            and frame["frame_id"] == f["frame_id"] - 1 + i
            and (frame["pid"], frame["hwnd"]) == port.owner[:2]
            and echo_gap(load_image(trace, row), port),
            "task_proof_changed",
        )
    journal.run_id = report["run_id"]
    memory = report.setdefault("echo_route", {"state": "task", "owner": list(port.owner)})
    require(
        memory["owner"] == list(port.owner) and not memory.get("sending"),
        "ambiguous_dispatch",
    )

    def save():
        port.guard()
        journal.save(report)

    memory.setdefault("folders", []).append(port.folder.relative_to(DATASET).as_posix())
    save()
    try:
        facts = obtain(port, memory, save)
        report["events"][-1].update(verified=True, task="echo")
        report["events"].append({"action": "obtain_echo", "verified": True, "quantity": 1})
        report.update(pending=None, stop="echo_verified", last=facts)
        return True
    finally:
        memory.setdefault("reviews", []).extend(port.supervisor.reviews)
        save()


def finish_visited_day(journal, report, port, root):
    """A known visit is a note, as on the normal entry path. Never clear a reviewer hold."""
    from ext_intf import WindowManager

    require(
        report.get("daily") is True
        and report["mode"] == "production"
        and not report.get("pending")
        and not report.get("failure")
        and report.get("review") == ["signin_unverified"]
        and report["battle_pass"] == report["pass_rewards"] == "skipped_max"
        and report.get("refresh") == "verified"
        and report["activity"] >= 100
        and report["stop"] == "needs_review"
        and not report.get("external_reviews")
        and all(e.get("verified") for e in report["events"]),
        "not_finished",
    )
    same = [r for r in journal.log.values() if r["day"] == report["day"]]
    require(
        any(
            e.get("navigation_verified") and e["action"] == "open_signin"
            for r in same
            for e in r["events"]
        ),
        "signin_not_visited",
    )
    require(
        any(
            r.get("echo_route", {}).get("owner") == list(port.owner)
            and r["stop"] == "echo_verified"
            for r in same
        ),
        "unowned",
    )
    confirmed = False
    for path in root.glob("*-view"):
        for e in events(path):
            if e["event"] == "observation":
                facts = e["facts"]
                if (
                    facts.get("complete") is True
                    and facts.get("activity") == report["activity"]
                    and facts.get("claimed_tiers") == 5
                    and facts.get("claimable") is False
                ):
                    confirmed = True
    require(confirmed, "tier_receipt_missing")
    (end,) = root.glob("*-exit-target/02")
    hist = events(end)
    last = [x["frame"] for x in hist if x["event"] == "frame"][-1]
    require(
        hist[-1].get("matched") is True
        and hist[-1].get("expected") == "TARGET"
        and (last["pid"], last["hwnd"]) == port.owner[:2]
        and 0 < time.perf_counter_ns() - last["captured_ns"] < 900_000_000_000,
        "stale_terminal",
    )

    def verify(im, index):
        if port.model.target(im) == hist[-1]["value"]:
            return "TARGET", None

    traverse(
        port.profile,
        port.owner,
        port.model,
        [("TARGET", None)],
        port.path("exit"),
        decide=verify,
        guard=port.guard,
    )
    win = WindowManager(port.profile).get_info()
    require((win.pid, win.hwnd, win.process_started) == port.owner, "instance_changed")
    port.guard()
    manager = Manager(port.profile)
    manager.close(expected_pid=win.pid)
    require(manager.status()["state"] == "NOT_RUNNING", "not_closed")
    journal.run_id = report["run_id"]
    report["cleanup"] = {
        "closed": True,
        "reason": "verified_visit_and_daily",
        "evidence": port.folder.relative_to(DATASET).as_posix(),
    }
    journal.save(report)
    print("verified daily, visit unverified, closed")
    return 0


def publish_day(journal, report, planning):
    """Aggregate the monitor view without duplicating per-run debits."""
    same = [x for x in journal.log.values() if x["day"] == report["day"]]
    merged = dict(
        report,
        budget=max(x["budget"] for x in same),
        spent=sum(x["spent"] for x in same),
        selection=next((x["selection"] for x in reversed(same) if x.get("selection")), None),
    )
    for key in ("external_reviews", "events", "incidents"):
        merged[key] = [e for x in same for e in x.get(key, [])]
    planning.publish(merged)
    return merged


def finish_guide(journal, report, port, agent, check):
    from apps.wuthering.growth import WavePlanning, training_snapshot
    from ext_intf import WindowManager

    last = report["external_reviews"][-1]
    require(
        report["daily"]
        and report["activity"] >= 100
        and not report.get("pending")
        and report["last"].get("pass_off_air")
        and report.get("refresh_error") == "GUIDE"
        and report["version"] == port.model.version
        and report["mode"] == "production"
        and last["choice"] == "recover"
        and last["scene"] == "GUIDE"
        and not last["pending"]
        and 0 < time.perf_counter_ns() - last["captured_ns"] < 900_000_000_000,
        "not_guide",
    )
    folder = DATASET / port.game / "recovery" / report["run_id"]
    path = next(
        p
        for p in folder.glob("*/*-exit-target/01")
        if any(e.get("frame", {}).get("session_id") == last["session_id"] for e in events(p))
    )
    rows = [e for e in events(path) if e["event"] == "frame"][-2:]
    require(
        len(rows) == 2
        and all(
            (e["frame"]["pid"], e["frame"]["hwnd"]) == port.owner[:2]
            and port.owner[2]
            < time.time() - (time.perf_counter_ns() - e["frame"]["captured_ns"]) / 1e9
            and port.model.match(load_image(path, e), "GUIDE")
            for e in rows
        ),
        "missing_guide_pair",
    )
    supervisor = Supervisor("wuthering", agent, owned=False, check=check)
    win = traverse(
        port.profile,
        port.owner,
        port.model,
        port.agent.TARGET[1:],
        port.path("target"),
        guard=check,
        supervisor=supervisor,
    )
    planning = WavePlanning(
        ROOT / "state" / "wuthering", report["account"], report["day"], 0, local_only=True
    )
    planning.next = training_snapshot(port.model.target(win.pixels))
    report.update(refresh="verified", next_target=planning.next["target"], node="A7")
    report.pop("refresh_error", None)
    report["review"].remove("refresh_unverified")
    report.update(stop="needs_review" if report["review"] else "finish")
    journal.run_id = report["run_id"]
    journal.save(report)
    print("refresh_verified", publish_day(journal, report, planning)["spent"])
    check()
    w = WindowManager(port.profile).get_info()
    require((w.pid, w.hwnd, w.process_started) == port.owner and not supervisor.preserve, "hold")
    Manager(port.profile).close(expected_pid=w.pid)
    return 0


def finish_off_air(journal, report, root, port, agent, check):
    """Season break after all five tiers. Keep every earlier debit in its original journal."""
    from apps.wuthering.growth import WavePlanning
    from ext_intf import WindowManager

    failure = report["failure"]
    require(
        report["daily"]
        and report["last"]["claimed_tiers"] == 5
        and report["mode"] == "production"
        and report["version"] == port.model.version
        and report["pending"] == report["events"][-1]["action"] == "open_pass"
        and failure["scope"] == "radio"
        and not failure["input_pending"]
        and report["external_reviews"][-1]["phase"] == "B1.pass",
        "not_radio",
    )
    folder = (root / failure["trace"]).resolve()
    require(folder.is_relative_to(root.resolve()), "invalid_trace")
    frames = [e for e in events(folder) if e["event"] == "frame"][-2:]
    age = (time.perf_counter_ns() - failure["captured_ns"]) / 1e9
    require(
        0 < age < 900
        and port.owner[2] < time.time() - age
        and len(frames) == 2
        and all(
            (e["frame"]["pid"], e["frame"]["hwnd"]) == port.owner[:2]
            and e["frame"]["session_id"] == failure["session_id"]
            and e["frame"]["source"] == "WGC"
            for e in frames
        ),
        "changed_instance",
    )
    view = port.menu_evidence.pair(*(load_image(folder, e) for e in frames), "radio")
    require(view and view.get("pass_off_air") is True, "not_off_air")
    port.supervisor = Supervisor("wuthering", agent, owned=False, check=check)
    port.advisor = agent
    port.supervisor.context.update(phase="B1.pass", day=report["day"], budget=0)
    journal.run_id = report["run_id"]
    report["events"][-1].update(verified=True, result="radio_off_air")
    report.update(
        pending=None,
        stop="radio_verified",
        recovered_failure=report.pop("failure"),
        disposition="resume",
        last={**port.reader._empty("pass"), **view},
        battle_pass="unavailable",
        pass_rewards="unavailable",
    )
    report["review"] = [s for s in report["review"] if s != "missing_page_evidence"]
    journal.save(report)
    planning = WavePlanning(
        ROOT / "state" / "wuthering", report["account"], report["day"], 0, local_only=True
    )
    try:
        planning.refresh(port, report)
    except Exception as exc:
        report.update(refresh="unverified", refresh_error=str(exc))
        report["review"].append("refresh_unverified")
    report.update(stop="needs_review" if report["review"] else "finish")
    report["external_reviews"].extend(port.supervisor.reviews)
    journal.save(report)
    # The UI needs a day-level view. Never change the per-run debit records.
    merged = publish_day(journal, report, planning)
    print(
        "radio_off_air", report["refresh"], report.get("refresh_error"), merged["spent"], flush=True
    )
    check()
    win = WindowManager(port.profile).get_info()
    require(
        (win.pid, win.hwnd, win.process_started) == port.owner and not port.supervisor.preserve,
        "hold",
    )
    Manager(port.profile).close(expected_pid=win.pid)
    return 0


def verify_bundle(report, root, port):
    """Prove the two rows, one submission and exact activity increase before rejoining."""
    from visual_processing.games.wuthering_daily import tiers

    require(
        report["game"] == "wuthering"
        and report["version"] == port.model.version
        and report["stop"] == "unverified_task_points"
        and report["disposition"] == "hold"
        and report["mode"] == "production"
        and not report["daily"]
        and report["pending"] == report["events"][-1]["action"] == "claim_activity"
        and report["last"].get("ready_task") == "waveplate"
        and report["last"]["activity"] == 20
        and report["last"]["waveplate_task_remaining"] == 0,
        "not_bundle",
    )
    before, after = sorted(root.glob("*-view"))[-2:]
    require(int(before.name[:3]) + 1 == int(after.name[:3]), "non_adjacent")
    sent, received = events(before), events(after)
    obs, cmd, receipt = sent[-3:]
    proof = received[-1]
    require(
        obs["event"] == proof["event"] == "observation"
        and obs["facts"] == report["last"]
        and cmd["event"] == "decision"
        and cmd["intent"] == "claim_activity"
        and cmd["command"]["box_client"] == [1570, 240, 1810, 292]
        and cmd["command"]["frame_id"] == receipt["frame_id"] == proof["basis_frame_id"]
        and cmd["command"]["session_id"] == receipt["session_id"] == proof["session_id"]
        and receipt["event"] == "receipt"
        and receipt["state"] == "SENT"
        and proof["facts"]["activity"] == 90
        and proof["facts"]["label"] == "tier80_ready"
        and all(x["event"] in ("begin", "frame", "observation") for x in received),
        "no_bundle_receipt",
    )
    age = (time.perf_counter_ns() - receipt["completed_ns"]) / 1e9
    require(0 < age <= 900 and port.owner[2] < time.time() - age, "stale_bundle")
    for folder, rows in ((before, sent), (after, received)):
        pair = [x for x in rows if x["event"] == "frame"][-2:]
        require(len(pair) == 2, "missing_pair")
        for e in pair:
            f = e["frame"]
            require(
                f["source"] == "WGC"
                and f["session_id"] == receipt["session_id"]
                and (f["pid"], f["hwnd"]) == port.owner[:2]
                and (f["captured_ns"] > receipt["completed_ns"]) == (folder == after),
                "wrong_instance",
            )
        images = [load_image(folder, e) for e in pair]
        if folder == before:
            facts = port.menu_evidence.pair(*images, "daily", 20) or {}
            require(
                facts.get("ready_task") == "waveplate" and facts.get("bundled_task") == "dodge",
                "not_two_tasks",
            )
        else:
            for im in images:
                require(
                    port.steps.identify(im) == "tier80_ready"
                    and tiers(im, port.steps.pages["tier100_done"][2], 90) == (1, [2, 3, 4]),
                    "wrong_tiers",
                )
    return proof["facts"]


def verify_cleared(report, root, port):
    """A failed movement can be re-observed. A payment attempt cannot."""
    failure = report.get("failure") or {}
    battle = report["events"][-1]
    advice = (report.get("external_reviews") or [{}])[-1]
    require(
        report["mode"] == "production"
        and report["game"] == "wuthering"
        and report["version"] == port.model.version
        and not report["daily"]
        and report["pending"] == battle["action"] == "challenge"
        and failure.get("node") == "C4"
        and failure.get("phase") == "seek"
        and failure.get("expected") == "CHEST"
        and report["stop"] == "UNVERIFIED"
        and report["disposition"] == "hold"
        and not battle.get("batch")
        and not battle.get("recovery_path")
        and not battle.get("settled")
        and advice.get("phase") == "C4.seek"
        and advice.get("choice") == "recover"
        and advice.get("scene") == "CHEST"
        and advice.get("pending") is False
        and advice.get("session_id") == failure.get("session_id")
        and report["selection"]["stage"] == battle["stage"] == port.agent_stage
        and battle["multiplier"] in (1, 2)
        and battle["unit_cost"] == 40
        and battle["cost"] == 40 * battle["multiplier"] <= battle["balance"] <= 240
        and 0 <= report["spent"] <= report["budget"] - battle["cost"],
        "not_cleared",
    )
    path = (root / failure["trace"]).resolve()
    one = path.parents[1]
    require(
        path.is_relative_to(root.resolve())
        and path.parent.name == "seek"
        and one.name == "one"
        and set(p.name for p in one.iterdir()) == {"combat", "entry", "pre", "seek"}
        and [p["phase"] for p in battle["checkpoints"]][-2:] == ["cleared", "seek"]
        and (root / battle["checkpoints"][-2]["trace"]).resolve() == one / "combat/actions/cleared"
        and sorted(path.parent.iterdir())[-1] == path,
        "missing_clear_or_later_input",
    )
    for step in path.parent.iterdir():
        rows = events(step)
        require(
            all(
                e["event"] != "receipt"
                or e["action"] in ("field_left", "field_right", "field_walk")
                for e in rows
            ),
            "unexpected_action",
        )
    rows = events(path)
    frames = [x for x in rows if x["event"] == "frame"]
    require(
        rows[-1]["event"] == "route_timeout"
        and len(frames) >= 2
        and frames[-1]["frame"]["frame_id"] == failure["frame_id"]
        and frames[-1]["frame"]["captured_ns"] == failure["captured_ns"],
        "missing_seek_trace",
    )
    age = (time.perf_counter_ns() - failure["captured_ns"]) / 1e9
    require(0 <= age <= 900 and port.owner[2] < time.time() - age, "stale_seek")
    for row in frames[-2:]:
        f = row["frame"]
        require(
            f["source"] == "WGC"
            and f["session_id"] == failure["session_id"]
            and (f["pid"], f["hwnd"]) == port.owner[:2]
            and port.model.chest(load_image(path, row)) is not None,
            "unverified_chest",
        )
    return battle


def resume_seek(report, root, port, journal, supervisor, check):
    from uuid import uuid4
    from apps.field_single import read_balance
    from apps.wuthering.agent import collect
    from apps.wuthering.controller import payment_matches

    battle = verify_cleared(report, root, port)
    check()
    journal.run_id = report["run_id"]
    # Persist a one-shot marker before seeking. Any stop after this point
    # requires separate evidence of whether the payment was dispatched.
    folder = port.path("cleared")
    battle["recovery_path"] = folder.relative_to(DATASET).as_posix()
    report.update(stop="recovering", node="C4.seek")
    journal.save(report)
    p, owner, model = port.profile, port.owner, port.model
    supervisor.context.update(day=report["day"], budget=report["budget"] - report["spent"])
    options = dict(guard=check, supervisor=supervisor, multiplier=battle["multiplier"])
    try:
        paid = collect(
            p, owner, model, folder, expected_balance=battle["balance"], cleared=True, **options
        )
        require(payment_matches(battle["balance"], paid), "payment_changed")
        battle.update(payment_balance=paid, result_seen=True)
        report["node"] = "C5.result"
        journal.save(report)
        traverse(
            p,
            owner,
            model,
            (("SETTLED", (350, 460)),) + DAILY,
            folder / "after",
            settling=True,
            **options,
        )
        check()
        after = read_balance(
            p, owner, model, folder / "balance", supervisor=supervisor, settling=True
        )
        require(type(after) is int and paid - after == battle["cost"], "unverified_deduction")
        battle.update(batch=uuid4().hex, settled=True, verified=True, balance_after=after)
        report.update(
            stop="settlement_verified",
            pending=None,
            node="B1.daily",
            spent=report["spent"] + battle["cost"],
            disposition="resume",
            progress_guard=dict(units=0, view=report["last"], verify_first=True),
        )
        report["recovered_failure"] = report.pop("failure")
        print("settlement_verified", paid, after, flush=True)
    finally:
        report.setdefault("external_reviews", []).extend(supervisor.reviews)
        journal.save(report)


def recover(session):
    game, account, day = "wuthering", "local", game_day(8)
    agent = Terra.configured("live", game=game, session=session)
    stop = ROOT / ".local/terra/sessions" / session / "stop.txt"

    def check():
        require(not stop.exists() and day == game_day(8), "session_ended")

    with launch_lock(game):
        check()
        journal = Journal(ROOT / "state/field", game, account)
        rid = next(reversed(journal.log))
        report = journal.log[rid]
        require(
            report["account"] == account and report["day"] == day and report["run_id"] == rid,
            "wrong_day",
        )
        folder = DATASET / game / "recovery" / rid / str(time.time_ns())
        port = LivePort(game, folder, check, farm=True)
        root = DATASET / game / "daily" / rid
        if report.get("daily") and report.get("refresh_error") == "GUIDE":
            return finish_guide(journal, report, port, agent, check)
        if (
            report.get("daily")
            and report.get("pending") == "open_pass"
            and (report.get("failure") or {}).get("scope") == "radio"
        ):
            return finish_off_air(journal, report, root, port, agent, check)
        if report.get("daily"):
            return finish_visited_day(journal, report, port, root)
        if (
            report.get("stop") == "unverified_task_points"
            and report.get("pending") == "claim_activity"
        ):
            prior = verify_bundle(report, root, port)
            supervisor = port.supervisor = Supervisor(game, agent, owned=False, check=check)
            check()
            facts = port.start()
            require(facts == prior, "bundle_changed")
            report["events"][-1].update(verified=True, recovered=facts, bundled_task="dodge")
            report.update(
                last=facts,
                activity=90,
                pending=None,
                stop="bundle_verified",
                recovered_failure=report.pop("failure"),
                disposition="resume",
            )
            journal.run_id = rid
            journal.save(report)
            tier = True
        elif (report.get("failure") or {}).get("phase") == "seek" and report.get(
            "pending"
        ) == "challenge":
            supervisor = Supervisor(game, agent, owned=False, check=check)
            resume_seek(report, root, port, journal, supervisor, check)
            tier = False
        elif report.get("pending") == "scan_tasks":
            port.supervisor = Supervisor(game, agent, owned=False, check=check)
            port.advisor = agent
            supplement(report, root, port, journal)
            # The observation above proves the task, not the activity reward.
            # Re-enter the ordinary daily controller under its own game lock.
            supervisor = port.supervisor
            tier = True
        else:
            tier, supervisor = rejoin_daily(
                report, root, port, game, agent, check, folder, journal, rid
            )
    return finish_daily(game, day, account, report, agent, supervisor, port, check, tier)


def rejoin_daily(report, root, port, game, agent, check, folder, journal, rid):
    tier = report.get("pending") == "claim_tiers"
    if tier:
        prior = verify_tier(report, root, port)
    else:
        original, stamp = preflight(report, root, port)
    check()
    supervisor = Supervisor(game, agent, owned=False, check=check)
    reader = Counter()

    def rejoin(image, index):
        if index == 0 and port.model.match(image, "SUPPORTED_TARGET"):
            now = tab_balance(port.model, image, reader)
            ticks = 1 + int((time.perf_counter_ns() - stamp) / 360_000_000_000)
            if type(now) is int and original <= now <= min(original + ticks, 240):
                return "BUDGET", DAILY[1][1], now
        if index == 1 and port.model.match(image, "PAGE"):
            return "DAILY", None, port.model.daily(image)

    if not tier:
        traverse(
            port.profile,
            port.owner,
            port.model,
            [("BUDGET", None), ("DAILY", None)],
            port.path("rejoin"),
            decide=rejoin,
            guard=check,
            supervisor=supervisor,
        )
    port.supervisor = supervisor
    port.advisor = agent
    facts = port.start()
    if tier:
        require(facts == prior, "tier_progress_changed")
        report["events"][-1].update(verified=True, recovered=facts)
    else:
        require(
            facts["scene"] == "daily"
            and facts.get("activity") == report["activity"]
            and facts.get("waveplate_task_remaining") is not None
            and facts["waveplate_task_remaining"] == report["last"]["waveplate_task_remaining"],
            "daily_progress_changed",
        )
        report["events"][-1]["not_sent"] = True
    check()
    report.update(
        stop="tier_verified" if tier else "preflight_no_dispatch",
        pending=None,
        evidence_folder=folder.relative_to(DATASET).as_posix(),
    )
    journal.run_id = rid
    journal.save(report)
    print(report["stop"], report["spent"], facts.get("activity"), flush=True)
    return tier, supervisor


def finish_daily(game, day, account, report, agent, supervisor, port, check, tier):
    args = SimpleNamespace(
        game=game,
        day=day,
        account=account,
        utc_offset=8,
        budget=0 if tier else report["budget"],
        require_points=False,
        advisor=agent,
        supervisor=supervisor,
    )

    def ready(new, guard):
        guard()
        require(new.owner == port.owner, "instance_changed")

    def update(state):
        print(
            time.strftime("%H:%M:%S"),
            state.get("node"),
            state.get("pending"),
            state.get("spent"),
            state.get("activity"),
            state.get("daily"),
            state.get("stop"),
            flush=True,
        )

    result = live(args, check=check, ready=ready, progress=update, farm=not tier, provider=agent)
    print("result", result["run_id"], result.get("stop"), result.get("review"), flush=True)
    # Only a verified terminal daily in the same retained process can be closed.
    if (
        result["daily"]
        and not result.get("pending")
        and not supervisor.preserve
        and result["stop"] in ("finish", "needs_review")
    ):
        from ext_intf import WindowManager

        check()
        win = WindowManager(port.profile).get_info()
        require((win.pid, win.hwnd, win.process_started) == port.owner, "instance_changed")
        Manager(port.profile).close(expected_pid=win.pid)
    return 0 if result["daily"] and not result.get("pending") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terra-session", required=True)
    parser.add_argument("--execute", action="store_true", required=True)
    with launch_lock("launcher.sweep"):
        raise SystemExit(recover(parser.parse_args().terra_session))
