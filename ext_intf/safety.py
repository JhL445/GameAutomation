"""Display recovery for one live capture session. Never sends or repeats an action."""

import time

from .launch import LaunchError


class DisplaySafety:
    def __init__(self):
        self._key = self._home = None
        self._until = 0
        self._count = 0
        self._valid_since = 0
        self.reason = None

    def pause(self, reason):
        self.reason = reason
        self._count = 0
        self._valid_since = time.perf_counter_ns()
        self._until = self._valid_since + 2_000_000_000

    def inspect(self, window):
        """A different desktop or a moved window invalidates the previous source."""
        key = (
            window.display_key,
            window.monitor,
            window.client_rect,
            window.window_rect,
            window.dpi,
        )
        if self._home is None:
            self._home = window.monitor
        if self._key is not None and key != self._key:
            self.pause("LAYOUT_CHANGED")
        self._key = key
        if window.monitor is None or window.monitor != self._home:
            self.pause("DISPLAY_MISSING")
        return self.reason is not None and time.perf_counter_ns() < self._until

    def observe(self, pixels, captured_ns):
        if self.reason is None:
            return True
        # A static menu is valid. Count new WGC timestamps, not image differences.
        if captured_ns < self._until or not pixels[::8, ::8, :3].any():
            self._count = 0
            return False
        self._count += 1
        if self._count >= 3:
            self.reason = None
            self._valid_since = captured_ns
            return True
        return False

    def require_ready(self, captured_ns):
        if self.reason or captured_ns < self._valid_since:
            raise LaunchError("DISPLAY_RECOVERING", "显示状态变化后需要重新观测。")
