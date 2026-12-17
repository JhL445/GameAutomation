"""Compatibility bridge. New callers import from visual_processing."""

from visual_processing.visual import Region, TextLine, WindowsOCR

__all__ = ["Region", "TextLine", "WindowsOCR"]
