"""User-authorized pause only. A trial block never proves payment or progress."""

import json
import re
import time
from uuid import uuid4

from ext_intf import windows, FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from visual_processing.demonstration import Trace
from .trial_lock import denied_before_entry


def loss_warning(text):
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"(?:不会|不影响|不会造成|不会导致)(?:丢失|重置|清空|损失)", "", text)
    return bool(
        re.search(
            r"放弃任务|重置任务|退出游戏|重新开始|从头开始|无法恢复|"
            r"(?:进度|剧情|任务).{0,14}(?:清空|重置|丢失|损失|不保留|不保存|回退)|"
            r"(?:丢失|重置|清空|放弃|无法保存|无法保留|不保留|不保存).{0,10}进度",
            text,
        )
    )


def scene(model, image):
    from visual_processing.games.wuthering_tacet import formation

    slots = model.party(image)
    if slots and formation(model, image, slots):
        return "TEAM"
    if model.match(image, "WORLD", 0.82):
        return "WORLD"
    return "UNKNOWN"


def local_step(step, view, text):
    if step == 0 and (
        view == "TEAM"
        or (
            view == "UNKNOWN" and all(word in text for word in ("终端", "索拉指南", "编队", "商城"))
        )
    ):
        return "escape"
    return None


def navigate(port, out, sup, guard, detail):
    from apps.recheck_calendar import lines_on

    deadline = time.monotonic() + 300
    profile, model = port.profile, port.model
    with (
        FrameCapture(profile, reference_1080=True, shared=True, fps=3) as cam,
        InputController(profile, allow_elevation=True) as ctrl,
    ):

        def read(focus=False):
            guard()
            if time.monotonic() > deadline:
                raise LaunchError("TRIAL_TIMEOUT", "剧情暂离未核实")
            f = cam.read()
            w = f.window
            if not (
                f.origin == "WGC"
                and w.game == "wuthering"
                and not w.is_minimized
                and (w.pid, w.hwnd, w.process_started) == port.owner
                and w.window_mode == "fullscreen_like"
                and target_matches(w, profile.monitor)
                and model_view(f)
            ):
                raise LaunchError("INSTANCE_CHANGED", "剧情暂离窗口变化")
            if focus and not w.is_foreground:
                ctrl.request_foreground(f, via_helper=True)
                time.sleep(0.6)
                return read()
            if not w.is_foreground or not f.input_ready:
                raise LaunchError("UNSAFE_WINDOW", "暂离期间失焦")
            return f

        invalid = 0
        for step in range(15):
            trace = Trace(out / f"{step:02}", profile.game, source="local", version=model.version)
            a = read(step == 0)
            for _ in range(10):
                b = read()
                view = scene(model, b.pixels)
                if (
                    b.frame_id == a.frame_id + 1
                    and 0 < b.captured_ns - a.captured_ns < 1_000_000_000
                    and view == scene(model, a.pixels)
                ):
                    break
                a = b
            else:
                raise LaunchError("TRIAL_UNSTABLE", "暂离画面不稳定")
            for f in (a, b):
                trace.record(f)
            detail.update(step=step, view=view, frame=b.frame_id)
            sup.changed()
            op = None
            if step == 0 and view in ("TEAM", "UNKNOWN"):

                def local(frame):
                    words = "".join("".join(line.text.split()) for line in lines_on(frame.pixels))
                    return local_step(step, view, words)

                op = local(a)
                if op and local(b) != op:
                    op = None
            if op:
                fresh = read()
                if scene(model, fresh.pixels) != view or local(fresh) != op:
                    continue
                last = read()
                if scene(model, last.pixels) != view:
                    continue
                trace.record(last)
                receipt = trace.send(ctrl, Command.for_frame(last, op), "trial_navigation")
                after = read()
                validate_after(receipt, last, after)
                trace.record(after)
                sup.record("C2.start", view, op)
                time.sleep(1)
                continue
            window = sup.window("C2.start")
            window.enable(ctrl, trace=trace)
            if not window.ask(
                b,
                "unknown",
                scene=view,
                expected={"PARTY_RESTORED"},
                attempts=3,
                issues=("trial_pause",),
                level="L3",
                trace=trace,
                detail={"step": step, "goal": "只暂离剧情，保留进度，恢复常规队伍"},
            ):
                if (window.gate.result or {}).get("unavailable") and invalid < 2:
                    invalid += 1
                    time.sleep(1)
                    continue
                window.unresolved()
                raise LaunchError("TRIAL_LOCKED", "未核实可保留剧情的暂离方式")
            decision = window.gate.result
            choice = decision["choice"]
            if choice == "rejoin" and decision.get("scene") == "PARTY_RESTORED" and view == "WORLD":
                c, d = read(), read()
                for f in (c, d):
                    trace.record(f)
                if (
                    d.frame_id == c.frame_id + 1
                    and 0 < d.captured_ns - c.captured_ns < 1_000_000_000
                    and all(scene(model, f.pixels) == "WORLD" for f in (c, d))
                    and all(model.slot(f.pixels) or model.party(f.pixels, hud=True) for f in (c, d))
                ):
                    sup.confirm(d, "PARTY_RESTORED", "C2.start")
                    return
                raise LaunchError("TRIAL_PARTY", "未核实普通队伍")
            if choice == "control":
                cmd = decision["command"]
                if cmd["op"] not in ("click_element", "escape", "field_map"):
                    raise LaunchError("TRIAL_COMMAND", "超出暂离范围")
                if cmd["op"] == "click_element":
                    if view == "WORLD":
                        raise LaunchError("TRIAL_COMMAND", "禁止在剧情大世界直接点击")
                    for frame in (a, b):
                        if loss_warning("".join(line.text for line in lines_on(frame.pixels))):
                            raise LaunchError("TRIAL_PROGRESS", "发现剧情进度风险，保留原画面")
                for _ in range(8):
                    after = read()
                    if window.admit(after):
                        trace.record(after)
                        break
                else:
                    raise LaunchError("TRIAL_RECEIPT", "暂离动作没有后续帧")
                sup.record("C2.start", view, window.gate.delegation.audit.get("operation"))
            else:
                sup.record("C2.start", view, choice)
            time.sleep(3 if choice == "wait" else 1)
    raise LaunchError("TRIAL_LOCKED", "暂离未核实，不重试进本")


