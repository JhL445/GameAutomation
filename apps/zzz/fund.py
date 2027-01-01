"""Bounded free City Fund follow-up on an owned, retained ZZZ menu probe."""

import asyncio
import re
import time
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from apps.growth import atomic, read
from apps.terra import Terra
from apps.vision_events import VisionEvents
from apps.vision_triage import Assessment, step
from ext_intf import LaunchError, Manager, WindowManager, load_profile, windows
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing import VisualProcessor
from visual_processing.stream import ObservationStream
from visual_processing.visual import Region, WindowsOCR

from . import vision_policy
from .daily import STATE, installed
from .live_v2 import ASSETS, LEDGER, RUNS, VERSION, check_window
from .monitor import Monitor, game_day
from .resume import require
from .submachines import stable


async def meter(ocr, f, facts=None):
    # Use the current L3 exposure if available. Never reuse a previous pair.
    if facts is None:
        from visual_processing.games.menu_ocr import for_image
        from visual_processing.games.zzz_menu import fund

        local = for_image(f.pixels)
        facts = fund(local) if local.model else {}
    rank = facts.get("pass_level")
    current, weekly = facts.get("pass_xp"), facts.get("pass_week")
    if (
        type(rank) is int
        and 0 < rank < 100
        and re.fullmatch(r"[0-9]{1,3}/1000", current or "")
        and re.fullmatch(r"[0-9]{1,5}/10000", weekly or "")
        and int(weekly.split("/")[0]) <= 10000
    ):
        return [rank, int(current.split("/")[0]), int(weekly.split("/")[0])]
    lines = await ocr.read(Region(f, (56, 583, 317, 874)), scale=2, invert=True)
    data = [re.sub(r"\s+", "", line.text) for line in lines]
    level = [int(t) for t in data if re.fullmatch(r"[0-9]{1,2}", t)]
    xp = [int(t.split("/")[0]) for t in data if re.fullmatch(r"[0-9]{1,3}/1000", t)]
    week = [int(t.split("/")[0]) for t in data if re.fullmatch(r"[0-9]{1,5}/10000", t)]
    if len(level) == len(xp) == len(week) == 1 and 0 < level[0] < 100 and week[0] <= 10000:
        return [level[0], xp[0], week[0]]


def earned(a, b):
    if not all(
        isinstance(v, (list, tuple))
        and len(v) == 3
        and all(type(x) is int for x in v)
        and 0 < v[0] < 100
        and 0 <= v[1] < 1000
        and 0 <= v[2] <= 10000
        for v in (a, b)
    ):
        return False
    delta = (b[0] - a[0]) * 1000 + b[1] - a[1]
    return 0 < delta == b[2] - a[2] and delta <= 10000


def assessed(item):
    return Assessment(item.observation, (step(item.observation, item.decision),), item.decision)


def action(o, record):
    if (
        o.scene == "FUND_PRIZE"
        and record
        and record[-1]["intent"] == "claim_levels"
        and record[-1].get("verified")
    ):
        return "ack_levels", (961, 724, 969, 732)
    if o.scene in {"CITY_FUND_LEVELS", "FUND_LEVELS_READY"} and not record:
        return "open_tasks", (1496, 46, 1504, 54)
    if o.scene == "FUND_LEVELS_READY" and record and record[-1]["intent"] == "levels":
        return "claim_levels", (1357, 1024, 1365, 1032)
    if o.scene == "FUND_TASKS" and record:
        if record[-1]["intent"] == "open_tasks" and o.facts.get("fund_claimable") is True:
            return "claim_task_xp", (1712, 1024, 1720, 1032)
        if record[-1]["intent"] == "claim_task_xp" and record[-1].get("verified"):
            return "levels", (1280, 46, 1288, 54)
    return None


