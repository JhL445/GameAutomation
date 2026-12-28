"""Active-season task XP and free track verification."""

from time import sleep

from apps.field_routine import Review, NotSent
from visual_processing.games.menu_ocr import for_image
from visual_processing.games.wuthering_daily import active_radio, radio_result


BUTTONS = {
    "close_level": (796, 786, 1060, 846),
    "open_track": (52, 166, 102, 216),
    "free_levels": (1220, 953, 1398, 989),
    "confirm_free": (1220, 953, 1398, 989),
}


def next_step(before, current, sent):
    """Only authorize the next unpaid operation. No replay of either collection."""
    if not current:
        return None
    page = current["label"]
    if page == "free_receipt":
        return "confirm_free" if "free_levels" in sent and "confirm_free" not in sent else None
    if not progress_verified(before, current):
        return None
    if page == "radio_level_up" and not sent:
        return "close_level"
    if (
        page == "radio_tasks"
        and not current["collect_all"]
        and current.get("ticks")
        and "open_track" not in sent
    ):
        return "open_track"
    if page == "radio_track" and "open_track" in sent:
        if current["collect_all"] and "free_levels" not in sent:
            return "free_levels"
        if not current["collect_all"] and current.get("current_checked"):
            return "finish"
    return None


def progress_verified(before, current):
    # Only a re-entry with completed task cards can start at unchanged XP.
    return xp(current) > xp(before) or (
        before.get("battle_pass") == "claimed"
        and before.get("pass_rewards") == "check_track"
        and xp(current) == xp(before)
    )


def local_step(sample, before, sent, trace):
    """Re-observe animation and OCR jitter, without repeating a single input."""
    for attempt in range(1, 4):
        first = sample()
        frame = sample()
        a, b = radio_result(first.pixels), radio_result(frame.pixels)
        stable = (
            first.session_id == frame.session_id
            and frame.frame_id == first.frame_id + 1
            and 0 < frame.captured_ns - first.captured_ns <= 1_500_000_000
        )
        intent = next_step(before, b, sent) if stable and a and a == b else None
        trace.append(
            "radio_pair",
            first=a,
            second=b,
            intent=intent,
            attempt=attempt,
            frames=[first.frame_id, frame.frame_id],
        )
        if intent:
            return frame, b, intent
    return frame, None, None


def resume_panel(report, root, owner, day, *, terminal=False):
    """Reconcile only navigation to a radio tab, never an actual claim."""
    from visual_processing.demonstration import events, load_image

    try:
        failure = report["failure"]
        if (
            report["game"] != "wuthering"
            or report["day"] != day
            or report["mode"] != "production"
            or report["pending"] != "open_pass"
            or report["node"] != "B1.pass"
            or report["stop"] != "missing_page_evidence"
            or failure["scope"] != (None if terminal else "radio")
            or report["disposition"] != "hold"
            or tuple(report["launch_owner"]) != owner
            or not report["daily"]
            or report["last"]["claimed_tiers"] != 5
            or report["activity"] < 100
            or report["events"][-1]["action"] != "open_pass"
            or not report["run_id"].isalnum()
            or not failure["trace"].endswith("-view")
            or not failure["trace"][:-5].isdigit()
        ):
            return None
        folder = root / report["run_id"] / failure["trace"]
        rows = list(events(folder))
        pair = [e for e in rows if e["event"] == "frame"][-2:]
        if (
            len(pair) != 2
            or any(e["event"] in ("decision", "receipt") for e in rows)
            or pair[1]["frame"]["frame_id"] != failure["frame_id"]
            or any(
                (f["frame"]["pid"], f["frame"]["hwnd"]) != owner[:2]
                or f["frame"]["session_id"] != failure["session_id"]
                for f in pair
            )
        ):
            return None
        if terminal:
            from visual_processing.games.field_steps import Steps
            from visual_processing.games.wuthering import Wuthering

            a, b = (e["frame"] for e in pair)
            if (
                failure.get("expected") != "wu_terminal"
                or failure.get("input_pending") is not False
                or rows[-1]["event"] != "stop"
                or not all(f["is_foreground"] for f in (a, b))
                or b["frame_id"] != a["frame_id"] + 1
                or not 0 < b["captured_ns"] - a["captured_ns"] < 1_000_000_000
                or not all(e.get("verified") for e in report["events"][:-1])
                or any(e["event"] in ("recovery_input", "recovery_intent") for e in rows)
                or not any(
                    e["event"] == "external_review"
                    and e["result"].get("choice") == "rejoin"
                    and e["result"].get("scene") == "WU_TERMINAL"
                    for e in rows
                )
            ):
                return None
            steps = Steps(root.parent, "wuthering", Wuthering.calibration_version)
            if all(steps.identify(load_image(folder, e)) == "wu_terminal" for e in pair):
                return {"label": "wu_terminal", "frames": [a["frame_id"], b["frame_id"]]}
            return None
        for e in report.get("external_reviews", []):
            if e.get("phase") != "B1.pass" or e.get("choice") != "control":
                continue
            cmd = e["command"]
            if cmd["op"] != "click_element" or not (
                15 <= cmd["x"] <= 60
                and 130 <= cmd["y"] <= 185
                or 30 <= cmd["x"] <= 120
                and 260 <= cmd["y"] <= 360
            ):
                return None
        a, b = [active_radio(for_image(load_image(folder, row))) for row in pair]
        if a and a == b and a["label"] == "radio_tasks":
            return a
    except (KeyError, ValueError, IndexError, TypeError, OSError):
        pass
    return None


