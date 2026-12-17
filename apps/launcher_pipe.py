"""Private cancellation channel shared by the launcher workers."""

import os


def watch_launcher(cancel):
    """EOF, a byte or a broken pipe all request a cooperative stop."""
    try:
        if os.name == "nt":
            # A blocking CRT read holds the fd 0 lock. Loading numerical DLLs
            # can then hang until the launcher closes stdin. Use only the OS
            # handle for the blocking part, without taking ownership of it.
            import ctypes
            import msvcrt
            from ctypes import wintypes

            handle = wintypes.HANDLE(msvcrt.get_osfhandle(0))
            byte = ctypes.c_char()
            received = wintypes.DWORD()
            ctypes.windll.kernel32.ReadFile(
                handle, ctypes.byref(byte), 1, ctypes.byref(received), None
            )
        else:
            os.read(0, 1)
    finally:
        cancel.set()