def verified_steps(rows):
    """Both transactions and the return to the levels page must be accounted for."""
    require(
        [r["intent"] for r in rows]
        == ["open_tasks", "claim_task_xp", "levels", "claim_levels", "ack_levels"]
    )
    previous = 0
    for row in rows:
        rc = row.get("receipt") or {}
        cmd = row["command"]
        require(
            rc.get("state") == "SENT"
            and cmd["origin"] == "WGC"
            and rc["action"] == "reviewed_click"
            and rc["session_id"] == cmd["session_id"]
            and rc["frame_id"] == cmd["frame_id"] == row["frame"]
            and previous < cmd["captured_ns"] < rc["completed_ns"]
        )
        previous = rc["completed_ns"]
    for r in (rows[1], rows[3], rows[4]):
        require(
            r.get("verified")
            and r.get("result_frame")
            and re.fullmatch("fund-[0-9a-f]{32}", r["result_segment"])
        )
    require(
        earned(rows[1]["meter"], rows[1]["after"])
        and rows[1]["after"] == rows[2]["meter"] == rows[3]["meter"]
    )
    return {"before": rows[1]["meter"], "after": rows[1]["after"]}


def finish(p, old, m, current, owner, root, report, rows):
    require(not report["pending"] and report["pass_rewards"] == report["battle_pass"] == "claimed")
    change = verified_steps(rows)
    proof = read(root / rows[-1]["result_segment"] / "summary.json")
    require(
        proof["steps"] == rows and proof["day"] == current["day"] and proof["rewards"] == report
    )
    require(
        read(LEDGER) == old
        and m.view()["current"] == current
        and game_day().isoformat() == current["day"]
    )
    require(not (root / "stop").exists())
    manager = Manager(p)
    require(manager.status()["state"] == "ON_TARGET")
    w = WindowManager(p).get_info()
    require((owner.pid, owner.hwnd, owner.process_started) == (w.pid, w.hwnd, w.process_started))
    manager.close(expected_pid=owner.pid)
    require(manager.status()["state"] == "NOT_RUNNING")
    report["review"] = [r for r in report["review"] if r != "needs_calibration_open_pass"]
    current["rewards"].update(battle_pass="claimed", pass_rewards="claimed")
    current.update(reward_review=report["review"], fund=change)
    old.update(
        closed=True,
        retained=False,
        followup={"state": "verified", "fund": change, "day": current["day"]},
    )
    atomic(root / "followup.json", old)
    atomic(LEDGER, old)
    m.update(current, finalize=True)
    print("verified", change, "closed", old["closed"])


def run(session, account="default", *, finalize=False):
    import cv2

    cv2.setNumThreads(1)
    p = load_profile("zzz")
    old = read(LEDGER)
    m = Monitor(STATE, account, VERSION)
    day = game_day().isoformat()
    current = m.view().get("current") or {}
    require(
        current.get("day") == day
        and current.get("node") == "A7"
        and current.get("daily")
        and old.get("probe_menus")
        and old.get("daily_verified")
        and old.get("retained")
        and old.get("disposition") == "hold"
        and not old.get("closed")
        and old.get("version") == installed(p) == VERSION
        and not old.get("pending")
        and not old.get("farm_pending")
        and Path(old["executable"]) == p.executable
    )
    require(re.fullmatch("[0-9a-f]{32}", old["run_id"]))
    root = RUNS / old["run_id"]
    origin = read(root / "summary.json")
    require(
        all(
            origin[k] == old[k]
            for k in (
                "pid",
                "hwnd",
                "process_started",
                "run_id",
                "executable",
                "game",
                "version",
                "menu_samples",
                "runs",
                "daily_verified",
                "retained",
                "disposition",
            )
        )
    )
    owner = WindowManager(p).get_info()
    require(
        (owner.pid, owner.hwnd, owner.process_started)
        == (old["pid"], old["hwnd"], old["process_started"])
    )
    report = old["rewards"]
    rows = old.setdefault("fund_steps", [])
    if finalize:
        return finish(p, old, m, current, owner, root, report, rows)
    require(session and not (root / "stop").exists())
    vp = VisualProcessor(assets=ASSETS)
    vp.prepare("zzz")
    advisor = Terra.configured("live", session=session)

    def guard():
        require(day == game_day().isoformat() and not (root / "stop").exists())
        require(
            advisor.session
            and time.time()
            - (advisor.root / "sessions" / advisor.session / "pulse").stat().st_mtime
            < 12
        )

    with (
        InputController(p, allow_elevation=True) as ctrl,
        ObservationStream(p, vision_policy, processor=vp) as stream,
    ):
        return drive(owner, ctrl, stream, root, report, rows, guard, lambda: atomic(LEDGER, old))


