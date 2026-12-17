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
        if scene == "F2_COMBAT":
            return "click_element", (1162, 174, 1170, 182)
    return None


def close_tasks(live, vp, ctrl, campaign, check_window):
    """Re-read in a new stream. Old or rejected frames cannot move the cursor."""
    with ObservationStream(live.profile, vision_policy, processor=vp) as stream:
        stream.request(vision_policy.DETAIL)
        cutoff = time.perf_counter_ns()
        end = time.monotonic() + 55
        previous = receipt = before = training = None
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
        while time.monotonic() < end:
            item = read()
            o = item.observation
            f = o.frame
            if receipt:
                validate_after(receipt, before, f)
            if item.decision.kind != "accept" or o.issues:
                previous = None
                continue
            old, previous = previous, o
            if not old or not stable(old, o, "closing"):
                continue
            action = step(o.scene, o.facts, saved=training is not None)
            key = (o.scene, training is not None)
            if not action or key in seen:
                continue
            if receipt:
                live.status.pop("pending", None)
                receipt = None
            op, data = action
            live.status.setdefault("closing", []).append(
                {"scene": o.scene, "basis": old.frame.frame_id, "frame": f.frame_id, "step": op}
            )
            if op == "save":
                training = data
                campaign.monitor.update(campaign.run, training=training)
                campaign.run["refresh"] = "verified"
                if not any(k[0] == "open_pass" for k in menu.steps.routes):
                    review(menu.report, "needs_calibration_open_pass")
                    return training
                previous = None
                continue
            if op == "pass":
                menu.city_fund(f)
                if menu.report["pending"]:
                    raise LaunchError("PENDING", "城募奖励未复核")
                return training
            seen.add(key)
            cmd = Command.for_frame(f, op, data)
            cmd.point(f)
            live.status["pending"] = {"phase": "closing", "frame": f.frame_id, "step": op}
            live.persist()
            live.check()
            receipt = ctrl.perform(f, cmd)
            before, cutoff, previous = f, receipt.completed_ns, None
        raise LaunchError("F2_REVIEW", "未取得稳定的训练目标或城募返回画面")
