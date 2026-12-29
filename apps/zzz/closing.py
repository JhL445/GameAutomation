"""Bounded, evidence-gated return to the F2 training tab before closing a full run."""

import time

from apps.menu_rewards import MenuRewards, review
from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from visual_processing.levels.zzz import VERSION
from visual_processing.stream import ObservationStream

from . import vision_policy
from .submachines import stable


def step(scene, facts, *, saved=False):
    """The exit path never clicks a farm entry, purchase or equipment control."""
    if scene == "DONE" and facts.get("engagement") == 400 and facts.get("rewards_claimed") is True:
        return ("pass", None) if saved else ("click_element", (1162, 174, 1170, 182))
    if scene == "DISC_TRAINING":
        if saved:
            return "click_element", (982, 176, 990, 184)
        if facts.get("training"):
            return "save", facts["training"]
    if not saved:
        if scene == "WORLD":
            return "f2", None
        if scene in {"EXP_4", "CHECK_POWER", "DISC_STAGE"}:
            return "escape", None
        if scene in {"F2_COMBAT", "F2_TARGETS"}:
            return "click_element", (1162, 174, 1170, 182)
    return None


def close_tasks(live, vp, ctrl, campaign, check_window):
    """Re-read in a new stream. Old or rejected frames cannot move the cursor."""
    if (
        campaign.workflow.current != "refresh"
        or not campaign.run["daily"]
        or live.status.get("pending")
        or live.status.get("farm_pending")
        or live.status.get("rewards", {}).get("pending")
    ):
        raise LaunchError("PENDING", "仍有未核实的日常或副本操作")
    with ObservationStream(live.profile, vision_policy, processor=vp) as stream:
        stream.request(vision_policy.DETAIL)
        cutoff = time.perf_counter_ns()
        end = time.monotonic() + 55
        previous = receipt = before = training = None
        checked = False
        missing = []
        seen = set()

        def read():
            live.check()
            item = stream.take(after_ns=cutoff, timeout=7, max_age_ms=700)
            f = item.observation.frame
            check_window(live.owner, f)
            if not f.input_ready or not f.window.is_foreground:
                raise LaunchError("NOT_FOREGROUND", "刷新目标时失去焦点")
            return item

        menu = MenuRewards(
            "zzz",
            VERSION,
            live.status,
            lambda: read().observation.frame,
            ctrl,
            live.persist,
            live.check,
            record=False,
        )
        window = live.supervisor.window("refresh")
        o = None
        while True:
            if time.monotonic() >= end:
                expected = (
                    {"DONE", "DISC_TRAINING"}
                    if checked
                    else {
                        "WORLD",
                        "DONE",
                        "DISC_TRAINING",
                        "F2_COMBAT",
                        "F2_TARGETS",
                        "EXP_4",
                        "CHECK_POWER",
                        "DISC_STAGE",
                    }
                )
                if o and window.ask(
                    o.frame,
                    "timeout",
                    scene=o.scene,
                    expected=expected,
                    targets={"recover": expected},
                    pending=bool(menu.report["pending"]),
                    level=o.detail,
                    issues=o.issues,
                ):
                    end = time.monotonic() + window.duration
                    cutoff, previous = time.perf_counter_ns(), None
                    continue
                window.unresolved()
                break
            item = read()
            o = item.observation
            f = o.frame
            if not window.fresh(f):
                continue
            if receipt:
                validate_after(receipt, before, f)
            if o.scene == "UNKNOWN" and (receipt or checked) and training_header(f.pixels):
                from dataclasses import replace

                # The tab is identifiable. No training values are inferred here.
                o = replace(o, scene="DISC_TRAINING", facts={"training": None}, issues=[])
                header_only = True
            else:
                header_only = False
            if o.scene != "DISC_TRAINING" or o.facts.get("training") or o.issues:
                missing.clear()
            if (item.decision.kind != "accept" and not header_only) or o.issues:
                previous = None
                continue
            old, previous = previous, o
            if not old or not stable(old, o, "closing"):
                continue
            action = step(o.scene, o.facts, saved=checked)
            if not checked and o.scene == "DISC_TRAINING" and o.facts.get("training") is None:
                # Known tab, missing optional target. Do not turn a failed
                # refresh into a new target or a reason to repeat a dungeon.
                missing.append([old.frame.frame_id, f.frame_id])
                previous = None
                if len(missing) < 3:
                    continue
                action = ("preserve", None)
            key = (o.scene, checked)
            if not action or key in seen:
                continue
            if not window.agrees(o.scene):
                window.unresolved()
                break
            live.supervisor.record("refresh", o.scene, action[0])
            window = live.supervisor.window("refresh")
            if receipt:
                live.status.pop("pending", None)
                receipt = None
            op, data = action
            live.status.setdefault("closing", []).append(
                {
                    "scene": o.scene,
                    "basis": old.frame.frame_id,
                    "frame": f.frame_id,
                    "step": op,
                }
            )
            if op in ("save", "preserve"):
                checked = True
                training = data
                if op == "preserve":
                    campaign.run.update(refresh="unverified", refresh_attempts=missing.copy())
                else:
                    campaign.run["refresh"] = "verified"
                campaign.monitor.update(campaign.run, training=training)
                if not live.status.get("free_fund") and not any(
                    k[0] == "open_pass" for k in menu.steps.routes
                ):
                    review(menu.report, "needs_calibration_open_pass")
                    return training
                previous = None
                continue
            if op == "pass":
                if live.status.get("free_fund"):
                    from .fund import from_daily

                    from_daily(live, stream, ctrl, menu, campaign)
                    return training
                menu.city_fund(f)
                if menu.report["pending"]:
                    raise LaunchError("PENDING", "城募奖励未复核")
                return training
            seen.add(key)
            cmd = Command.for_frame(f, op, data)
            cmd.point(f)
            live.status["pending"] = {
                "phase": "closing",
                "frame": f.frame_id,
                "step": op,
            }
            live.persist()
            live.check()
            receipt = ctrl.perform(f, cmd)
            before, cutoff, previous = f, receipt.completed_ns, None
        raise LaunchError("F2_REVIEW", "未取得稳定的训练目标或城募返回画面")


