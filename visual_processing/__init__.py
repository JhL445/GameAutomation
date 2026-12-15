"""Local perception on a supplied Frame. Does not open windows or send input."""

from .observation import Observation, observe
from .visual import Region, TextLine, WindowsOCR
from .processor import VisualProcessor

__all__ = ["Observation", "observe", "Region", "TextLine", "WindowsOCR", "VisualProcessor"]
