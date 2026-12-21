"""Steam publisher window. Only the reviewed foreground Start button is actionable."""

import asyncio
from dataclasses import replace

from .launch import LaunchError


def launcher_profile(profile):
    # Keep the reviewed versions in sync with InputOnce.cs. Never select an
    # arbitrary launcher found in another Steam installation or version.
    root = profile.executable.parents[4]
    current = root / "3.2.0.2" / "launcher_main.exe"
    legacy = root / "3.1.0.1" / "launcher_main.exe"
    return replace(
        profile,
        game="wuthering_launcher",
        executable=current if current.is_file() else legacy,
        window_class="*",
    )


def start_button(frame, model, fallback):
    from visual_processing import Region

    region = Region(frame, (1790, 1160, 2150, 1274))
    if model is not None:
        result = model.recognize(region.pixels, compact=True)
        if result.score is None or result.score < 0.95:
            return False
        label = result.text
    else:
        lines = asyncio.run(fallback.read(region, scale=2))
        label = "".join(line.text for line in lines)
    return "".join(label.split()) in {"开始游戏", "启动游戏", "进入游戏"}


def advance(profile, cancel=None):
    from visual_processing import WindowsOCR
    from visual_processing.l3_ocr import recognizer

    from . import windows
    from .control import InputController
    from .frame_capture import FrameCapture

    launcher = launcher_profile(profile)
    previous = None
    focused = False
    model = recognizer()
    fallback = WindowsOCR() if model is None else None
    with (
        FrameCapture(launcher, fps=3) as camera,
        InputController(launcher, allow_elevation=True) as ctrl,
    ):
        for _ in range(30):
            if (cancel and cancel.is_set()) or windows.find_pid(profile.executable):
                return
            f = camera.read()
            w = f.window
            if (
                not f.input_ready
                or w.client_size != (2289, 1372)
                or not w.window_class.startswith("HwndWrapper[launcher_main;;")
            ):
                previous = None
                continue
            if not start_button(f, model, fallback):
                previous = None
                continue
            if not w.is_foreground:
                if focused or (cancel and cancel.is_set()):
                    raise LaunchError("NOT_FOREGROUND", "鸣潮启动器失去焦点。")
                ctrl.request_foreground(f)
                focused = True
                previous = None
                continue
            if previous == (w.hwnd, f.frame_id - 1):
                if not (cancel and cancel.is_set()) and not windows.find_pid(profile.executable):
                    ctrl.click(f, 1970, 1217)
                return
            previous = w.hwnd, f.frame_id
    raise LaunchError("LAUNCHER_PENDING", "未核实鸣潮启动器的开始游戏按钮")