def pause_trial(log, report, root, owner, day, check, cancel, update, offset):
    from apps.field_live import LivePort
    from apps.recovery import Supervisor
    from apps.terra import live_advisor
    from scripts.field_daily import game_day

    def guard():
        check()
        if game_day(offset) != day:
            raise LaunchError("DAY_CHANGED", "跨日停止剧情暂离")

    with windows.launch_lock("wuthering"):
        guard()
        if (
            report.get("day") != day
            or report.get("account") != log.account
            or report.get("launch_owner") != list(owner)
            or report.get("run_id") != next(reversed(log.log))
            or report.get("node") != "team"
            or not denied_before_entry(report, report["run_id"], day, root)
            or json.loads(log.file.read_text(encoding="utf8")) != log.log
        ):
            raise LaunchError("UNVERIFIED", "未核实原窗口和试用拒绝记录")
        log.run_id = report["run_id"]
        out = root / log.run_id / "trial-recovery" / uuid4().hex
        port = LivePort("wuthering", out, guard, farm=True)
        if port.owner != owner:
            raise LaunchError("INSTANCE_CHANGED", "剧情试用窗口已更换")
        sup = Supervisor(
            "wuthering",
            live_advisor("wuthering", claude=True, cancel=cancel),
            owned=False,
            check=guard,
            context=dict(
                mode="trial_pause",
                day=day,
                intent="试用角色不能进本，只查可保留进度的暂离剧情方式，恢复普通队伍。",
            ),
        )
        out.mkdir(parents=True)
        detail = dict(status="checking", trace=out.name)
        report.setdefault("trial_recovery", []).append(detail)

        def save():
            sup.archive(detail)
            log.save(report)

        sup.on_change = save
        save()
        update("原窗口未进本，核查保留剧情进度的暂离及普通编队")
        try:
            navigate(port, out, sup, guard, detail)
            guard()
            report["events"][-1].update(denied_before_entry=True, no_payment=True)
            report.update(pending=None, stop="trial_suspended", disposition="resume")
            detail.update(status="party_restored")
        except Exception as exc:
            detail.update(status="hold", error=getattr(exc, "code", type(exc).__name__))
            raise
        finally:
            sup.finish()
            save()
