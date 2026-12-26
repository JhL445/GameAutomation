"""Windows backend for launching, positioning, checking and closing games."""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import winreg
from contextlib import contextmanager
from pathlib import Path

import psutil
import pywintypes
import win32api
import win32con
import win32event
import win32gui
import win32process
import win32ts
import winerror
from win32com.shell import shell, shellcon

from .launch import Display, LaunchError, Profile, Window
from .window_manager import WindowSample

_window_dpi = ctypes.WinDLL("user32", use_last_error=True).GetDpiForWindow
_window_dpi.argtypes = [ctypes.c_void_p]
_window_dpi.restype = ctypes.c_uint


@contextmanager
def _physical_pixels():
    # Per-monitor v2, limited to this thread and restored for GUI hosts.
    change = ctypes.WinDLL("user32", use_last_error=True).SetThreadDpiAwarenessContext
    change.argtypes = [ctypes.c_void_p]
    change.restype = ctypes.c_void_p
    old = change(-4)
    if not old:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        change(old)


# A hidden top-level window receives broadcasts even when the desktop returns
# to identical coordinates between two low-rate WGC samples.
_display_lock = threading.Lock()
_display_ready = threading.Event()
_display_thread = None
_display_epoch = 0


def _watch_display():
    def handler(hwnd, msg, wp, lp):
        global _display_epoch
        if msg == win32con.WM_DISPLAYCHANGE:
            _display_epoch += 1
        return win32gui.DefWindowProc(hwnd, msg, wp, lp)

    wc = win32gui.WNDCLASS()
    wc.hInstance = win32api.GetModuleHandle(None)
    wc.lpszClassName = "GameAutomation.DisplayWatch"
    wc.lpfnWndProc = handler
    win32gui.RegisterClass(wc)
    win32gui.CreateWindow(
        wc.lpszClassName, "", win32con.WS_POPUP, 0, 0, 0, 0, 0, 0, wc.hInstance, None
    )
    _display_ready.set()
    win32gui.PumpMessages()


def display_epoch():
    global _display_thread
    with _display_lock:
        if _display_thread is None:
            _display_thread = threading.Thread(target=_watch_display, daemon=True)
            _display_thread.start()
    if not _display_ready.wait(2) or not _display_thread.is_alive():
        raise LaunchError("DISPLAY_UNAVAILABLE", "无法监听显示变更，已暂停。")
    return _display_epoch


def watch_display_exit(profile: Profile, pid: int, target: Display) -> None:
    from .unity_display import watch

    try:
        watch(profile, pid, target)
    except (psutil.Error, OSError) as exc:
        raise LaunchError(
            "DISPLAY_RESTORE_FAILED", "无法核实游戏进程或安排退出后恢复主屏。"
        ) from exc


def displays() -> list[Display]:
    with _physical_pixels():
        info = [win32api.GetMonitorInfo(hm) for hm, _, _ in win32api.EnumDisplayMonitors()]
    # Unity generally enumerates the primary monitor first. Verify after launch.
    info.sort(key=lambda m: not (m["Flags"] & win32con.MONITORINFOF_PRIMARY))
    return [
        Display(m["Device"].rsplit("\\", 1)[-1], bool(m["Flags"] & 1), tuple(m["Monitor"]), i)
        for i, m in enumerate(info, 1)
    ]


@contextmanager
def launch_lock(game: str):
    # Concurrent double-clicks must not create another instance while the first loads.
    mutex = win32event.CreateMutex(None, False, "Local\\GameAutomation.ExtIntf." + game)
    try:
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            raise LaunchError("LAUNCH_BUSY", "已有启动请求正在等待游戏窗口。")
        yield
    finally:
        mutex.Close()


def find_pid(exe: Path) -> int | None:
    # WTS retrieves the names in one call. Only open matching processes for path checks.
    session = win32ts.ProcessIdToSessionId(os.getpid())
    processes = win32ts.WTSEnumerateProcesses(win32ts.WTS_CURRENT_SERVER_HANDLE, 1, 0)
    found = []
    for sid, pid, name, _ in processes:
        if sid != session or (name or "").casefold() != exe.name.casefold():
            continue
        try:
            path = psutil.Process(pid).exe()
            if not path or Path(path) != exe:
                # The standalone launcher and Steam's ZZZ launcher share a name.
                # Ignore only a positively identified, different installation.
                if (
                    exe.name.casefold() == "hyp.exe"
                    and exe.parent.name.casefold() == "zenless zone zero"
                    and path
                    and Path(path).is_absolute()
                ):
                    continue
                raise LaunchError("PATH_CONFLICT", f"发现同名进程 {pid}，路径和配置不一致。")
            found.append(pid)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as exc:
            raise LaunchError("ACCESS_DENIED", f"无法核实进程 {pid} 的路径，已停止。") from exc
    if len(found) > 1:
        raise LaunchError("MULTIPLE_INSTANCES", "检测到多个游戏实例，无法自动选择。")
    return found[0] if found else None


