"""Window lifecycle, raw frames and input. Legacy perception exports load on demand."""

from .launch import LaunchError, Manager, Profile, load_profile, save_profile
from .window_manager import WindowInfo, WindowManager
from .frame_capture import Frame, FrameCapture
from .visual_interface import VisualInterface

_LEGACY = ("Region", "TextLine", "WindowsOCR", "Observation", "observe")
__all__ = [
    "LaunchError",
    "Manager",
    "Profile",
    "load_profile",
    "save_profile",
    "WindowInfo",
    "WindowManager",
    "Frame",
    "FrameCapture",
    "VisualInterface",
    *_LEGACY,
]


def __getattr__(name):
    if name in _LEGACY:
        import visual_processing

        return getattr(visual_processing, name)
    raise AttributeError(name)
