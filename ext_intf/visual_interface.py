"""Read a fresh window Frame. No game adapter or OCR required for capture."""

from __future__ import annotations

from pathlib import Path

from .frame_capture import Frame, FrameCapture
from .launch import LaunchError, Profile


def WindowsOCR():
    """Lazy dependency of the pre-split async read() API only."""
    from visual_processing import WindowsOCR as engine

    return engine()


class VisualInterface:
    def __init__(
        self,
        profile: Profile,
        *,
        fps=1,
        verbose=False,
        trace_root: Path | None = None,
        reference_1080=False,
    ):
        self.profile = profile
        self.fps = fps
        self.reference_1080 = reference_1080
        self._legacy_options = verbose, trace_root
        self._capture = self._legacy = None

    def __enter__(self):
        if self._capture is not None:
            raise LaunchError("SESSION_OPEN", "不能重复打开同一个视觉会话。")
        self._capture = FrameCapture(self.profile, fps=self.fps)
        return self

    def __exit__(self, *args):
        capture, self._capture, self._legacy = self._capture, None, None
        if capture is not None:
            capture.close()

    def capture(self, *, timeout=4.0) -> Frame:
        if self._capture is None:
            raise LaunchError("CAPTURE_CLOSED", "请在 with VisualInterface(...) 内取帧。")
        frame = self._capture.read(timeout=timeout)
        if self.reference_1080:
            from .reference import reference_frame

            if self.profile.monitor == "primary" and not any(
                primary and name == frame.window.monitor
                for name, primary, _ in frame.window.display_layout
            ):
                raise LaunchError("WRONG_DISPLAY", "主屏模式检测到游戏不在主屏，停止操作。")
            return reference_frame(frame)
        return frame

    async def read(self, *, brief=False, evidence=False, timeout=4.0):
        """Compatibility for await read(). New code passes capture() to VisualProcessor."""
        frame = self.capture(timeout=timeout)
        if self._legacy is None:
            from visual_processing import VisualProcessor

            self._legacy = VisualProcessor(ocr=WindowsOCR())
        verbose, root = self._legacy_options
        if verbose and root is None:
            from visual_processing.trace import TRACE_ROOT

            root = TRACE_ROOT
        return await self._legacy.metadata(
            frame, brief=brief, evidence=evidence, trace_root=root if verbose else None
        )
