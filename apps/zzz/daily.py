"""ZZZ local non-combat route. Run via the capture interpreter."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from uuid import uuid4

from apps.menu_rewards import MenuRewards, review, rewards
from dataset_paths import DATASET
from ext_intf import (
    FrameCapture,
    LaunchError,
    Manager,
    WindowManager,
    load_profile,
    windows,
)
from ext_intf.control import InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view
from visual_processing import inspection
from visual_processing.demonstration import Trace
from visual_processing.games.zzz import Vision

from .agent import Policy
from .controller import reward_source
from .monitor import check_entries

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "models" / "zzz"
STATE = ROOT / "state" / "zzz"


def installed(profile):
    for line in (
        (profile.executable.parent / "config.ini").read_text(encoding="utf-8-sig").splitlines()
    ):
        key, _, value = line.partition("=")
        if key.strip() == "game_version":
            return value.strip()
    raise LaunchError("NO_VERSION", "无法确认绝区零版本。")


def save(report):
    STATE.mkdir(exist_ok=True, parents=True)
    # A standalone free daily must not reset the sweep's energy ledger.
    data = json.dumps(report, ensure_ascii=False, indent=2)
    for name in ("sweep", "latest") if "sweep_day" in report else ("latest",):
        path = STATE / (name + ".tmp")
        path.write_text(data, encoding="utf8")
        path.replace(STATE / (name + ".json"))


def run(profile, instance, model, agent, version, status, trace_root, *, check=None):
    import cv2

    cv2.setNumThreads(1)
    before = receipt = None
    stop_at = time.monotonic() + 420
    deadline = time.monotonic() + 100
    previous = None
    focused = False
    number = 0
    trace = None
    with (
        InputController(profile, allow_elevation=True) as ctrl,
        FrameCapture(profile, reference_1080=True, fps=5 if inspection.enabled() else 3) as camera,
    ):

        def guard():
            if check:
                check()
            if time.monotonic() >= stop_at:
                raise LaunchError("REWARD_TIMEOUT", "城募或签到超时")

        menu = MenuRewards(
            "zzz",
            version,
            status,
            camera.read,
            ctrl,
            lambda: save(status),
            guard,
            record=trace_root is not None,
        )
        while time.monotonic() < min(deadline, stop_at):
            guard()
            try:
                frame = camera.read()
            except LaunchError as exc:
                if exc.code not in {
                    "LAYOUT_CHANGED",
                    "DISPLAY_RECOVERING",
                    "WINDOW_MOVING",
                    "FRAME_TIMEOUT",
                }:
                    raise
                previous = None
                time.sleep(0.25)
                continue
            w = frame.window
            if (w.pid, w.hwnd, w.process_started) != (
                instance.pid,
                instance.hwnd,
                instance.process_started,
            ):
                raise LaunchError("INSTANCE_CHANGED", "绝区零实例已更换。")
            if (
                not model_view(frame)
                or w.window_mode != "fullscreen_like"
                or w.monitor != instance.monitor
            ):
                raise LaunchError("WRONG_DISPLAY", "绝区零目标屏或分辨率有变。")
            if not frame.input_ready:
                previous = None
                continue
            if receipt:
                validate_after(receipt, before, frame)
            if trace_root:
                if not trace:
                    trace = Trace(
                        trace_root / f"{number:02d}", "zzz", source="local", version=version
                    )
                trace.record(frame)
            reading = model.read(frame.pixels)
            status["last"] = reading.json()
            if trace:
                trace.append("prediction", frame_id=frame.frame_id, **reading.json())
            if menu.signin(frame, reading.scene):
                previous = None
                if menu.report["signin"] in ("claimed", "absent"):
                    deadline = time.monotonic() + 28
                continue
            action = agent.decide(reading)
            if not action:
                previous = None
                continue
            if not w.is_foreground:
                if focused:
                    raise LaunchError("NOT_FOREGROUND", "自动化运行期间失去焦点。")
                ctrl.request_foreground(frame, via_helper=True)
                focused = True
                previous = None
                continue
            if previous != (reading.scene, frame.frame_id - 1, w.display_key):
                previous = (reading.scene, frame.frame_id, w.display_key)
                continue
            if receipt:
                if trace:
                    trace.append("result", scene=reading.scene, frame_id=frame.frame_id)
                status["actions"][-1]["result"] = reading.scene
                receipt = before = None
                trace = None
                number += 1
            if action.operation == "finish":
                status.pop("pending", None)
                status["daily_verified"] = True
                status["activity_reward_source"] = reward_source(status["actions"])
                if menu.report["signin"] == "unchecked":
                    menu.report["signin"] = "unverified"
                    review(menu.report, "signin_not_observed")
                save(status)
                menu.city_fund(frame)
                return
            if number >= 38 or time.monotonic() >= min(deadline, stop_at):
                break
            if trace_root and not trace:
                trace = Trace(trace_root / f"{number:02d}", "zzz", source="local", version=version)
                trace.record(frame)
            command = action.bind(frame)
            if reading.scene == "DAILY_FULL":
                # A receipt or a reward animation alone cannot settle this claim.
                status["pending"] = {"intent": action.intent, "frame": frame.frame_id}
                save(status)
            receipt = (
                trace.send(ctrl, command, action.intent) if trace else ctrl.perform(frame, command)
            )
            before = frame
            status["actions"].append(
                {"scene": reading.scene, "intent": action.intent, "frame": frame.frame_id}
            )
            save(status)
            print(reading.scene, action.intent, flush=True)
            agent.advance(reading)
            previous = None
            deadline = time.monotonic() + (100 if action.intent in ("enter", "enter_world") else 28)
    raise LaunchError("UNVERIFIED", "未观察到已训练且允许的下一场景，已停下。")


def main():
    parser = argparse.ArgumentParser(description="绝区零 4K / 1080p 中文客户端无战斗日常")
    parser.add_argument("--execute", required=True, action="store_true")
    parser.add_argument("--trace", action="store_true", help="在本机保留动作周围的游戏画面")
    args = parser.parse_args()
    with windows.launch_lock("zzz.daily"):
        try:
            check_entries(STATE)
        except LaunchError as exc:
            print(
                json.dumps(
                    {"state": "STOPPED", "code": exc.code, "message": str(exc)}, ensure_ascii=False
                )
            )
            return 1
        status = {"game": "zzz", "run_id": uuid4().hex, "state": "STARTING", "actions": []}
        profile = load_profile("zzz")
        manager = Manager(profile)
        instance = None
        owned = False
        try:
            save(status)
            policy = json.loads((MODEL / "daily.json").read_text(encoding="utf8"))
            version = installed(profile)
            if version != policy["version"]:
                raise LaunchError("VERSION_CHANGED", "游戏已更新，需重新核对模型。")
            model = Vision.load(MODEL / "daily.npz", local_region=ROOT / ".local/zzz-region.npz")
            agent = Policy(policy["rules"])
            trace_root = DATASET / "zzz" / status["run_id"] if args.trace else None
            result = manager.launch()
            if result.get("pid") and result.get("hwnd"):
                instance = WindowManager(profile).get_info()
                owned = result["action"] == "launched" and (instance.pid, instance.hwnd) == (
                    result["pid"],
                    result["hwnd"],
                )
            if (
                result["state"] != "ON_TARGET"
                or instance is None
                or (instance.pid, instance.hwnd) != (result["pid"], result["hwnd"])
            ):
                raise LaunchError("WRONG_DISPLAY", "游戏没有就绪于目标屏。")
            status.update(state="ACTIVE", version=version)
            save(status)
            run(profile, instance, model, agent, version, status, trace_root)
            status.update(state="REVIEW" if rewards(status)["review"] else "COMPLETE")
        except Exception as exc:  # noqa: BLE001 - persist pending claims on driver failure
            if status.get("rewards", {}).get("pending"):
                review(status["rewards"], "pending_reward")
            status.update(
                state="STOPPED", code=getattr(exc, "code", type(exc).__name__), message=str(exc)
            )
        finally:
            if owned:
                try:
                    if manager.status()["state"] != "NOT_RUNNING":
                        current = WindowManager(profile).get_info()
                        if (
                            current.process_started != instance.process_started
                            or current.pid != instance.pid
                        ):
                            raise LaunchError("INSTANCE_CHANGED", "保留新实例。")
                        manager.close(expected_pid=instance.pid)
                    status["closed"] = manager.status()["state"] == "NOT_RUNNING"
                except Exception as exc:  # noqa: BLE001 - keep the original failure on cleanup
                    status.update(closed=False, cleanup_error=str(exc))
            save(status)
        print(json.dumps(status, ensure_ascii=False))
        return 0 if status["state"] == "COMPLETE" and status.get("closed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
