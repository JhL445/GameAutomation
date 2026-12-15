"""Window lifecycle, raw frames and input."""

from .launch import LaunchError, Manager, Profile, load_profile, save_profile
from .window_manager import WindowInfo, WindowManager
from .frame_capture import Frame, FrameCapture
from .visual_interface import VisualInterface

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
]