def collect(port, before):
    """Collect task XP and free levels independently. Escalate only unknown receipts."""
    from apps.ext_control import unchanged
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController
    from visual_processing.demonstration import Trace

    owner = port.supervisor
    with (
        FrameCapture(port.profile, reference_1080=True, shared=bool(port.advisor), fps=4) as cam,
        InputController(port.profile, allow_elevation=True) as ctrl,
    ):
        view, frame, trace = port._observe(cam, scope="radio", controller=ctrl)
        inspect_only = (
            before.get("battle_pass") == "claimed"
            and before.get("pass_rewards") == "check_track"
            and before.get("collect_all") is False
        )
        if (
            view != before
            or view.get("label") != "radio_tasks"
            or not (inspect_only or view.get("collect_all"))
        ):
            raise NotSent("radio_changed")
        ack = "claim_pass_rewards" if inspect_only else "claim_battle_pass"
        rect = BUTTONS["open_track"] if inspect_only else BUTTONS["free_levels"]
        port._check(frame)
        sent = trace.send(
            ctrl,
            Command.for_frame(frame, "click_element", rect),
            "open_track" if inspect_only else ack,
        )
        sleep(1.2)
        trace = Trace(
            port.path("radio-review"), port.game, source="local", version=port.model.version
        )

        def sample():
            fresh = cam.read()
            port._check(fresh)
            if fresh.session_id != frame.session_id or fresh.captured_ns <= sent.completed_ns:
                raise Review("stale_radio")
            trace.record(fresh)
            return fresh

        local = ["open_track"] if inspect_only else []

        def drive(*, handoff):
            nonlocal frame, sent, trace
            for _ in range(len(BUTTONS) + 1):
                frame, b, intent = local_step(sample, before, local, trace)
                # On return from an unfamiliar popup the agent may already
                # have pressed a claim. Resume only at a verified boundary.
                if not intent or (handoff and intent not in ("open_track", "finish")):
                    return None
                if intent == "finish":
                    owner.confirm(frame, "RADIO_CLAIMED", "B1.pass")
                    trace.append("radio_verified", before=before, after=b)
                    return {
                        "ack": ack,
                        "view": dict(
                            b, game=port.game, battle_pass="claimed", pass_rewards="claimed"
                        ),
                    }
                port._check(frame)
                sent = trace.send(
                    ctrl, Command.for_frame(frame, "click_element", BUTTONS[intent]), intent
                )
                local.append(intent)
                handoff = False
                trace = Trace(
                    port.path("radio-review"), port.game, source="local", version=port.model.version
                )
                sleep(1)

        result = drive(handoff=False)
        if result:
            return result
        for step in range(8):
            frame = sample()
            window = owner.window("B1.pass")
            window.enable(ctrl if step < 7 else None, trace=trace)
            ok = window.ask(
                frame,
                "unknown",
                scene="PASS",
                expected={"RADIO_CLAIMED"},
                trace=trace,
                level="L3 / active radio",
                attempts=3,
                detail=(
                    f"已核实每日五档。电台任务页原{before['pass_level']}级、经验{before['pass_xp']}，"
                    f"任务{'已核实为完成' if inspect_only else '已点过一次一键领取'}，后续已发出{local}，勿重复。请核实任务状态，关闭领取或升级提示，"
                    "点左上首栏检查先约电台大众频道，领取已解锁可领的免费等级奖励并关闭获得页。"
                    "每次只执行一步，禁止等级购买、解锁、选择自选物品。保持电台页。"
                    "确认任务已领且免费等级已领完后在大众频道页 rejoin RADIO_CLAIMED，注明依据。"
                ),
            )
            answer = window.gate.result or {}
            if not ok:
                raise Review("radio_review_stopped")
            for _ in range(10):
                fresh = sample()
                if window.admit(fresh):
                    break
            else:
                raise Review("radio_control_unverified")
            if answer.get("choice") == "rejoin" and answer.get("scene") == "RADIO_CLAIMED":
                a = active_radio(for_image(fresh.pixels))
                last = sample()
                if (
                    a
                    and a == active_radio(for_image(last.pixels))
                    and a["label"] == "radio_track"
                    and not a["collect_all"]
                    and window.fresh(last)
                    and window.admit(last)
                    and unchanged(frame.pixels, last.pixels, {"op": "observe"})
                    and progress_verified(before, a)
                ):
                    owner.confirm(last, "RADIO_CLAIMED", "B1.pass")
                    trace.append("radio_verified", before=before, after=a)
                    return {
                        "ack": ack,
                        "view": dict(
                            a, game=port.game, battle_pass="claimed", pass_rewards="claimed"
                        ),
                    }
                raise Review("radio_result_unverified")
            sleep(1)
            if window.gate.delegation.completed and answer.get("choice") in (
                "control",
                "dismiss_blank",
            ):
                trace = Trace(
                    port.path("radio-review"), port.game, source="local", version=port.model.version
                )
                result = drive(handoff=True)
                if result:
                    return result
        raise Review("radio_review_limit")


def xp(view):
    return view["pass_level"] * 1000 + int(view["pass_xp"].split("/")[0])
