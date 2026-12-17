"""Steam publisher window. Only the reviewed foreground Start button is actionable."""

import asyncio
from dataclasses import replace

from .launch import LaunchError


def launcher_profile(profile):
    return replace(
        profile,
        game="wuthering_launcher",
        executable=profile.executable.parents[4] / "3.1.0.1" / "launcher_main.exe",
        window_class="*",
    )


def advance(profile, cancel=None):
    from visual_processing import Region, WindowsOCR

    from . import windows
    from .control import InputController
    from .frame_capture import FrameCapture

    launcher = launcher_profile(profile)
    previous = None
    ocr = WindowsOCR()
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
                or not w.is_foreground
                or w.client_size != (2289, 1372)
                or not w.window_class.startswith("HwndWrapper[launcher_main;;")
            ):
                previous = None
                continue
            lines = asyncio.run(ocr.read(Region(f, (1790, 1160, 2150, 1274)), scale=2))
            if "".join("".join(x.text.split()) for x in lines) not in {
                "开始游戏",
                "启动游戏",
                "进入游戏",
            }:
                previous = None
                continue
            if previous == (w.hwnd, f.frame_id - 1):
                if not (cancel and cancel.is_set()) and not windows.find_pid(profile.executable):
                    ctrl.click(f, 1970, 1217)
                return
            previous = w.hwnd, f.frame_id
    raise LaunchError("LAUNCHER_PENDING", "未核实鸣潮启动器的开始游戏按钮")
