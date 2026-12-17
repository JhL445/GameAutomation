"""Opt-in phone and Daily Training checks. Attach to an existing game, never start or close it."""

import argparse
import asyncio
from contextlib import nullcontext
import json
import sys

import pywintypes

from ext_intf import FrameCapture, LaunchError, load_profile
from visual_processing import Region, WindowsOCR, observe
from ext_intf.control import InputController
from ext_intf.feedback import measure_after, wait_for_scene

from visual_processing.games.starrail import (
    AREA as AREA,
    HUD as HUD,
    ROW as ROW,
    ASSIGNMENTS as ASSIGNMENTS,
    LEVEL as LEVEL,
)

PANEL = (1240, 410, 1905, 970)


async def inspect(frame, ocr):
    """Keep the original probe's flat output compatible with existing scripts."""
    obs = await observe(frame, ocr, brief=True)
    return dict(
        session_id=frame.session_id,
        frame_id=frame.frame_id,
        is_foreground=frame.window.is_foreground,
        scene=obs.scene,
        **obs.facts,
    )


async def stable(capture, ocr, expected, area, *, action=None, before=None, controller=None):
    """Allow one initial activation, then require two fresh matching foreground frames."""
    matches = 0
    for index in range(8 if action else 2):
        frame = capture.read()
        if (
            index == 0
            and action is None
            and controller is not None
            and not frame.window.is_foreground
        ):
            controller.request_foreground(frame)
            frame = capture.read()
        if not frame.window.is_foreground:
            raise LaunchError("NOT_FOREGROUND", "游戏失焦，停止本次实验。")
        if before and action:
            change = measure_after(action, Region(before, PANEL), Region(frame, PANEL))
        observation = await inspect(frame, ocr)
        if observation["scene"] == expected and (
            expected != "WORLD" or observation["area"] == area
        ):
            matches += 1
        else:
            matches = 0
        if matches == 2:
            if action:
                observation.update(
                    previous_frame_id=before.frame_id,
                    sent=action.state,
                    elevated_helper=action.elevated_helper,
                    mean_abs_change=change["mean_abs_change"],
                    after_ms=round((frame.received_ns - action.completed_ns) / 1e6),
                )
            print(json.dumps(observation, ensure_ascii=False), flush=True)
            return frame
    raise LaunchError("UNVERIFIED", f"无法连续确认 {expected}，停止实验，请检查当前画面。")


async def probe(capture, ocr, controller, area):
    if controller is None:
        print(json.dumps(await inspect(capture.read(), ocr), ensure_ascii=False))
        return
    world = await stable(capture, ocr, "WORLD", area, controller=controller)
    opened = controller.escape(world)
    phone = await stable(capture, ocr, "PHONE", area, action=opened, before=world)
    closed = controller.escape(phone)
    await stable(capture, ocr, "WORLD", area, action=closed, before=phone)


async def probe_daily(capture, ocr, controller, area):
    """Read Daily Training without selecting, scrolling or claiming any reward."""
    world = await stable(capture, ocr, "WORLD", area, controller=controller)
    opened = controller.f4(world)
    daily = await wait_for_scene(
        capture, ocr, world, opened, "DAILY_TRAINING", timeout=12, details=True
    )
    print(json.dumps(daily.as_dict(), ensure_ascii=False), flush=True)
    closed = controller.escape(daily.frame)
    restored = await wait_for_scene(
        capture, ocr, daily.frame, closed, "WORLD", area=area, timeout=12
    )
    print(json.dumps(restored.as_dict(), ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description="崩铁只读观察，或显式测试手机菜单及每日实训开合")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--menu-from", metavar="地点名", help="只在指定地点测试两次 Esc，默认不发送输入"
    )
    modes.add_argument(
        "--daily-from", metavar="地点名", help="在指定地点按 F4 读取每日实训，确认后 Esc 返回"
    )
    parser.add_argument(
        "--allow-elevation", action="store_true", help="允许为每次输入单独请求 Windows 提权"
    )
    args = parser.parse_args()
    area = args.menu_from or args.daily_from
    if args.allow_elevation and not area:
        parser.error("--allow-elevation 仅用于开合测试。")
    try:
        profile = load_profile("starrail")
        control = (
            InputController(profile, allow_elevation=args.allow_elevation)
            if area
            else nullcontext()
        )
        with FrameCapture(profile, reference_1080=True, fps=2) as capture, control as controller:
            run = probe_daily if args.daily_from else probe
            asyncio.run(run(capture, WindowsOCR(), controller, area))
    except (LaunchError, OSError, pywintypes.error) as exc:
        print(
            json.dumps(
                dict(state=getattr(exc, "code", "OS_ERROR"), message=str(exc)), ensure_ascii=False
            )
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