def training_header(image):
    """The selected F2 training tab survives a changed target or card layout."""
    from visual_processing.l3_ocr import recognizer

    if image.shape[:2] != (1080, 1920):
        return False

    def active(x):
        b, g, r = image[153:205, x : x + 100, :3].transpose(2, 0, 1)
        return ((b < 75) & (g > 155) & (r > 195)).mean() > 0.55

    if not active(1120) or active(932):
        return False
    model = recognizer()
    if model is None:
        return False
    for x, r, text in ((931, 1048, "日常"), (1120, 1221, "训练"), (1320, 1406, "作战")):
        line = model.recognize(image[154:209, x:r, :3], compact=True)
        if (line.score or 0) < 0.9 or "".join(line.text.split()) != text:
            return False
    return True


def resume_meter(live, vp, ctrl, campaign, check_window):
    """Look for a fresh DONE pair. No reward controls or replayed historical click."""
    from visual_processing.games.zzz_energy import pair_energy
    from visual_processing.demonstration import Trace

    state = live.status
    campaign.run.update(
        extras=state.get("extras", {}), activity_reward_source=state.get("activity_reward_source")
    )
    proof = Trace(live.folder / "recheck", "zzz", source="meter_resume")
    cutoff = time.perf_counter_ns()
    end = time.monotonic() + 14
    old = sent = receipt = None
    window = live.supervisor.window("select")
    window.enable(ctrl)
    with ObservationStream(live.profile, vision_policy, processor=vp) as stream:
        stream.request(vision_policy.DETAIL)
        while True:
            live.check()
            campaign.check_day()
            item = stream.take(after_ns=cutoff, timeout=8, max_age_ms=850)
            o = item.observation
            f = o.frame
            check_window(live.owner, f)
            if not f.input_ready or not f.window.is_foreground:
                raise LaunchError("NOT_FOREGROUND", "续接已失焦")
            cutoff = f.captured_ns
            if receipt:
                validate_after(receipt, sent, f)
            if not window.admit(f):
                old = None
                continue
            if time.monotonic() > end:
                proof.record(f)
                if not window.attempted and window.ask(
                    f,
                    "timeout",
                    scene=o.scene,
                    expected=["DONE", "DISC_TRAINING"],
                    targets={"recover": {"DONE", "DISC_TRAINING"}},
                    pending=False,
                    level=o.detail,
                    detail={
                        "goal": "本轮已领400四档，未进本，仅恢复至F2日常页读电量，不重领、不消费。"
                    },
                ):
                    end = time.monotonic() + window.duration
                    cutoff = time.perf_counter_ns()
                    old = None
                    continue
                window.unresolved()
                raise LaunchError("METER_REVIEW", "保留现场，未能回到日常页")
            previous, old = old, o
            if not previous or not stable(previous, o, "meter"):
                continue
            if (
                o.scene == "DONE"
                and item.decision.kind == "accept"
                and not o.issues
                and not previous.issues
                and o.facts.get("engagement") == 400
                and o.facts.get("rewards_claimed") is True
            ):
                value = pair_energy(previous, o)
                if value is None:
                    continue
                for basis in (previous.frame, f):
                    proof.record(basis)
                state.pop("pending", None)
                state["meter_verified"] = {
                    "pair": [previous.frame.frame_id, f.frame_id],
                    "power": value,
                }
                live.supervisor.record("select", o.scene, "verify_power")
                live.persist()
                return {"power_after": value}
            if (
                not sent
                and o.scene in ("UNKNOWN", "DISC_TRAINING")
                and all(training_header(q.frame.pixels) for q in (previous, o))
            ):
                proof.record(previous.frame)
                proof.record(f)
                state["pending"] = {
                    "phase": "resume_meter",
                    "frame": f.frame_id,
                    "step": "daily_tab",
                }
                live.persist()
                live.check()
                sent = f
                receipt = ctrl.perform(
                    f, Command.for_frame(f, "click_element", (982, 176, 990, 184))
                )
                cutoff = receipt.completed_ns
                state["meter_return"] = {"frame": f.frame_id, "completed_ns": cutoff}
                old = None
