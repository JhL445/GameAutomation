"""One pre-payment detour. Leave the instance, restore at a nexus and verify all slots."""

import time

from apps.incidents import reference
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from visual_processing.demonstration import Trace
from visual_processing.games.wuthering_menu import active_health, revive_prompt


def prior_unpaid_defeat(report, run_id, today, root):
    """Only an older stopped fight with positive proof of defeat before any claim.

    Never edit the original journal or accept a missing screenshot as proof.
    """
    import re
    from datetime import date
    from visual_processing.demonstration import events, load_image

    try:
        if (
            report.get("game") != "wuthering"
            or report.get("mode") != "production"
            or report.get("pending") != "challenge"
            or report.get("stop") != "CHECK_COMBAT"
            or report.get("run_id") != run_id
            or not re.fullmatch("[a-f0-9]{32}", run_id)
            or date.fromisoformat(report["day"]) >= date.fromisoformat(today)
        ):
            return False
        battle = report["events"][-1]
        fault = report["failure"]
        review = report["external_reviews"][-1]
        if (
            battle["action"] != fault["action"]
            or battle["action"] != "challenge"
            or battle.get("settled")
            or battle.get("batch")
            or "balance_after" in battle
            or [c["phase"] for c in battle["checkpoints"]] != ["entry", "matched", "combat"]
            or fault["phase"] != "combat"
            or fault["last_confirmed"] != battle["checkpoints"][-1]
            or review["scene"] != "REVIVE_PROMPT"
            or review["choice"] != "escalate"
            or review["pending"] is not False
            or review["phase"] != "C4.fight"
        ):
            return False
        match = re.fullmatch(r"([0-9]+-single)/one/combat/actions/lost-([0-9]+)", fault["trace"])
        if not match or int(match[2]) != fault["frame_id"]:
            return False
        run = root / run_id
        path = run / fault["trace"]
        one = run / match[1] / "one"
        if (
            not path.resolve().is_relative_to(root.resolve())
            or {x.name for x in one.iterdir()} != {"combat", "entry", "pre"}
            or (path.parent / "cleared").exists()
        ):
            return False
        rows = events(path)
        if (
            [e["event"] for e in rows] != ["begin", "frame", "combat_stalled", "external_review"]
            or rows[0]["game"] != "wuthering"
            or rows[0]["source"] != "local"
            or rows[-1]["result"] != review
        ):
            return False
        return all(
            fault[k] == review[k] == rows[1]["frame"][k]
            for k in ("session_id", "frame_id", "captured_ns")
        ) and revive_prompt(load_image(path, rows[1]))
    except (OSError, KeyError, IndexError, ValueError, TypeError, AttributeError):
        return False


def observe(model, image):
    if revive_prompt(image):
        return "REVIVE_PROMPT"
    if model.match(image, "PAY", 0.9) or model.match(image, "SETTLED", 0.9):
        raise LaunchError("PENDING", "复苏路径遇到结算，不重开副本")
    if model.read(image)[0] in ("START", "FIGHT", "ECHO"):
        return "FIGHT"
    if model.match(image, "WORLD", 0.82):
        return "WORLD"
    if model.retry_button(image):
        return "DEFEAT"
    return "UNKNOWN"


