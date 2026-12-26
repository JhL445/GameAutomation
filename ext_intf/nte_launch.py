"""Chinese NTE publisher launcher. Never click through a Qt overlay."""

import asyncio
import time
from dataclasses import replace

from version_manager.nte import launcher_action

from .launch import LaunchError


def launcher_profile(profile):
    return replace(
        profile,
        game="nte_launcher",
        executable=profile.launcher.parent / "NTELauncher" / "NTEGame.exe",
        window_class="Qt51517QWindowOwnDC",
    )


def button_label(frame, ocr):
    from visual_processing import Region

    width, height = frame.window.client_size
    if (width, height) not in ((2240, 1260), (1280, 720)):
        return ""
    rect = tuple(round(v * width / 2240) for v in (1900, 1082, 2072, 1148))
    lines = asyncio.run(ocr.read(Region(frame, rect), scale=2, threshold=120))
    return "".join("".join(line.text.split()) for line in lines)


def start_button(frame, ocr):
    return button_label(frame, ocr) == "开始游戏"


def advance(profile, cancel=None, *, update_only=False, notify=None, review=None):
    from visual_processing import WindowsOCR

    from . import windows
    from .control import InputController
    from .frame_capture import FrameCapture

    p = launcher_profile(profile)
    ocr = WindowsOCR()
    with (
        InputController(p, allow_elevation=True) as ctrl,
        FrameCapture(p, fps=3) as camera,
    ):
        previous = None
        focus_requested = False
        updating = reviewed = False
        deadline = time.monotonic() + 15
        while True:
            f = camera.read()
            if (cancel and cancel.is_set()) or windows.find_pid(profile.executable):
                return
            popup = windows.find_window(f.window.pid, "Qt51517QWindowToolSaveBitsOwnDC")
            label = button_label(f, ocr) if f.input_ready and not popup else ""
            action = launcher_action(label, updating=updating, update_only=update_only)
            if popup and updating:
                deadline = min(deadline, time.monotonic() + 8)
            if time.monotonic() >= deadline:
                if (
                    not reviewed
                    and review
                    and f.input_ready
                    and review(f, "POPUP" if popup else "UPDATING" if updating else "UNKNOWN")
                ):
                    reviewed = True
                    deadline = time.monotonic() + (600 if updating else 45)
                    previous = None
                    continue
                raise LaunchError("LAUNCHER_PENDING", "异环启动器未就绪")
            if action == "wait":
                # The Qt window can precede the actual button by several seconds.
                previous = None
                continue
            if not f.window.is_foreground:
                if not focus_requested:
                    ctrl.request_foreground(f, via_helper=True)
                    focus_requested = True
                previous = None
                continue
            if (
                previous
                and action == previous[0]
                and f.frame_id == previous[1].frame_id + 1
                and f.window.hwnd == previous[1].window.hwnd
            ):
                w, h = f.window.client_size
                if cancel and cancel.is_set():
                    return
                try:
                    ctrl.click(f, round(0.885 * w), round(0.883 * h))
                except LaunchError as e:
                    if e.code != "FOCUS_LOST_AFTER_SEND":
                        raise
                if action == "start" or update_only:
                    return
                updating = True
                reviewed = focus_requested = False
                if notify:
                    notify("UPDATING")
                deadline = time.monotonic() + 600
                previous = None
                continue
            previous = (action, f)