def alive(pid: int) -> bool:
    return psutil.pid_exists(pid)


def _image_path(handle) -> Path:
    from ctypes import wintypes

    query = ctypes.WinDLL("kernel32", use_last_error=True).QueryFullProcessImageNameW
    query.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    )
    buffer = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buffer))
    if not query(int(handle), 0, buffer, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buffer.value)


def terminate(pid: int, exe: Path) -> None:
    """Verify the path on the very same process handle used to stop and wait."""
    if pid == os.getpid() or win32ts.ProcessIdToSessionId(pid) != win32ts.ProcessIdToSessionId(
        os.getpid()
    ):
        raise LaunchError("SESSION_MISMATCH", "只能结束当前会话的目标游戏。")
    rights = 0x1000 | win32con.PROCESS_TERMINATE | win32con.SYNCHRONIZE
    try:
        handle = win32api.OpenProcess(rights, False, pid)
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_ACCESS_DENIED:
            raise LaunchError("ACCESS_DENIED", "当前权限无法结束游戏进程。") from exc
        raise
    try:
        if _image_path(handle) != exe:
            raise LaunchError("PATH_CONFLICT", "游戏进程路径有变化，已取消关闭。")
        win32api.TerminateProcess(handle, 0)
        if win32event.WaitForSingleObject(handle, 10000) != win32event.WAIT_OBJECT_0:
            raise LaunchError("CLOSE_TIMEOUT", "等待游戏退出超时，请刷新状态。")
    finally:
        handle.Close()


def find_window(pid: int, window_class: str) -> Window | None:
    windows = []

    def collect(hwnd, _):
        try:
            if (
                win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and win32gui.IsWindowVisible(hwnd)
                and (window_class == "*" or win32gui.GetClassName(hwnd) == window_class)
            ):
                windows.append(
                    Window(hwnd, win32gui.GetWindowRect(hwnd), bool(win32gui.IsIconic(hwnd)))
                )
        except pywintypes.error as exc:
            if exc.winerror != winerror.ERROR_INVALID_WINDOW_HANDLE:
                raise
        return True

    def rank(w: Window):
        left, top, right, bottom = w.bounds
        return (not w.minimized, (right - left) * (bottom - top))

    with _physical_pixels():
        win32gui.EnumWindows(collect, None)
    return max(windows, key=rank, default=None)


def _identity(pid: int, hwnd: int, profile: Profile):
    """HWND values can be recycled. Check the owner, process generation and class."""
    if not win32gui.IsWindow(hwnd):
        return None
    try:
        thread_id, owner = win32process.GetWindowThreadProcessId(hwnd)
        if owner != pid or not thread_id:
            return None
        cls = win32gui.GetClassName(hwnd)
        if profile.window_class not in ("*", cls):
            return None
        process = psutil.Process(pid)
        if Path(process.exe()) != profile.executable:
            return None
        return thread_id, cls, process.create_time()
    except psutil.NoSuchProcess:
        return None
    except psutil.AccessDenied as exc:
        raise LaunchError("ACCESS_DENIED", "无法核实窗口所属进程。") from exc
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_INVALID_WINDOW_HANDLE or not win32gui.IsWindow(hwnd):
            return None
        raise


def restore_launcher(pid: int, hwnd: int, profile: Profile) -> None:
    """Request one nonblocking restore. The launch loop verifies a fresh visible window."""
    if profile.game != "nte_launcher" or not _identity(pid, hwnd, profile):
        raise LaunchError("INSTANCE_CHANGED", "启动器窗口已变化。")
    if win32gui.IsIconic(hwnd):
        restore = ctypes.WinDLL("user32", use_last_error=True).ShowWindowAsync
        restore.argtypes = [ctypes.c_void_p, ctypes.c_int]
        restore.restype = ctypes.c_int
        restore(hwnd, win32con.SW_RESTORE)


def matches_window(sample: WindowSample, profile: Profile) -> bool:
    return _identity(sample.pid, sample.hwnd, profile) == (
        sample.thread_id,
        sample.window_class,
        sample.process_started,
    )