def next_step(o, first, rows, hud):
    """In a full run require DONE, a visible F3 shortcut and the verified free path."""
    if hud is None:
        return action(o, rows)
    from .menu_probe import key_visible

    if not rows:
        if (
            o.scene == "DONE"
            and o.facts.get("engagement") == 400
            and o.facts.get("rewards_claimed") is True
        ):
            return "close_daily", None
        return None
    if rows[-1]["intent"] == "close_daily":
        if (
            o.scene in {"WORLD", "CAFE_COUNTER", "STORE_COUNTER", "BOX_COUNTER"}
            and o.facts.get("counter_ready") is not False
            and all(key_visible(hud, f.pixels, "city_fund") for f in (first, o.frame))
        ):
            return "open_fund", None
        return None
    require([r["intent"] for r in rows[:2]] == ["close_daily", "open_fund"])
    return action(o, rows[2:])


def reconcile(o, rows, report, fields, segment):
    pending = report.get("pending")
    if not pending:
        return False
    require(
        rows
        and pending == rows[-1]
        and (pending.get("receipt") or {}).get("state") == "SENT"
        and o.frame.captured_ns > pending["receipt"]["completed_ns"]
    )
    r = rows[-1]
    if (
        r["intent"] == "claim_task_xp"
        and o.scene == "FUND_TASKS"
        and o.facts.get("fund_claimable") is False
        and earned(r["meter"], fields)
    ):
        r["after"] = fields
        report["battle_pass"] = "claimed"
    elif r["intent"] == "claim_levels" and o.scene == "FUND_PRIZE":
        # Unlock only the acknowledgement. An overlay is not a verified return.
        r["prize_seen"] = True
    elif not (
        r["intent"] == "ack_levels"
        and o.scene == "CITY_FUND_LEVELS"
        and fields
        and len(rows) >= 2
        and rows[-2]["intent"] == "claim_levels"
        and fields == rows[-2]["meter"]
    ):
        return False
    else:
        report["pass_rewards"] = "claimed"
    r.update(verified=True, result_frame=o.frame.frame_id, result_segment=segment)
    report["pending"] = None
    return True


def no_new_level(rows, report, fields, first, last):
    """A free XP claim can leave the same level with no new prize button."""
    from visual_processing.games.menu_ocr import for_image

    if (
        report.get("pending")
        or report.get("battle_pass") != "claimed"
        or [r["intent"] for r in rows[-3:]] != ["open_tasks", "claim_task_xp", "levels"]
    ):
        return None
    start, xp, back = rows[-3:]
    if not (
        xp.get("verified")
        and earned(xp.get("meter"), fields)
        and xp["meter"][0] == fields[0]
        and fields == xp.get("after") == back.get("meter")
        and start.get("meter") == xp["meter"]
        and start.get("scene") == "CITY_FUND_LEVELS"
        and all((r.get("receipt") or {}).get("state") == "SENT" for r in rows[-3:])
    ):
        return None
    for im in (first, last):
        # In this layout a paid upgrade is the only remaining button. It has
        # no input binding. An unreadable or occupied free slot is inconclusive.
        if (
            im.shape[:2] != (1080, 1920)
            or im[998:1046, 1299:1400, :3].mean() > 4
            or for_image(im).line("upgrade", (1610, 990, 1810, 1052), ("light", 112)) != "计划升级"
        ):
            return None
    return {"before": xp["meter"], "after": fields, "new_level": False}


def after_level_click(first, current, rows, report):
    """The generic reward overlay is meaningful only after this exact level claim."""
    if not rows or report.get("pending") != rows[-1] or rows[-1]["intent"] != "claim_levels":
        return False
    rc = rows[-1].get("receipt") or {}
    return (
        rc.get("state") == "SENT"
        and rc.get("action") == "reviewed_click"
        and rc.get("frame_id") == rows[-1].get("frame")
        and rc.get("session_id") == first.frame.session_id == current.frame.session_id
        and first.frame.frame_id < current.frame.frame_id
        and type(rc.get("completed_ns")) is int
        and rc["completed_ns"] < first.frame.captured_ns < current.frame.captured_ns
    )


def level_receipt(first, current, rows, report):
    return after_level_click(first, current, rows, report) and all(
        o.scene == "DAILY_REWARD" and o.facts.get("reward_prompt") == "确认"
        for o in (first, current)
    )


