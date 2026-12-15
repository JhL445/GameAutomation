"""Link one input receipt to a later observation, without inferring game success."""

from __future__ import annotations

import asyncio
import math
import time

from .control import Receipt
from .frame_capture import Frame, FrameCapture, _geometry, _identity
from .launch import LaunchError
from visual_processing.observation import Observation, observe
from visual_processing.visual import Region, WindowsOCR


def validate_after(receipt: Receipt, a: Frame, b: Frame) -> None:
    """Only a new frame in the same session and coordinate system can be evidence."""
    if (
        a.origin != "WGC"
        or b.origin != "WGC"
        or receipt.state != "SENT"
        or (receipt.session_id, receipt.frame_id) != (a.session_id, a.frame_id)
        or a.session_id != b.session_id
        or b.frame_id <= a.frame_id
        or receipt.completed_ns < a.ready_ns
        or min(b.received_ns, b.captured_ns) <= receipt.completed_ns
    ):
        raise LaunchError("STALE_EVIDENCE", "回执与依据帧不匹配，或新帧未晚于动作结束。")
    if not b.input_ready:
        raise LaunchError("DISPLAY_RECOVERING", "恢复期的画面不能作为操作结果。")
    if _identity(a.window) != _identity(b.window):
        raise LaunchError("STALE_WINDOW", "动作前后窗口身份不同。")
    if _geometry(a.window) != _geometry(b.window):
        raise LaunchError("WINDOW_MOVING", "动作前后窗口几何不同。")


def measure_after(receipt: Receipt, before: Region, after: Region) -> dict:
    a, b = before.frame, after.frame
    validate_after(receipt, a, b)
    if before.rect != after.rect:
        raise LaunchError("WINDOW_MOVING", "动作前后区域不可比较。")
    result = after.summary(before)
    result.update(
        action=receipt.action,
        completed_ns=receipt.completed_ns,
        is_foreground=b.window.is_foreground,
    )
    return result


async def wait_for_scene(
    capture: FrameCapture,
    ocr: WindowsOCR,
    before: Frame,
    receipt: Receipt,
    scene: str,
    *,
    timeout=60.0,
    area=None,
    details=False,
    require_foreground=True,
) -> Observation:
    """Read-only confirmation. For passive loading observation, allow background frames.

    A passive result is not an input authorization. Re-check the scene and focus
    independently using new frames before initiating another action.
    """
    if not math.isfinite(timeout) or timeout <= 0 or scene in ("UNKNOWN", "LOADING"):
        raise ValueError("需要明确的目标场景与正数等待时限。")
    deadline = receipt.completed_ns + int(timeout * 1e9)
    previous = None
    while (remaining := deadline - time.perf_counter_ns()) > 0:
        try:
            frame = capture.read(timeout=min(4.0, remaining / 1e9))
        except LaunchError as exc:
            if exc.code in ("LAYOUT_CHANGED", "DISPLAY_RECOVERING", "WINDOW_MOVING"):
                await asyncio.sleep(min(0.2, remaining / 1e9))
            elif exc.code != "FRAME_TIMEOUT":
                raise
            previous = None
            continue
        if not frame.input_ready:
            previous = None
            continue
        validate_after(receipt, before, frame)
        if require_foreground and not frame.window.is_foreground:
            raise LaunchError("NOT_FOREGROUND", "游戏失焦，停止联测。")
        obs = await observe(frame, ocr, brief=not (details and previous is not None))
        if obs.scene != scene or (area is not None and obs.facts.get("area") != area):
            previous = None
            continue
        if (
            previous
            and frame.frame_id == previous.frame.frame_id + 1
            and frame.captured_ns > previous.frame.captured_ns
            and previous.facts.get("area") == obs.facts.get("area")
            and time.perf_counter_ns() < deadline
        ):
            return obs
        previous = obs
    raise LaunchError("UNVERIFIED", f"等待 {scene} 超时，未确认结果，未重复发送动作。")
