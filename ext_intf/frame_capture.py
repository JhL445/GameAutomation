"""Ext.Intf-03-A: read-only, rate-limited, HWND-bound client frames."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
import time
from typing import TYPE_CHECKING
from uuid import uuid4

from .launch import LaunchError, Profile
from .window_manager import WindowInfo, WindowManager
from .safety import DisplaySafety

if TYPE_CHECKING:
    import numpy as np


@dataclass(frozen=True)
class Frame:
    """One owned, read-only uint8 BGRA array. Times use the Windows QPC clock."""

    session_id: str
    frame_id: int
    window: WindowInfo
    captured_ns: int
    received_ns: int
    ready_ns: int
    pixels: np.ndarray = field(repr=False, compare=False)
    origin: str = "WGC"
    safety: DisplaySafety | None = field(default=None, repr=False, compare=False)
    input_ready: bool = True
    # Physical geometry always stays on WindowInfo. Only adapted frames set this.
    reference_size: tuple[int, int] | None = None
    resize_ns: int = 0
    # A weak link to the producing VI. Holding a trace must not retain its ring.
    _reader: object = field(default=None, repr=False, compare=False)

    @property
    def frames(self):
        return self._reader() if self._reader else None

    def metadata(self) -> dict:
        return dict(
            **({"image_size": self.reference_size} if self.reference_size else {}),
            session_id=self.session_id,
            frame_id=self.frame_id,
            game=self.window.game,
            pid=self.window.pid,
            hwnd=self.window.hwnd,
            monitor=self.window.monitor,
            client_rect=self.window.client_rect,
            client_size=self.window.client_size,
            is_foreground=self.window.is_foreground,
            source=self.origin,
            pixel_format="BGRA8",
            captured_ns=self.captured_ns,
            received_ns=self.received_ns,
            ready_ns=self.ready_ns,
        )

    def save_png(self, path: Path) -> None:
        """Explicit local diagnostic export. Never overwrite an existing file."""
        import cv2

        ok, image = cv2.imencode(".png", self.pixels[:, :, :3])
        if not ok:
            raise LaunchError("ENCODE_FAILED", "PNG 编码失败。")
        with path.open("xb") as output:
            output.write(image)


def _identity(info: WindowInfo) -> tuple:
    return (info.game, info.pid, info.process_started, info.hwnd, info.thread_id, info.window_class)


def _geometry(info: WindowInfo) -> tuple:
    return info.client_rect, info.window_rect, info.dpi, info.monitor


def _check_client(info: WindowInfo) -> None:
    if info.is_minimized:
        raise LaunchError("MINIMIZED", "窗口已最小化，无可用客户区。")
    if not info.client_rect or not info.client_size or min(info.client_size) < 1:
        raise LaunchError("EMPTY_CLIENT", "窗口客户区为空。")


def _client_pixels(raw, info: WindowInfo, get_bounds):
    height, width, channels = raw.shape
    if channels != 4 or raw.dtype.name != "uint8":
        raise LaunchError("CAPTURE_FORMAT", "采集结果不是 BGRA8。")
    if (width, height) != info.client_size:
        x, y, r, b = get_bounds(info.hwnd)
        left, top, right, bottom = info.client_rect
        if (r - x, b - y) != (width, height) or not (
            x <= left < right <= r and y <= top < bottom <= b
        ):
            raise LaunchError("CAPTURE_BOUNDS", "捕获尺寸与窗口可见边界不符，已丢弃此帧。")
        raw = raw[top - y : bottom - y, left - x : right - x].copy()
    raw.flags.writeable = False
    return raw


class FrameCapture:
    """Single-reader session. Use with 'with'. Never activates or restores a game."""

    def __init__(
        self,
        profile: Profile,
        *,
        fps: int = 1,
        backend=None,
        source_factory=None,
        realtime=False,
        reference_1080=False,
        shared=False,
        history_capacity=12,
    ):
        self._history = None
        if shared:
            from .frame_buffer import FrameBuffer

            self._history = FrameBuffer(profile.game, capacity=history_capacity)
        self._model_monitor = profile.monitor if reference_1080 else None
        limit = 30 if realtime is True else 5
        if type(fps) is not int or not 1 <= fps <= limit:
            raise ValueError(f"fps 必须为 1 到 {limit} 的整数。")
        if source_factory is None:
            from .wgc import WindowSource

            source_factory = WindowSource
        self._wm = WindowManager(profile, backend)
        self.safety = DisplaySafety()
        self._factory = source_factory
        self._fps = fps
        self._session = uuid4().hex
        self._target = None
        self._source = None
        self._closed = False
        self._last_ns = 0
        self._number = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _reset(self):
        if self._history is not None:
            self._history.clear()
        source, self._source = self._source, None
        if source is not None:
            source.close()

    def close(self):
        self._closed = True
        self._reset()
        if self._history is not None:
            self._history.close()

    def _snapshot(self):
        info = self._wm.get_info()
        if self._target and _identity(info) != _identity(self._target):
            raise LaunchError("STALE_WINDOW", "游戏窗口已更换，请重新创建采集会话。")
        _check_client(info)
        return info

    def read(self, *, timeout: float = 4.0) -> Frame:
        """Wait for a new source frame. No cached or desktop fallback on failure."""
        if self._closed:
            raise LaunchError("CAPTURE_CLOSED", "采集会话已关闭。")
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout 必须是有限正数。")
        try:
            before = self._snapshot()
            self._target = before
            if self.safety.inspect(before):
                self._reset()
                raise LaunchError("DISPLAY_RECOVERING", "等待原显示器和窗口稳定，暂停采集。")
            requested = time.perf_counter_ns()
            deadline = requested + int(timeout * 1e9)
            if self._source is None:
                self._source = self._factory(before.hwnd, self._fps)
            try:
                raw, captured, received = self._source.next_frame(requested, deadline)
            except LaunchError:
                # Prefer a concrete window failure if it disappeared during the wait.
                self._snapshot()
                raise
            if captured < requested or captured <= self._last_ns or received < requested:
                raise LaunchError("STALE_FRAME", "丢弃过期帧或重复的源时间戳。")
            pixels = _client_pixels(raw, before, self._wm.os.visible_frame_bounds)
            after = self._snapshot()
            if after.display_key != before.display_key:
                raise LaunchError("LAYOUT_CHANGED", "取帧期间发生显示器变更。")
            if _geometry(after) != _geometry(before):
                raise LaunchError("WINDOW_MOVING", "采集期间窗口位置或尺寸变化，已丢弃此帧。")
            self._number += 1
            self._last_ns = captured
            frame = Frame(
                self._session,
                self._number,
                after,
                captured,
                received,
                time.perf_counter_ns(),
                pixels,
                safety=self.safety,
                input_ready=self.safety.observe(pixels, captured),
            )
            if self._model_monitor is not None:
                from .reference import model_frame

                frame = model_frame(frame, self._model_monitor)
            return self._history.share(frame) if self._history is not None else frame
        except Exception as exc:
            code = getattr(exc, "code", "CAPTURE_FAILED")
            if code != "DISPLAY_RECOVERING" and self._target is not None:
                self.safety.pause(code)
            self._reset()
            raise
