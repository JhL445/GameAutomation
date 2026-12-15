"""Ext.Intf-02: immutable, read-only observations in desktop physical pixels."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from .launch import Display, LaunchError, Profile, Rect, window_display


@dataclass(frozen=True)
class WindowSample:
    """Win32 observations. An iconic window has no usable on-screen geometry."""

    pid: int
    hwnd: int
    thread_id: int
    process_started: float
    window_class: str
    title: str
    window_rect: Rect | None
    client_rect: Rect | None
    dpi: int
    is_foreground: bool
    is_minimized: bool
    is_maximized: bool
    has_frame: bool


def _infer_mode(sample: WindowSample, monitor: Display | None) -> tuple[str, str]:
    # Window geometry cannot tell exclusive presentation from borderless fullscreen.
    if sample.is_minimized:
        return "unknown", "minimized"
    rect = sample.client_rect
    if not rect or rect[0] >= rect[2] or rect[1] >= rect[3]:
        return "unknown", "empty_client"
    if monitor and all(abs(a - b) <= 1 for a, b in zip(rect, monitor.bounds)):
        return "fullscreen_like", "client_matches_monitor"
    if sample.is_maximized:
        return "maximized", "maximize_style"
    if sample.has_frame:
        return "windowed", "frame_style"
    return "borderless_windowed", "no_frame_style"


@dataclass(frozen=True)
class WindowInfo(WindowSample):
    game: str
    monitor: str | None
    client_size: tuple[int, int] | None
    dpi_scale: float
    window_mode: str
    mode_reason: str
    display_layout: tuple = ()
    display_epoch: int = 0

    @property
    def display_key(self):
        return self.display_layout, self.display_epoch

    def _area(self) -> Rect:
        if (
            self.is_minimized
            or not self.client_rect
            or not self.client_size
            or min(self.client_size) <= 0
        ):
            raise ValueError("当前窗口没有可用的客户区。")
        return self.client_rect

    def client_to_screen(self, x: int, y: int) -> tuple[int, int]:
        """Client origin is (0, 0). The right and bottom edges are exclusive."""
        left, top, right, bottom = self._area()
        if not (0 <= x < right - left and 0 <= y < bottom - top):
            raise ValueError("坐标超出客户区。")
        return left + x, top + y

    def screen_to_client(self, x: int, y: int) -> tuple[int, int]:
        left, top, right, bottom = self._area()
        if not (left <= x < right and top <= y < bottom):
            raise ValueError("该桌面坐标在客户区外。")
        return x - left, y - top

    def normalized_to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Map [0, 1] to pixel cells. Exactly 1 selects the last pixel."""
        if not all(isfinite(value) and 0 <= value <= 1 for value in (x, y)):
            raise ValueError("归一化坐标必须在 0 到 1 之间。")
        left, top, right, bottom = self._area()
        return (
            min(right - 1, left + int(x * (right - left))),
            min(bottom - 1, top + int(y * (bottom - top))),
        )


class WindowManager:
    def __init__(self, profile: Profile, backend=None):
        if backend is None:
            from . import windows as backend
        self.profile = profile
        self.os = backend

    def _epoch(self) -> int:
        listener = getattr(self.os, "display_epoch", None)
        epoch = listener() if listener else 0
        return epoch if isinstance(epoch, int) else 0

    def get_info(self) -> WindowInfo:
        """Resolve the current main window afresh, independently of the preferred screen."""
        pid = self.os.find_pid(self.profile.executable)
        if pid is None:
            raise LaunchError("NOT_RUNNING", "游戏未运行。")
        win = self.os.find_window(pid, self.profile.window_class)
        if win is None:
            raise LaunchError("WAITING_WINDOW", "未找到可见的游戏主窗口。")
        start = self._epoch()
        info = self.inspect(pid, win.hwnd, self.os.displays())
        if info.display_epoch != start:
            raise LaunchError("LAYOUT_CHANGED", "读取窗口时显示布局发生变化。")
        return info

    def inspect(self, pid: int, hwnd: int, displays: list[Display]) -> WindowInfo:
        """Inspect a window already resolved by the launcher, without a second search."""
        sample = self.os.read_window(pid, hwnd, self.profile)
        rect = sample.client_rect
        size = (rect[2] - rect[0], rect[3] - rect[1]) if rect else None
        monitor = window_display(rect, displays) if rect else None
        mode, reason = _infer_mode(sample, monitor)
        layout = tuple(sorted((d.device, d.primary, d.bounds) for d in displays))
        return WindowInfo(
            **vars(sample),
            game=self.profile.game,
            display_layout=layout,
            display_epoch=self._epoch(),
            monitor=monitor.device if monitor else None,
            client_size=size,
            dpi_scale=sample.dpi / 96,
            window_mode=mode,
            mode_reason=reason,
        )

    def is_valid(self, info: WindowInfo) -> bool:
        """Check window identity now. Does not promise the position or focus is unchanged."""
        return info.game == self.profile.game and self.os.matches_window(info, self.profile)
