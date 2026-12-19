"""Bounded F1/F3 calibration after verified free daily. No reward clicks."""

import time
from dataclasses import asdict

import cv2

from apps.node_control import Location
from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from visual_processing.games.zzz import crop, preview

from .submachines import stable
from .vision_policy import DETAIL


def key_visible(hud, pixels, name):
    from visual_processing.games.zzz_rewards import HUD

    key = HUD[name][2]
    image = crop(preview(pixels), key, 2)
    return any(
        cv2.matchTemplate(image, k, cv2.TM_CCOEFF_NORMED).max() >= 0.94
        for _, k, _ in hud.refs[name]
    )


def probe(live, stream, ctrl, hud, log, check_window):
    """Record only uncalibrated pages. An unknown page cannot trigger a claim."""
    if not hud or not live.status.get("daily_verified"):
        raise LaunchError("NO_ANCHOR", "缺少日常终态或快捷键参考图")
    report = live.status["rewards"]
    if report["pending"] or not {
        "needs_calibration_open_signin",
        "needs_calibration_open_pass",
    }.issubset(report["review"]):
        raise LaunchError("ALREADY_CALIBRATED", "只在缺少两处菜单样本时采集")
    rows = live.status["menu_samples"] = []
    stream.request(DETAIL)
    anchor = receipt = None

    def pair(key):
        previous = None
        deadline = time.monotonic() + 16
        after = time.perf_counter_ns()
        if receipt:
            after = max(
                after,
                receipt.completed_ns + (3_500_000_000 if key is None else 900_000_000),
            )
        while time.monotonic() < deadline:
            live.check()
            item = stream.take(after_ns=after, timeout=7, max_age_ms=500)
            o = item.observation
            f = o.frame
            check_window(live.owner, f)
            if not f.input_ready or not f.window.is_foreground:
                raise LaunchError("NOT_FOREGROUND", "采样时焦点变化")
            if receipt:
                validate_after(receipt, anchor, f)
            if key == "close_daily":
                ok = (
                    o.scene == "DONE"
                    and o.facts.get("rewards_claimed") is True
                    and o.facts.get("engagement") == 400
                )
            elif key == "levels":
                ok = o.scene in {"CITY_FUND_LEVELS", "FUND_LEVELS_READY"}
            elif key:
                ok = o.scene in {
                    "WORLD",
                    "CAFE_COUNTER",
                    "BOX_COUNTER",
                    "STORE_COUNTER",
                } and key_visible(hud, f.pixels, key)
            else:
                # A new menu is an unlabeled sample. Require two non-blank,
                # visibly changed frames. Only one Escape is allowed after F1.
                thumb = cv2.resize(f.pixels[:, :, :3], (64, 36))
                ref = cv2.resize(anchor.pixels[:, :, :3], (64, 36))
                accepted = {
                    "f1": {"EVENTS_LIST"},
                    "f3": {"CITY_FUND_LEVELS", "FUND_LEVELS_READY"},
                    "reviewed_click": {"FUND_TASKS"},
                }[receipt.action]
                ok = (
                    (o.scene == "UNKNOWN" or o.scene in accepted)
                    and thumb.std() > 20
                    and cv2.absdiff(thumb, ref).mean() > 25
                )
            if key and (o.issues or item.decision.kind != "accept"):
                ok = False
            if not ok:
                previous = None
                continue
            if previous and stable(previous.observation, o, "daily"):
                return previous, item
            previous = item
        raise LaunchError("PROBE_TIMEOUT", "未核实采样前置条件，未重试输入")

    for page, key, operation in (
        ("close_daily", "close_daily", "escape"),
        ("open_events", "events", "f1"),
        ("events_sample", None, "escape"),
        ("open_city_fund", "city_fund", "f3"),
        ("fund_sample", None, None),
    ):
        first, item = pair(key)
        anchor = item.observation.frame
        row = {
            "page": page,
            "scene": item.observation.scene,
            "frame": anchor.frame_id,
            "basis": first.observation.frame.frame_id,
        }
        loc = Location(None, None, "probe", page, 0, DETAIL, None)
        log.record(first, loc, calibration=page)
        rows.append(row)
        if operation:
            cmd = Command.for_frame(anchor, operation)
            row["command"] = asdict(cmd)
            live.prepare(row)
            try:
                receipt = ctrl.perform(anchor, cmd)
            except LaunchError as exc:
                log.record(item, loc, error=exc.code, calibration=page)
                raise
            row["receipt"] = asdict(receipt)
        log.record(item, loc, calibration=page, sample_record=row)
        live.persist()
        print("probe", page, anchor.frame_id, flush=True)
    # The reviewed levels header is a prerequisite for switching tabs.
    # This probe never clicks a task, reward, purchase or selection.
    if item.observation.scene in {"CITY_FUND_LEVELS", "FUND_LEVELS_READY"}:
        # F3 was already checked on the preceding sample pair. That pair
        # is not the source frame of F3 and cannot validate its receipt.
        receipt = None
        first, item = pair("levels")
        anchor = item.observation.frame
        loc = Location(None, None, "probe", "open_tasks", 0, DETAIL, None)
        log.record(first, loc, calibration="open_tasks")
        cmd = Command.for_frame(anchor, "click_element", (1496, 46, 1504, 54))
        row = {
            "page": "open_tasks",
            "frame": anchor.frame_id,
            "basis": first.observation.frame.frame_id,
            "command": asdict(cmd),
        }
        live.prepare(row)
        receipt = ctrl.perform(anchor, cmd)
        row["receipt"] = asdict(receipt)
        rows.append(row)
        log.record(item, loc, calibration="open_tasks", sample_record=row)
        first, item = pair(None)
        row = {
            "page": "tasks_sample",
            "frame": item.observation.frame.frame_id,
            "basis": first.observation.frame.frame_id,
        }
        rows.append(row)
        log.record(first, loc, calibration="tasks_sample")
        log.record(item, loc, calibration="tasks_sample", sample_record=row)
        live.persist()
        print("probe tasks_sample", row["frame"], flush=True)