def reviewed_prize(first, current, rows, report, recovery):
    """After passive review, independently locate a free receipt on two fresh frames."""
    from visual_processing.games.zzz_menu import free_receipt

    if (
        not recovery
        or not recovery.gate.reading_receipt
        or recovery.gate.result.get("scene") != "FUND_PRIZE"
        or not after_level_click(first, current, rows, report)
        or any(
            not recovery.fresh(o.frame)
            or o.facts.get("dialog")
            or o.scene not in {"UNKNOWN", "DAILY_REWARD", "BOX_REWARD", "FUND_PRIZE"}
            for o in (first, current)
        )
    ):
        return None
    a, b = (free_receipt(o.frame.pixels) for o in (first, current))
    if a and b and a[0] == b[0] and max(abs(x - y) for x, y in zip(a[1], b[1])) <= 5:
        return b[1]
    return None


def drive(owner, ctrl, stream, root, report, rows, guard, save, *, hud=None, supervisor=None):
    """Share the claim sequence between a retained probe and an optional full run."""
    day = game_day().isoformat()
    ocr = WindowsOCR()
    folder = root / ("fund-" + uuid4().hex)
    log = VisionEvents(folder)
    print(folder.name, flush=True)

    def persist():
        save()
        atomic(folder / "summary.json", {"day": day, "rewards": report, "steps": rows})

    stream.request(vision_policy.DETAIL)
    deadline = time.monotonic() + 40
    after = time.perf_counter_ns()
    prev = receipt = before = None
    meter_misses = 0
    recovery = None
    try:
        while time.monotonic() < deadline:
            guard()
            require(game_day().isoformat() == day)
            item = stream.take(after_ns=after, timeout=7, max_age_ms=700)
            o = item.observation
            f = o.frame
            check_window(owner, f)
            require(f.input_ready and f.window.is_foreground)
            if receipt:
                validate_after(receipt, before, f)
            if recovery and not recovery.admit(f):
                prev = None
                continue
            if prev is None or not stable(prev.observation, o, "daily"):
                prev = item
                continue
            node = "fund." + o.scene
            from apps.learning import fund_variant, observe

            observe("fund.levels", f, o.scene, fund_variant(o.scene))
            first = prev.observation.frame
            log.record(assessed(prev), handling={"node": node, "basis_for": f.frame_id})
            fields = None
            if o.scene in {"FUND_TASKS", "CITY_FUND_LEVELS", "FUND_LEVELS_READY"}:
                a = asyncio.run(meter(ocr, first, prev.observation.facts))
                b = asyncio.run(meter(ocr, f, o.facts))
                fields = a if a and a == b else None
                print("meter", fields, o.facts, flush=True)
                if fields is None and meter_misses < 3:
                    log.record(
                        assessed(item),
                        handling={
                            "node": node,
                            "basis": first.frame_id,
                            "reason": "meter_unstable",
                            "readings": [a, b],
                        },
                    )
                    meter_misses += 1
                    prev = None
                    continue
                meter_misses = 0
            trusted = (
                item.decision.kind == prev.decision.kind == "accept"
                and not o.issues
                and not prev.observation.issues
            )
            ack_box = None
            if trusted and level_receipt(prev.observation, o, rows, report):
                o = replace(o, scene="FUND_PRIZE")
                rows[-1]["receipt_source"] = "DAILY_REWARD"
            elif recovery:
                ack_box = reviewed_prize(prev.observation, o, rows, report, recovery)
                if ack_box:
                    o = replace(o, scene="FUND_PRIZE")
                    trusted = True
                    rows[-1]["receipt_source"] = "external_and_l3"
                    from apps.learning import Finding, observe

                    observe(
                        "fund.levels",
                        f,
                        "FUND_PRIZE",
                        Finding("reward_variant", "城募需要外部识别"),
                    )
            if trusted and reconcile(o, rows, report, fields, folder.name):
                persist()
            choice = (
                next_step(o, first, rows, hud) if trusted and not report.get("pending") else None
            )
            print("fund", o.scene, f.frame_id, choice, flush=True)
            if not choice:
                unchanged = None
                if trusted and hud is not None and o.scene == "CITY_FUND_LEVELS":
                    unchanged = no_new_level(rows, report, fields, first.pixels, f.pixels)
                    if unchanged:
                        report["pass_rewards"] = "unavailable"
                complete = bool(
                    rows and rows[-1]["intent"] == "ack_levels" and rows[-1].get("verified")
                )
                if (
                    not complete
                    and not unchanged
                    and supervisor
                    and supervisor.advisor
                    and recovery is None
                ):
                    recovery = supervisor.window("fund")
                    recovery.enable(ctrl)
                    supervisor.context.update(intent=(rows[-1]["intent"] if rows else "open_fund"))
                    expected = (
                        ["FUND_PRIZE", "DAILY_REWARD"]
                        if report.get("pending") and rows and rows[-1]["intent"] == "claim_levels"
                        else ["CITY_FUND_LEVELS", "FUND_TASKS", "FUND_LEVELS_READY", "WORLD"]
                    )
                    if recovery.ask(
                        f,
                        "timeout",
                        scene=o.scene,
                        expected=expected,
                        detail=(
                            "城募免费等级已点过。若画面为已获得物品的免费确认弹窗，"
                            "用 hold + FUND_PRIZE 标明，本地新帧核实后仅关闭弹窗。"
                            "购买、解锁、付费选择均不得确认。"
                            if "FUND_PRIZE" in expected
                            else None
                        ),
                        pending=bool(report.get("pending")),
                        level="L3 / 城募",
                    ):
                        after = time.perf_counter_ns()
                        deadline = time.monotonic() + recovery.duration
                        prev = None
                        persist()
                        continue
                log.record(
                    assessed(item),
                    handling={
                        "node": node,
                        "basis": first.frame_id,
                        "reason": "no_new_level"
                        if unchanged
                        else "verified"
                        if complete
                        else "review",
                        "meter": fields,
                    },
                )
                persist()
                return verified_steps(rows[-5:]) if complete else unchanged
            intent, box = choice
            if intent == "ack_levels" and ack_box:
                box = ack_box
            if intent == "claim_task_xp":
                require(fields and fields[2] < 10000)
            if intent == "claim_levels":
                require(
                    fields and fields == rows[-1]["meter"] and report["battle_pass"] == "claimed"
                )
            require(not report.get("pending") and not any(r["intent"] == intent for r in rows))
            op = {"close_daily": "escape", "open_fund": "f3"}.get(intent, "click_element")
            cmd = Command.for_frame(f, op, box)
            cmd.point(f)
            row = {
                "intent": intent,
                "scene": o.scene,
                "basis": first.frame_id,
                "frame": f.frame_id,
                "command": asdict(cmd),
                "segment": folder.name,
            }
            row["meter"] = fields
            rows.append(row)
            report["pending"] = row
            persist()
            guard()
            receipt = ctrl.perform(f, cmd)
            row["receipt"] = asdict(receipt)
            log.record(
                assessed(item),
                handling=dict(
                    node=node,
                    basis=first.frame_id,
                    **{k: v for k, v in row.items() if k != "basis"},
                ),
            )
            if intent in ("open_tasks", "levels", "close_daily", "open_fund"):
                report["pending"] = None
            persist()
            prev = None
            before = f
            after = receipt.completed_ns + 2_000_000_000
        raise LaunchError("FUND_TIMEOUT", "城募观察超时")
    finally:
        log.finish()


