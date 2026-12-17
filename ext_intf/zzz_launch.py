"""Steam ZZZ companion launcher. Only the verified start button can be pressed."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import time

from .launch import LaunchError, Profile
from .window_manager import WindowManager


def launcher_profile(p: Profile):
    return replace(
        p,
        game="zzz_launcher",
        executable=p.executable.parents[2] / "HYP.exe",
        window_class="Qt51517QWindowIcon",
    )


def manage(p, pid, action):
    from .control import InputController

    info = WindowManager(p).get_info()
    if info.pid != pid:
        raise LaunchError("INSTANCE_CHANGED", "游戏实例已更换。")
    with InputController(p, allow_elevation=True) as control:
        control.manage_window(info, action)


def start_button(frame, ocr):
    from visual_processing import Region

    small = frame.window.client_size == (1280, 720)
    if not small and frame.window.client_size != (2240, 1260):
        return False
    region = Region(frame, (1020, 614, 1130, 657) if small else (1790, 1075, 1975, 1150))
    lines = asyncio.run(ocr.read(region, scale=2, threshold=120 if small else 100, dilate=small))
    return "".join("".join(line.text.split()) for line in lines) == "开始游戏"


def start_hyp(p, cancel=None):
    from . import windows
    from .control import InputController
    from .frame_capture import FrameCapture
    from visual_processing import WindowsOCR

    hyp = launcher_profile(p)
    ocr = WindowsOCR()
    with InputController(hyp, allow_elevation=True) as ctrl, FrameCapture(hyp, fps=3) as camera:
        previous = owner = None
        focused = False
        blocked = 0
        for _ in range(18):
            if (cancel and cancel.is_set()) or windows.find_pid(p.executable) is not None:
                return
            frame = camera.read()
            w = frame.window
            identity = (w.pid, w.hwnd, w.process_started, w.display_key)
            if owner is None:
                owner = identity
            if owner != identity:
                raise LaunchError("INSTANCE_CHANGED", "启动器窗口已变化。")
            if not frame.input_ready or not start_button(frame, ocr):
                previous = None
                continue
            if not w.is_foreground:
                if focused or (cancel and cancel.is_set()):
                    raise LaunchError("NOT_FOREGROUND", "启动器失去焦点。")
                ctrl.request_foreground(frame, via_helper=True)
                focused = True
                previous = None
                continue
            if previous != (frame.frame_id - 1, w.client_rect):
                previous = (frame.frame_id, w.client_rect)
                continue
            if (cancel and cancel.is_set()) or windows.find_pid(p.executable) is not None:
                return
            try:
                ctrl.click(frame, *((1060, 634) if w.client_size == (1280, 720) else (1850, 1108)))
                return
            except LaunchError as exc:
                # Only POINT_BLOCKED proves the native helper stopped before button-down.
                # A sent or uncertain click must never be submitted again.
                if exc.code == "FOCUS_LOST_AFTER_SEND":
                    return
                if exc.code != "POINT_BLOCKED":
                    raise
                blocked += 1
                if blocked >= 3:
                    raise
                previous = None
        raise LaunchError("LAUNCHER_PENDING", "未确认绝区零「开始游戏」，请检查更新或弹窗。")


def advance(p, cancel):
    """GUI may use the lightweight Python env. Load WGC/OCR only in capture env."""
    root = Path(__file__).resolve().parents[1]
    python = root / ".venv-capture/Scripts/python.exe"
    if not python.exists() or Path(sys.executable).resolve() == python.resolve():
        return start_hyp(p, cancel)
    with subprocess.Popen(
        [str(python), "-B", "-m", "ext_intf.zzz_launch", str(p.executable)],
        cwd=root,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        deadline = time.monotonic() + 18
        while child.poll() is None:
            if (cancel and cancel.is_set()) or time.monotonic() >= deadline:
                child.terminate()
                child.wait()
                if cancel and cancel.is_set():
                    return
                raise LaunchError("LAUNCHER_PENDING", "等待绝区零启动器超时。")
            time.sleep(0.1)
        if child.returncode != 0:
            raise LaunchError("LAUNCHER_PENDING", "未能确认绝区零启动器按钮，请检查登录和更新。")


if __name__ == "__main__":
    from .launch import load_profile

    profile = load_profile("zzz")
    if profile.executable != Path(sys.argv[1]):
        raise LaunchError("INSTANCE_CHANGED", "启动配置已改变。")
    start_hyp(profile)
