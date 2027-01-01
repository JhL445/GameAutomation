"""Opt-in, single-instance, no-claim practice. Does not join a running game."""

import argparse
import json
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import cv2
import psutil

from apps.silverpalace.practice import POINTS, Practice, label, observe
from dataset_paths import DATASET
from ext_intf import FrameCapture, load_profile, windows
from ext_intf.control import Command, InputController
from ext_intf.launch import LaunchError, Manager
from ext_intf.reflex import PreparedGesture
from visual_processing.demonstration import Trace
from visual_processing.games.silverpalace_hud import SilverVision

GAME = "silverpalace"
KEYS = {
    "guide": "field_guide",
    "gate": "field_interact",
    "walk": "field_walk",
    "approach": "field_walk",
    "tap_q": "field_burst",
    "right": "field_right",
    "left": "field_left",
    "sweep_left": "sp_sweep_left",
    "sweep_right": "sp_sweep_right",
    "trim_left": "sp_trim_left",
    "trim_right": "sp_trim_right",
    "step": "sp_step",
    "backstep": "sp_backstep",
    "advance": "field_walk",
}
PULSES = {"hold_e": "sp_heat", "hold_left": "sp_heavy", "tap_left": "sp_normals"}


def open_launcher(p, log):
    lp = replace(
        p,
        game="silverpalace_launcher",
        executable=p.launcher.parent / "1.2.8.2345" / "SilverPalaceLauncherGlobal.exe",
        window_class="Qt693QWindowOwnDCIcon",
    )
    if not lp.executable.is_file():
        raise LaunchError("LAUNCHER_CHANGED", "launcher version not calibrated")
    if Manager(lp).status()["state"] != "ON_TARGET":
        windows.start(p.launcher, [])
        time.sleep(3)
    with InputController(lp, allow_elevation=True) as ctrl:
        for i in range(9):
            if windows.find_pid(p.executable):
                return
            if Manager(lp).status()["state"] != "ON_TARGET":
                time.sleep(0.6)
                continue
            # The launcher sometimes stops presenting when its art is static.
            with FrameCapture(lp) as camera:
                f = camera.read()
                if f.window.client_size != (2268, 1288):
                    raise LaunchError("LAUNCHER_CHANGED", "unverified layout")
                if not f.window.is_foreground:
                    if i > 1:
                        raise LaunchError("NOT_FOREGROUND", "launcher inactive")
                    ctrl.request_foreground(f, via_helper=True)
                    continue
                start = label(f.pixels, (1880, 995, 2070, 1075))
                if start == "开始游戏" and f.input_ready:
                    if windows.find_pid(p.executable):
                        return
                    log.append("launcher", action="start", pid=f.window.pid)
                    ctrl.click(f, 1955, 1032)
                    return
            time.sleep(0.5)
    raise LaunchError("NO_START_BUTTON", "no verified launcher start")