def visible_frame_bounds(hwnd: int) -> tuple[int, int, int, int]:
    """Physical bounds of the visible DWM frame, excluding invisible resize margins."""
    from ctypes import wintypes

    rect = wintypes.RECT()
    # DWMWA_EXTENDED_FRAME_BOUNDS. GetWindowRect can include invisible margins.
    query = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
    query.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    hr = query(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
    if hr != 0:
        raise LaunchError("CAPTURE_BOUNDS", f"无法读取窗口可见边界 (HRESULT {hr:#x})。")
    return rect.left, rect.top, rect.right, rect.bottom


def read_window(pid: int, hwnd: int, profile: Profile) -> WindowSample:
    """Check both ends of a read so a destroyed or reassigned handle fails closed."""
    stale = LaunchError("STALE_WINDOW", "游戏窗口已失效或更换，请重新读取。")
    identity = _identity(pid, hwnd, profile)
    if not identity:
        raise stale
    thread_id, cls, created = identity
    try:
        with _physical_pixels():
            minimized = bool(win32gui.IsIconic(hwnd))
            bounds = client = None
            if not minimized:
                bounds = win32gui.GetWindowRect(hwnd)
                local = win32gui.GetClientRect(hwnd)
                client = win32gui.ClientToScreen(hwnd, local[:2]) + win32gui.ClientToScreen(
                    hwnd, local[2:]
                )
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            title = win32gui.GetWindowText(hwnd)
            dpi = _window_dpi(hwnd)
            foreground = win32gui.GetForegroundWindow() == hwnd
            if (
                not dpi
                or minimized != bool(win32gui.IsIconic(hwnd))
                or not win32gui.IsWindowVisible(hwnd)
            ):
                raise stale
            if bounds is not None and bounds != win32gui.GetWindowRect(hwnd):
                raise LaunchError("WINDOW_MOVING", "窗口位置正在变化，请重新读取。")
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_INVALID_WINDOW_HANDLE or not win32gui.IsWindow(hwnd):
            raise stale from exc
        raise
    if identity != _identity(pid, hwnd, profile):
        raise stale
    return WindowSample(
        pid=pid,
        hwnd=hwnd,
        thread_id=thread_id,
        process_started=created,
        window_class=cls,
        title=title,
        window_rect=bounds,
        client_rect=client,
        dpi=dpi,
        is_foreground=foreground,
        is_minimized=minimized,
        is_maximized=bool(style & win32con.WS_MAXIMIZE),
        has_frame=bool(style & (win32con.WS_CAPTION | win32con.WS_THICKFRAME)),
    )


def steam_executable() -> Path:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            return Path(winreg.QueryValueEx(key, "SteamExe")[0])
    except OSError as exc:
        raise LaunchError("STEAM_MISSING", "找不到 Steam 客户端，请先启动 Steam。") from exc


def move_to_display(pid: int, hwnd: int, target: Display):
    """Move only a new game window. Check its actual position again in Manager."""
    with _physical_pixels():
        if win32process.GetWindowThreadProcessId(hwnd)[1] != pid or win32gui.IsIconic(hwnd):
            return
        x, y, r, b = target.bounds
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width, height = min(right - left, r - x), min(bottom - top, b - y)
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_ASYNCWINDOWPOS
        try:
            win32gui.SetWindowPos(
                hwnd, 0, x + (r - x - width) // 2, y + (b - y - height) // 2, width, height, flags
            )
        except pywintypes.error as exc:
            raise LaunchError("MOVE_FAILED", f"未能将窗口移至 {target.device}：{exc}") from exc


def start(exe: Path, args: list[str]) -> int:
    """Use normal Windows Open behavior; only the selected game requests its own privileges."""
    try:
        result = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
            lpVerb="open",
            lpFile=str(exe),
            lpDirectory=str(exe.parent),
            lpParameters=subprocess.list2cmdline(args),
            nShow=win32con.SW_SHOWNORMAL,
        )
        handle = result.get("hProcess")
        if not handle:
            raise LaunchError("NO_PROCESS_HANDLE", "系统没有返回进程句柄，请用 status 检查。")
        try:
            return win32process.GetProcessId(handle)
        finally:
            handle.Close()
    except pywintypes.error as exc:
        codes = {
            winerror.ERROR_CANCELLED: "CANCELLED",
            winerror.ERROR_ACCESS_DENIED: "ACCESS_DENIED",
            winerror.ERROR_ELEVATION_REQUIRED: "ELEVATION_REQUIRED",
        }
        raise LaunchError(codes.get(exc.winerror, "START_FAILED"), str(exc)) from exc
