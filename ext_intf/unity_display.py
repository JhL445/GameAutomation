"""One-shot cleanup of an opted-in game's Unity display preference on Windows."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import winreg

import psutil
import win32api
import win32con
import win32event

# Only the three reviewed client builds. Never write resolution or Windows settings.
CLIENTS = {
    "genshin": ("YuanShen.exe", "原神"),
    "starrail": ("StarRail.exe", "崩坏：星穹铁道"),
    "zzz": ("ZenlessZoneZero.exe", "ZenlessZoneZero"),
}
PREF = "UnitySelectMonitor_h17969598"


def matches(profile):
    return (
        profile.restore_primary_on_exit
        and profile.game in CLIENTS
        and profile.executable.name.casefold() == CLIENTS[profile.game][0].casefold()
    )


def restore(profile, expected):
    """Change only an existing DWORD that still names this session's display."""
    if not matches(profile) or expected <= 0:
        return False
    path = "Software\\miHoYo\\" + CLIENTS[profile.game][1]
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
        ) as handle:
            if winreg.QueryValueEx(handle, PREF) != (expected, winreg.REG_DWORD):
                return False
            winreg.SetValueEx(handle, PREF, 0, winreg.REG_DWORD, 0)
            return True
    except FileNotFoundError:
        return False


def watch(profile, pid, target):
    """Wait outside the launching CLI so closing the CLI cannot skip restoration."""
    if target.primary or not matches(profile):
        return
    proc = psutil.Process(pid)
    if Path(proc.exe()) != profile.executable:
        return
    index = profile.unity_monitor if profile.placement == "unity" else "auto"
    expected = (target.unity_index if index == "auto" else index) - 1
    root = Path(__file__).resolve().parents[1]
    subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-m",
            "ext_intf.unity_display",
            profile.game,
            str(pid),
            str(proc.create_time()),
            str(expected),
        ],
        cwd=root,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_for_exit(game, pid, started, expected):
    from . import load_profile, windows

    profile = load_profile(game)
    if not matches(profile):
        return
    # Synchronize with this instance only. A replacement PID must never inherit the task.
    handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
    try:
        proc = psutil.Process(pid)
        if proc.create_time() != started or Path(proc.exe()) != profile.executable:
            return
        if win32event.WaitForSingleObject(handle, win32event.INFINITE) != win32event.WAIT_OBJECT_0:
            return
    finally:
        handle.Close()
    if windows.find_pid(profile.executable) is None:
        restore(profile, expected)


if __name__ == "__main__":
    wait_for_exit(sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4]))
