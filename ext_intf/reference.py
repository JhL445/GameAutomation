"""Explicit 1080p model view. WindowInfo and all OS checks use physical pixels."""

from __future__ import annotations

from dataclasses import replace

from .frame_capture import Frame
from .launch import LaunchError

MODEL = (1920, 1080)
UHD = (3840, 2160)


def is_scaled(frame: Frame) -> bool:
    """A raw 4K frame must never be interpreted as a 1080p decision frame."""
    return (
        getattr(frame, "reference_size", None) == MODEL
        and frame.window.client_size == UHD
        and frame.window.window_mode == "fullscreen_like"
        and frame.pixels.shape == (1080, 1920, 4)
    )


def model_view(frame: Frame) -> bool:
    """A model-space action must never use a raw UHD buffer."""
    return (
        frame.window.client_size == MODEL and getattr(frame, "reference_size", None) is None
    ) or is_scaled(frame)


def target_matches(window, selector):
    """Resolve by current primary flag, not by the Windows display number."""
    candidates = [
        (device, bounds)
        for device, primary, bounds in window.display_layout
        if (
            primary == (selector == "primary")
            if selector in ("primary", "secondary")
            else device == selector
        )
    ]
    return len(candidates) == 1 and candidates[0] == (window.monitor, window.client_rect)


def model_frame(frame: Frame, selector: str) -> Frame:
    if not target_matches(frame.window, selector):
        raise LaunchError("WRONG_DISPLAY", "游戏未覆盖指定显示器，保留原分辨率并停止。")
    return reference_frame(frame)


def reference_frame(frame: Frame) -> Frame:
    """Share identity, timing, safety and native geometry. Do not retain the 4K buffer."""
    window = frame.window
    size = window.client_size
    rect = window.client_rect
    if (
        size not in (MODEL, UHD)
        or window.window_mode != "fullscreen_like"
        or window.is_minimized
        or not rect
        or (rect[2] - rect[0], rect[3] - rect[1]) != size
    ):
        raise LaunchError("UNSUPPORTED_LAYOUT", "参考画面仅支持全屏 1920×1080 或 3840×2160。")
    if is_scaled(frame):
        return frame
    if (
        frame.reference_size is not None
        or frame.pixels.shape != (size[1], size[0], 4)
        or frame.pixels.dtype.name != "uint8"
    ):
        raise LaunchError("CAPTURE_BOUNDS", "原始像素与客户区不符。")
    if size == MODEL:
        return frame
    import cv2
    import time

    start = time.perf_counter_ns()
    pixels = cv2.resize(frame.pixels, MODEL, interpolation=cv2.INTER_AREA)
    pixels.flags.writeable = False
    return replace(
        frame, pixels=pixels, reference_size=MODEL, resize_ns=time.perf_counter_ns() - start
    )


def client_point(frame: Frame, x: int, y: int) -> tuple[int, int]:
    """Map a point in the observed image to the native client, never to the desktop."""
    if type(x) is not int or type(y) is not int:
        raise ValueError("图像坐标必须是整数。")
    if getattr(frame, "reference_size", None) is not None:
        if not is_scaled(frame) or not (0 <= x < MODEL[0] and 0 <= y < MODEL[1]):
            raise LaunchError("INVALID_ACTION", "参考坐标或布局无效。")
        x, y = x * 2, y * 2
    frame.window.client_to_screen(x, y)
    return x, y