def from_daily(live, stream, ctrl, menu, campaign):
    """Optional F3 path after daily + target commit. Never replay an unverified claim."""
    from apps.menu_rewards import review

    report = menu.report
    require(
        live.status.get("daily_verified")
        and campaign.run["daily"]
        and not live.status.get("pending")
        and not live.status.get("farm_pending")
        and not report["pending"]
        and not live.status.get("fund_steps")
    )
    if not menu.hud or (report.get("battle_pass"), report.get("pass_rewards")) != (
        "unchecked",
        "unchecked",
    ):
        review(report, "fund_unavailable")
        return
    rows = live.status["fund_steps"] = []
    change = drive(
        live.owner,
        ctrl,
        stream,
        live.folder,
        report,
        rows,
        live.check,
        live.persist,
        hud=menu.hud,
        supervisor=live.supervisor,
    )
    if report["pending"]:
        raise LaunchError("PENDING", "城募回执未核实，禁止再领")
    if change:
        campaign.run["fund"] = change
    else:
        review(report, "fund_not_verified")
    live.persist()


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--terra-session")
    cli.add_argument("--finish", action="store_true")
    cli.add_argument("--execute", required=True, action="store_true")
    args = cli.parse_args()
    with windows.launch_lock("zzz.daily"):
        run(args.terra_session, finalize=args.finish)