class Trial:
    controller_type = InputController
    points = POINTS
    keys = KEYS
    duration = 230

    def perceive(self, frame):
        return observe(self.vp, frame.pixels, self.la.phase)

    def review_before(self, frame, scene, facts):
        return False

    def check_stop(self):
        if (self.trace.directory / "stop").exists():
            raise LaunchError("CANCELLED", "收到停止请求")

    def __init__(self, root, trace, *, menus_only=False, stage="wolf", advisor=None):
        self.advisor = advisor
        self.team = None
        self.target_frame = None
        self.blocked = 0
        self.vp = SilverVision(root / "silverpalace-v1.npz")
        self.la = Practice(
            json.loads((root / "routine.json").read_text(encoding="utf8")),
            menus_only=menus_only,
            stage=stage,
        )
        self.trace = trace
        self.expired = 0
        self.saved = 0
        self.sample = None
        self.last_scene = None
        self.active = False
        self.owner = None
        self.latest = None
        self.n = 0

    def read(self, *, hot=False):
        frame = self.camera.read()
        w = frame.window
        if self.owner != (w.pid, w.process_started):
            raise LaunchError("INSTANCE_CHANGED", "changed game process")
        if not frame.input_ready or not w.is_foreground:
            raise LaunchError("NOT_FOREGROUND", "game display or focus changed")
        self.check_stop()
        s, f, _objects = self.perceive(frame)
        t = frame.captured_ns / 1e9
        self.n += 1
        self.latest = (frame, s, f)
        important = s != self.last_scene or t - self.saved > (
            0.34 if self.la.phase in ("battle", "seek") else 3
        )
        if important and not hot:
            self.retain()
        self.last_scene = s
        return frame, s, f

    def retain(self):
        if not self.latest:
            return
        frame, s, f = self.latest
        if frame.captured_ns / 1e9 <= self.saved:
            return
        self.trace.record(frame)
        self.trace.append("scene", frame_id=frame.frame_id, phase=self.la.phase, scene=s, facts=f)
        self.saved = frame.captured_ns / 1e9

    def combat(self, frame, name):
        op = PULSES[name]
        gesture = PreparedGesture(self.ctrl, frame, op)
        pressed = False
        elapsed = 0.0
        self.sample = None
        try:
            while not gesture.ready:
                time.sleep(0.008)
            fresh, s, f = self.read(hot=True)
            if (
                s != "FIGHT"
                or f.get("kit") != "heat_swords"
                or (name == "hold_e" and (f.get("ultimate") or f["heat"] < 0.65))
                or (name == "hold_left" and not f["heavy"])
            ):
                self.la.combo.release()
                return "cancelled_before_press"
            first = True

            def sustain():
                nonlocal first
                if first:
                    first = False
                    return True
                cur, scene, data = self.read(hot=True)
                if self.sample is None and cur.captured_ns - fresh.captured_ns > 850_000_000:
                    self.sample = self.latest
                if scene != "FIGHT" or data.get("kit") != "heat_swords":
                    return False
                if name == "hold_e":
                    return not data["ultimate"] and data["heat"] > 0.12 and not data["heavy"]
                if name == "hold_left":
                    return data["ultimate"] == f["ultimate"]
                return not data["heavy"] and (data["ultimate"] or data["heat"] < 0.92)

            gesture.perform(fresh, Command.for_frame(fresh, op), sustain=sustain)
            self.expired = 0
            pressed = bool(gesture.sent_ns)
            elapsed = (time.perf_counter_ns() - gesture.sent_ns) / 1e9 if pressed else 0
            return {
                "pressed": pressed,
                "taps": gesture.tap_count,
                "seconds": round(elapsed, 3),
            }
        except LaunchError as e:
            if e.code != "STALE_FRAME" or not gesture.unpressed or self.expired >= 3:
                raise
            self.expired += 1
            return "expired_unpressed_reobserve"
        finally:
            gesture.close()
            if self.sample:
                latest = self.latest
                self.latest = self.sample
                self.retain()
                self.latest = latest
            self.retain()
            if name in ("hold_e", "hold_left"):
                # The helper released on the final pulse. Reconcile that release with the FSM.
                if (
                    name == "hold_e"
                    and self.la.combo.hold == "e"
                    and pressed
                    and elapsed >= 1
                    and (self.latest[2].get("heat", 1) < 0.55 or self.latest[2].get("heavy"))
                ):
                    self.la.combo.casts += 1
                    self.la.combo.refilled = False
                    self.la.combo.phase = "build"
                self.la.combo.release()

    def run(self, p, owner):
        self.owner = owner
        start = time.monotonic()
        with (
            self.controller_type(p, allow_elevation=True) as ctrl,
            FrameCapture(p, fps=24, realtime=True, reference_1080=True) as camera,
        ):
            self.ctrl, self.camera = ctrl, camera
            focused = False
            try:
                while time.monotonic() - start < self.duration:
                    self.check_stop()
                    if not self.active:
                        try:
                            probe = camera.read()
                        except LaunchError as e:
                            if (
                                e.code
                                in {
                                    "WINDOW_MOVING",
                                    "FRAME_TIMEOUT",
                                    "DISPLAY_RECOVERING",
                                    "UNSUPPORTED_LAYOUT",
                                }
                                and time.monotonic() - start < 35
                            ):
                                time.sleep(0.3)
                                continue
                            raise
                        if (probe.window.pid, probe.window.process_started) != owner:
                            raise LaunchError("INSTANCE_CHANGED", "changed window")
                        if not probe.input_ready:
                            continue
                        if not probe.window.is_foreground and not focused:
                            ctrl.request_foreground(probe, via_helper=True)
                            focused = True
                            continue
                        self.active = True
                    frame, s, f = self.read()
                    t = frame.captured_ns / 1e9
                    if self.review_before(frame, s, f):
                        continue
                    before = self.la.phase
                    since = self.la.since
                    if self.advisor:
                        if before == "login" and s in ("WORLD", "SEEK", "PICKUP"):
                            self.team = frame
                        if before == "list" and s == "TRIALS" and not f.get("gear"):
                            self.target_frame = frame
                        if (
                            before == "seek"
                            and s == "SEEK"
                            and self.la.stable >= 2
                            and not self.la.recovered
                            and self.la.slow_turns >= 3
                            and 90 < abs(f["marker_x"] - 960) <= self.la.coarse_at
                        ):
                            from apps.silverpalace.delegation import PATCH, consult

                            self.retain()
                            choice = consult(
                                self.advisor,
                                self.trace,
                                frame,
                                "seek",
                                PATCH,
                                {
                                    "marker": f,
                                    "attempts": self.la.seek_actions,
                                    "instruction": "连续微调三次仍未对准。learn_branch 允许把粗调阈值由115降至90像素。resume_seek 只继续复核，均禁止交互。",
                                },
                            )
                            if not self.la.handoff(time.perf_counter(), choice, f):
                                return "recovery_deferred"
                            self.trace.append("handoff", phase="seek", patch=self.la.patch)
                            continue
                    action = self.la.decide(t, s, f)
                    if before != self.la.phase:
                        self.trace.append(
                            "transition",
                            from_state=before,
                            to=self.la.phase,
                            scene=s,
                            frame_id=frame.frame_id,
                        )
                    if action:
                        self.retain()
                        self.trace.append(
                            "decision",
                            action=action.name,
                            reason=action.reason,
                            phase=self.la.phase,
                            scene=s,
                            frame_id=frame.frame_id,
                        )
                        if action.name == "plan":
                            from apps.silverpalace.delegation import plan

                            if not self.advisor:
                                return "missing_advisor"
                            selection = plan(
                                self.advisor,
                                self.trace,
                                frame,
                                f,
                                self.team,
                                self.target_frame,
                            )
                            if not self.la.handoff(time.perf_counter(), selection, f):
                                return "plan_deferred"
                            self.trace.append(
                                "handoff",
                                phase="list",
                                stage=self.la.stage,
                                target=self.la.target,
                            )
                            continue
                        if action.name == "stop":
                            return action.reason
                        if action.name in self.points:
                            try:
                                ctrl.reviewed_click(frame, *self.points[action.name])
                            except LaunchError as error:
                                # Gesture 16 is reported before button-down only. Re-evaluate
                                # on fresh evidence, never retry an uncertain or sent click.
                                if (
                                    error.code != "POINT_BLOCKED"
                                    or self.la.entered
                                    or self.blocked >= 2
                                ):
                                    raise
                                self.blocked += 1
                                self.la.change(t, before)
                                self.la.since = since
                                self.la.counts[action.name] -= 1
                                self.la.until = t + 1.5
                                self.trace.append(
                                    "outcome",
                                    action=action.name,
                                    outcome="blocked_before_press",
                                    restored=before,
                                )
                                continue
                            outcome = "sent"
                        elif action.name in self.keys:
                            sent = ctrl.perform(
                                frame, Command.for_frame(frame, self.keys[action.name])
                            )
                            if (
                                sent.state != "SENT"
                                or sent.session_id != frame.session_id
                                or sent.frame_id != frame.frame_id
                            ):
                                raise LaunchError("UNVERIFIED", "动作与当前帧未核对")
                            self.la.motion_sent(action.name, sent.completed_ns / 1e9)
                            outcome = "sent"
                        else:
                            outcome = self.combat(frame, action.name)
                        self.trace.append("outcome", action=action.name, outcome=outcome)
                    if self.la.phase not in ("seek", "battle", "loading"):
                        time.sleep(0.15)
                return "time_limit"
            finally:
                self.retain()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--no-claim", action="store_true", required=True)
    parser.add_argument("--menus-only", action="store_true")
    parser.add_argument("--stage", choices=("wolf", "inspector", "riot", "agent"), default="wolf")
    args = parser.parse_args()
    if args.menus_only and args.stage != "wolf":
        parser.error("Menu verification cannot include stage selection")
    advisor = None
    if args.stage == "agent":
        from apps.claude_control import ClaudeControl

        advisor = ClaudeControl.silver_practice()
    cv2.setNumThreads(1)
    p = load_profile(GAME)
    manager = Manager(p)
    if manager.status()["state"] != "NOT_RUNNING":
        raise LaunchError("PREEXISTING_GAME", "practice requires a new instance")
    log = Trace(
        DATASET / GAME / "practice" / datetime.now().strftime("%Y%m%d-%H%M%S-%f"),
        GAME,
        source="no_claim",
    )
    trial = Trial(args.model, log, menus_only=args.menus_only, stage=args.stage, advisor=advisor)
    return run_owned(trial, p, manager, log)