def _guide(profile, owner, model, folder, supervisor, guard, progress):
    """Local navigation handles known edges. Ask only at uncalibrated exits and map choices."""
    if not supervisor or not supervisor.advisor or supervisor.game != "wuthering":
        raise LaunchError("REVIVE_REQUIRED", "需要外部协助确认退本与中枢信标")
    opened = left = map_clicked = dismissed = False
    deadline = time.monotonic() + 150
    with (
        FrameCapture(profile, reference_1080=True, shared=True, fps=4) as cam,
        InputController(profile, allow_elevation=True) as ctrl,
    ):

        def read():
            if guard:
                guard()
            if time.monotonic() >= deadline:
                raise LaunchError("REVIVE_TIMEOUT", "未在时限内核实退本复苏")
            f = cam.read()
            w = f.window
            if not (
                f.input_ready
                and f.origin == "WGC"
                and w.is_foreground
                and not w.is_minimized
                and w.game == "wuthering"
                and (w.pid, w.hwnd, w.process_started) == owner
                and w.window_mode == "fullscreen_like"
                and target_matches(w, profile.monitor)
                and model_view(f)
            ):
                raise LaunchError("UNSAFE_WINDOW", "复苏期间游戏实例或前台窗口变化")
            return f

        for step in range(12):
            phase = "C4.revive" if left else "C4.leave"
            trace = Trace(
                folder / f"{step:02}", profile.game, source="local", version=model.version
            )
            if progress:
                progress.segment(trace, phase)
            a = read()
            scene = observe(model, a.pixels)
            for _ in range(16):
                b = read()
                latest = observe(model, b.pixels)
                if (
                    scene == latest
                    and a.frame_id + 1 == b.frame_id
                    and 0 < b.captured_ns - a.captured_ns < 1_000_000_000
                ):
                    break
                a, scene = b, latest
            else:
                raise LaunchError("REVIVE_UNSTABLE", "未核实复苏画面")
            for f in (a, b):
                trace.record(f)
                if progress:
                    progress.frame(f)
            trace.append("revive", node=phase, scene=scene, step=step)
            op = box = None
            if scene == "REVIVE_PROMPT":
                if dismissed:
                    raise LaunchError("REVIVE_UNVERIFIED", "复苏物品窗口仍在，禁止使用道具")
                op, dismissed = "escape", True
            elif not left and scene == "FIGHT" and not opened:
                op, opened = "escape", True
            elif not left and scene == "DEFEAT":
                # Once a downed member is known, take the leave button, never the retry button.
                labels = model.retry_button(b.pixels)
                if labels and labels[1]["text"] == "退出副本":
                    op, box = "click_element", tuple(labels[1]["box"])
            elif not left and scene == "WORLD":
                left, op = True, "field_map"
            if op:
                supervisor.record(phase, scene, op)
                if guard:
                    guard()
                receipt = trace.send(ctrl, Command.for_frame(b, op, box), "restore_party")
                after = read()
                validate_after(receipt, b, after)
                trace.record(after)
                time.sleep(0.7)
                continue
            # At most one scoped command per fresh frame pair. A handoff alone cannot
            # prove teleport or revival, and it is never treated as a reward receipt.
            window = supervisor.window(phase)
            window.enable(ctrl, trace=trace)
            expected = {"PARTY_RESTORED"} if left else {"WORLD"}
            if not window.ask(
                b,
                "unknown",
                scene=scene,
                expected=expected,
                attempts=3,
                level="L3 / revive",
                trace=trace,
            ):
                window.unresolved()
                raise LaunchError("REVIVE_REVIEW", "中枢复苏未核实，暂停本场")
            choice = window.gate.result["choice"]
            if choice == "rejoin" and left and map_clicked and scene == "WORLD":
                return
            if choice == "control":
                for _ in range(8):
                    if window.admit(read()):
                        break
                else:
                    raise LaunchError("REVIVE_UNVERIFIED", "恢复动作未获得后续帧")
                action = window.gate.delegation.audit.get("operation")
                if left and scene == "UNKNOWN" and action == "click_element":
                    map_clicked = True
                supervisor.record(phase, scene, action)
            time.sleep(2 if choice == "wait" or left else 0.7)
    raise LaunchError("REVIVE_UNVERIFIED", "未核实到达中枢并恢复全队")


def verify_slots(model, image, index, *, require_full=False):
    """Each switch is confirmed by an active portrait on two world frames."""
    order = (2, 3, 1)
    if not model.match(image, "WORLD", 0.82):
        return None
    slot = model.slot(image)
    if slot not in order or (index and slot != order[index - 1]):
        return None
    step = "WORLD", f"field_{order[index]}" if index < len(order) else None, slot
    if index and require_full:
        hp = active_health(image)
        if not hp or hp[0] != hp[1]:
            return None
        return (*step, hp)
    return step


def restore(profile, owner, model, folder, supervisor, guard, progress):
    from apps.field_route import traverse

    _guide(profile, owner, model, folder, supervisor, guard, progress)
    verified = traverse(
        profile,
        owner,
        model,
        [("WORLD", None)] * 4,
        folder / "slots",
        decide=lambda image, i: verify_slots(model, image, i, require_full=True),
        guard=guard,
        progress=progress,
    )
    if progress:
        progress.pair("PARTY_RESTORED")
    for item in reversed(supervisor.incidents):
        if item["kind"] == "revive" and item["status"] == "open":
            item.update(
                status="recovered",
                exit_phase="C4.revive",
                result=reference(verified, "PARTY_RESTORED"),
            )
            break
    supervisor.record("C4.revive", "PARTY_RESTORED", "verified")
    supervisor.changed()
