"""Client-local observations on one captured frame. No input or platform changes."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor
from pathlib import Path

from ext_intf.frame_capture import Frame
from ext_intf.launch import LaunchError, Rect


@dataclass(frozen=True)
class Region:
    frame: Frame
    rect: Rect

    def __post_init__(self):
        left, top, right, bottom = self.rect
        h, w = self.frame.pixels.shape[:2]
        if not all(type(v) is int for v in self.rect) or not (
            0 <= left < right <= w and 0 <= top < bottom <= h
        ):
            raise ValueError("ROI 需要客户区内非空的整数矩形，右、下边界不包含在内。")

    @classmethod
    def full(cls, frame: Frame):
        h, w = frame.pixels.shape[:2]
        return cls(frame, (0, 0, w, h))

    @property
    def pixels(self):
        l, t, r, b = self.rect
        return self.frame.pixels[t:b, l:r]

    def to_client(self, x: int, y: int):
        l, t, r, b = self.rect
        if type(x) is not int or type(y) is not int or not (0 <= x < r - l and 0 <= y < b - t):
            raise ValueError("坐标超出 ROI。")
        return l + x, t + y

    def summary(self, previous: Region | None = None) -> dict:
        """Gray values and mean absolute difference, both in the range 0..255."""
        import cv2

        gray = cv2.cvtColor(self.pixels, cv2.COLOR_BGRA2GRAY)
        data = dict(
            session_id=self.frame.session_id,
            frame_id=self.frame.frame_id,
            captured_ns=self.frame.captured_ns,
            roi_client=self.rect,
            mean_gray=round(float(gray.mean()), 2),
            std_gray=round(float(gray.std()), 2),
        )
        if previous is not None:
            if (
                previous.frame.session_id != self.frame.session_id
                or previous.frame.frame_id >= self.frame.frame_id
                or previous.frame.window.client_rect != self.frame.window.client_rect
                or previous.frame.window.dpi != self.frame.window.dpi
                or previous.rect != self.rect
            ):
                raise ValueError("仅可比较同一会话、几何和区域内的有序帧。")
            prev = cv2.cvtColor(previous.pixels, cv2.COLOR_BGRA2GRAY)
            data.update(
                previous_frame_id=previous.frame.frame_id,
                mean_abs_change=round(float(cv2.absdiff(gray, prev).mean()), 2),
            )
        return data

    def save_preview(self, path: Path, lines=()):
        """Opt-in annotated crop. Only the requested region is written."""
        import cv2

        image = self.pixels[:, :, :3].copy()
        x, y = self.rect[:2]
        for line in lines:
            l, t, r, b = line.box_client
            cv2.rectangle(image, (l - x, t - y), (r - x - 1, b - y - 1), (80, 230, 90), 2)
        ok, png = cv2.imencode(".png", image)
        if not ok:
            raise LaunchError("ENCODE_FAILED", "无法编码局部预览。")
        with path.open("xb") as output:
            output.write(png)


@dataclass(frozen=True)
class TextLine:
    text: str
    box_client: Rect


class WindowsOCR:
    """On-demand local OCR. WinRT returns word boxes but no confidence score."""

    def __init__(self, language="zh-CN"):
        self.language = language
        self._alternates = {}
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            self.engine = OcrEngine.try_create_from_language(Language(language))
            self.limit = OcrEngine.max_image_dimension
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            raise LaunchError("OCR_UNAVAILABLE", str(exc)) from exc
        if self.engine is None:
            raise LaunchError("OCR_UNAVAILABLE", f"本机没有 {language} OCR 语言包。")

    async def read(
        self,
        region: Region,
        *,
        scale=2,
        invert=False,
        dilate=False,
        threshold: int | None = None,
        language: str | None = None,
    ) -> list[TextLine]:
        if language and language != self.language:
            if language not in self._alternates:
                self._alternates[language] = WindowsOCR(language)
            return await self._alternates[language].read(
                region, scale=scale, invert=invert, dilate=dilate, threshold=threshold
            )
        try:
            import cv2
            from winrt.windows.graphics.imaging import (
                BitmapAlphaMode,
                BitmapPixelFormat,
                SoftwareBitmap,
            )
            from winrt.windows.storage.streams import Buffer
        except ImportError as exc:
            raise LaunchError("OCR_UNAVAILABLE", str(exc)) from exc

        h, w = region.pixels.shape[:2]
        if type(scale) is not int or scale not in (1, 2, 3, 4) or max(w, h) * scale > self.limit:
            raise ValueError("OCR 放大倍数或图像尺寸超出限制。")
        gray = cv2.cvtColor(region.pixels, cv2.COLOR_BGRA2GRAY)
        if dilate:
            # Optional small expansion for thin, bright strokes on dark backgrounds.
            gray = cv2.dilate(gray, cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2)))
        if threshold is not None:
            if type(threshold) is not int or not 0 <= threshold <= 255:
                raise ValueError("OCR 灰度阈值需要 0 到 255 的整数。")
            gray = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)[1]
        if invert:
            gray = cv2.bitwise_not(gray)
        if scale != 1:
            gray = cv2.resize(gray, (w * scale, h * scale), interpolation=cv2.INTER_CUBIC)
        buf = Buffer(gray.nbytes)
        buf.length = gray.nbytes
        memoryview(buf)[:] = gray.tobytes()
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.GRAY8, w * scale, h * scale, BitmapAlphaMode.IGNORE
        )
        try:
            result = await self.engine.recognize_async(bitmap)
            return self._lines(region.rect, result.lines, scale)
        except (OSError, RuntimeError) as exc:
            raise LaunchError("OCR_FAILED", str(exc)) from exc
        finally:
            bitmap.close()

    @staticmethod
    def _lines(roi, lines, scale):
        x, y, right, bottom = roi
        output = []
        for line in lines:
            boxes = [word.bounding_rect for word in line.words]
            if not boxes or not line.text.strip():
                continue
            l = max(x, x + floor(min(b.x for b in boxes) / scale))
            t = max(y, y + floor(min(b.y for b in boxes) / scale))
            r = min(right, x + ceil(max(b.x + b.width for b in boxes) / scale))
            b = min(bottom, y + ceil(max(b.y + b.height for b in boxes) / scale))
            if l < r and t < b:
                output.append(TextLine(line.text.strip(), (l, t, r, b)))
        return output
