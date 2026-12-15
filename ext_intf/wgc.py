"""Windows Graphics Capture adapter. No monitor or desktop capture path."""

from threading import Condition
import time

from .launch import LaunchError


class WindowSource:
    def __init__(self, hwnd: int, fps: int):
        if not hwnd:
            raise LaunchError("STALE_WINDOW", "缺少有效的游戏窗口句柄。")
        try:
            from windows_capture import WindowsCapture
        except ImportError as exc:
            raise LaunchError(
                "CAPTURE_UNAVAILABLE", "缺少采集依赖，请在采集环境安装 requirements-capture.txt。"
            ) from exc

        self._condition = Condition()
        self._result = None
        self._error = None
        self._control = None
        self._requested = None
        try:
            self._capture = WindowsCapture(
                window_hwnd=hwnd, cursor_capture=False, minimum_update_interval=round(1000 / fps)
            )
        except Exception as exc:
            raise LaunchError("CAPTURE_UNAVAILABLE", str(exc)) from exc
        self._capture.frame_handler = self._receive
        self._capture.closed_handler = self._closed

    def _receive(self, frame, control):
        received = time.perf_counter_ns()
        with self._condition:
            if self._requested is None:
                return
            # SystemRelativeTime is a QPC timestamp in 100 ns ticks, not wall time.
            source = frame.timespan * 100
            if min(received, source) < self._requested:
                return
            try:
                # The mapped texture belongs to WGC. Own the data before returning.
                self._result = frame.frame_buffer.copy(order="C"), source, received
            except Exception as exc:
                self._error = LaunchError("CAPTURE_FAILED", str(exc))
            self._requested = None
            self._condition.notify_all()

    def _closed(self):
        with self._condition:
            self._error = LaunchError("CAPTURE_CLOSED", "窗口采集源已关闭。")
            self._condition.notify_all()

    def next_frame(self, requested: int, deadline: int):
        with self._condition:
            self._requested = requested
        if self._control is None:
            try:
                self._control = self._capture.start_free_threaded()
            except Exception as exc:
                raise LaunchError("CAPTURE_UNAVAILABLE", str(exc)) from exc
        with self._condition:
            while True:
                if self._error:
                    raise self._error
                remaining = (deadline - time.perf_counter_ns()) / 1e9
                if remaining <= 0:
                    self._requested = None
                    raise LaunchError("FRAME_TIMEOUT", "等待新的窗口帧超时。")
                if self._result is not None:
                    result, self._result = self._result, None
                    return result
                self._condition.wait(remaining)

    def close(self):
        with self._condition:
            self._requested = self._result = None
        # Joining while holding the callback lock would deadlock.
        try:
            if self._control is not None:
                self._control.stop()
        except Exception as exc:
            raise LaunchError("CAPTURE_STOP_FAILED", str(exc)) from exc
        finally:
            self._control = None
            self._capture.frame_handler = self._capture.closed_handler = None
            # The native wrapper holds bound callbacks to the Python wrapper.
            self._capture.capture = None