def run_owned(trial, p, manager, log):
    owner = None
    result = "not_started"
    with windows.launch_lock(GAME):
        try:
            open_launcher(p, log)
            deadline = time.monotonic() + 115
            while time.monotonic() < deadline:
                pid = windows.find_pid(p.executable)
                if pid:
                    owner = pid, psutil.Process(pid).create_time()
                    log.append("owner", pid=pid, created=owner[1], path=str(p.executable))
                    break
                time.sleep(0.5)
            if not owner:
                raise LaunchError("NO_CLIENT", "launcher did not start game")
            info = manager.attach()
            if info["state"] != "ON_TARGET" or info["pid"] != pid:
                raise LaunchError("WINDOW_NOT_READY", str(info["state"]))
            result = trial.run(p, owner)
        except Exception as error:
            result = getattr(error, "code", type(error).__name__)
            log.append("error", error=result, message=str(error))
            raise
        finally:
            if owner:
                current = windows.find_pid(p.executable)
                if current == owner[0] and psutil.Process(current).create_time() == owner[1]:
                    manager.close(expected_pid=current)
            report = {
                "result": result,
                "game": manager.status()["state"],
                "phase": trial.la.phase,
                "stage": trial.la.stage,
                "new_combat": trial.la.battled,
                "verified_prompt": trial.la.verified_prompt,
                "before": trial.la.before,
                "steps": trial.la.footprints,
                "tiers": trial.la.tiers,
                "menus_only": trial.la.menus_only,
                "markers": trial.la.markers,
                "frames": trial.n,
                "retained": log.count,
                "folder": log.directory.name,
            }
            if hasattr(trial, "summary"):
                report.update(trial.summary())
            log.append("finish", **report)
            print(json.dumps(report, ensure_ascii=False))
    return result


if __name__ == "__main__":
    main()
