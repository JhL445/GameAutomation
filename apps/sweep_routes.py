"""Reviewed transitions between the launch, daily and farming entry points."""

from __future__ import annotations

from ext_intf.reference import model_view, target_matches
import time

from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.games.field import SampleTemplates as Templates
from visual_processing.inspection import emit, enabled

# All rectangles refer to 960x540; buttons use client pixels at 1920x1080.
LOGIN = {
    "genshin": ("b03", (449, 500, 512, 520), (898, 17, 935, 53), (896, 414, 930, 464)),
    "wuthering": (
        "b06",
        (444, 499, 516, 518),
        (389, 398, 571, 431),
        (890, 194, 930, 246),
    ),
}
MOVES = {
    "genshin": (960, 1022),
    "wuthering": (960, 1012),
    "monthly_card": (960, 958),
    "monthly_received": (960, 956),
    "DONE": (1168, 180),
    "TRAINING": (306, 488),
    "MATERIAL": (1472, 478),
    "RANDOM_3": (550, 1026),
    "FIXED_4": (550, 1030),
}
TRAINING = {
    "DONE": ("b04", (453, 69, 535, 107), (552, 66, 616, 107), (330, 123, 819, 167)),
    "TRAINING": (
        "b05",
        (549, 66, 620, 108),
        (113, 162, 260, 218),
        (126, 223, 237, 262),
    ),
    "MATERIAL": (
        "b06",
        (85, 219, 213, 275),
        (262, 177, 354, 213),
        (670, 222, 797, 251),
    ),
}


PRESETS = {
    "RANDOM_3": (
        "b11",
        (242, 23, 315, 54),
        (46, 366, 179, 405),
        (65, 89, 172, 287),
        (245, 89, 353, 287),
        (410, 89, 514, 287),
        (615, 185, 680, 240),
        (774, 185, 836, 240),
        (235, 498, 313, 531),
    ),
    "FIXED_4": (
        "b70",
        (46, 366, 179, 405),
        (65, 89, 172, 287),
        (245, 89, 353, 287),
        (410, 89, 514, 287),
        (589, 100, 689, 280),
        (762, 101, 857, 287),
        (235, 498, 313, 531),
    ),
}


def travel(profile, owner, identify, route, check, *, timeout=120, toggled=None):
    """Never click through a transition, or click the same step twice."""
    game = profile.game
    seen = set()
    previous = receipt = before = None
    focused = False
    until = time.monotonic() + timeout
    with (
        FrameCapture(profile, reference_1080=True, fps=4) as cam,
        InputController(profile, allow_elevation=True) as ctrl,
    ):
        while time.monotonic() < until:
            check()
            try:
                frame = cam.read()
            except LaunchError as exc:
                if (
                    exc.code not in ("FRAME_TIMEOUT", "DISPLAY_RECOVERING", "WINDOW_MOVING")
                    or receipt
                ):
                    raise
                previous = None
                continue
            if not frame.input_ready and not receipt:
                previous = None
                continue
            w = frame.window
            if (
                not frame.input_ready
                or frame.origin != "WGC"
                or w.game != game
                or (w.pid, w.hwnd, w.process_started) != owner
                or not model_view(frame)
                or not target_matches(w, profile.monitor)
                or w.window_mode != "fullscreen_like"
            ):
                raise LaunchError("UNSAFE_WINDOW", "窗口、焦点或显示器发生变化")
            if receipt:
                validate_after(receipt, before, frame)
                if frame.captured_ns - receipt.completed_ns < 750_000_000:
                    continue
            name = identify(frame.pixels)
            if not name or name in seen:
                previous = None
                continue
            if not w.is_foreground:
                if focused or receipt:
                    raise LaunchError("NOT_FOREGROUND", "游戏失去焦点")
                if game == "wuthering" and name == game:
                    if (
                        not previous
                        or previous[0] != name
                        or previous[1] + 1 != frame.frame_id
                        or not 0 < frame.captured_ns - previous[2] < 1_000_000_000
                    ):
                        previous = name, frame.frame_id, frame.captured_ns
                        continue
                    ctrl.activate_wu_entry(frame)
                else:
                    ctrl.request_foreground(frame, via_helper=True)
                focused = True
                previous = None
                continue
            if (
                not previous
                or previous[0] != name
                or previous[1] + 1 != frame.frame_id
                or not 0 < frame.captured_ns - previous[2] < 1_000_000_000
            ):
                previous = name, frame.frame_id, frame.captured_ns
                continue
            if enabled():
                emit("bridge", frame, scene=name)
            if (
                game == "wuthering"
                and name == "monthly_card"
                and route == (game, "WORLD")
                and seen == {game}
            ):
                route = (game, "monthly_card", "monthly_received", "WORLD")
            if name == route[-1]:
                return
            if name != route[len(seen)]:
                raise LaunchError("UNEXPECTED_PAGE", "未核实页面顺序")
            x, y = MOVES[name]
            check()
            cmd = Command.for_frame(frame, "click_element", (x - 4, y - 4, x + 4, y + 4))
            emit("step", frame, info={"intent": name}, command=cmd)
            receipt = ctrl.perform(frame, cmd)
            if enabled():
                from dataclasses import asdict

                emit("receipt", data=asdict(receipt))
            if name == "RANDOM_3" and toggled:
                toggled()
            seen.add(name)
            previous = None
            before = frame
    raise LaunchError("ROUTE_TIMEOUT", f"未确认页面 {route[len(seen)]}")


def login(port, check):
    game = port.game
    from scripts.run_field import TRACES

    model = Templates(
        TRACES / game / "field-calibration", game, port.model.version, {game: LOGIN[game]}
    )

    def identify(im):
        if game == "wuthering":
            label = port.steps.identify(im)
            if label in ("monthly_card", "monthly_received"):
                return label
        if port.reader.scene(im) == "world":
            return "WORLD"
        if model.match(im, game, 0.83):
            return game
        return None

    travel(port.profile, port.owner, identify, (game, "WORLD"), check, timeout=180)


def training(profile, owner, root, version, check, *, toggled=None):
    from visual_processing.weights import MODELS

    from visual_processing.games.zzz_simulator import SimulatorVision

    regions = TRAINING | PRESETS if toggled else TRAINING
    menus = Templates(root / "hia-calibration", "zzz", version, regions)
    model = SimulatorVision.load(MODELS / "zzz/team.npz")

    def identify(im):
        matches = [k for k in TRAINING if menus.match(im, k)]
        if len(matches) == 1:
            return matches[0]
        if toggled and menus.match(im, "RANDOM_3", 0.92):
            return "RANDOM_3"
        scene = model.read(im)
        if scene == "CHECK_POWER":
            raise LaunchError("CHECK_POWER", "电量不足或未核实")
        return scene if scene == "EXP_4" else None

    sequence = (*TRAINING, "RANDOM_3", "EXP_4") if toggled else (*TRAINING, "EXP_4")
    travel(profile, owner, identify, sequence, check, timeout=50, toggled=toggled)


def restore_preset(profile, owner, root, version, check):
    """Restore only a verified prior random mode, never edit cards or spend energy."""
    menus = Templates(root / "hia-calibration", "zzz", version, PRESETS)

    def identify(im):
        matches = [key for key in PRESETS if menus.match(im, key, 0.9)]
        return matches[0] if len(matches) == 1 else None

    travel(profile, owner, identify, ("FIXED_4", "RANDOM_3"), check, timeout=6)
