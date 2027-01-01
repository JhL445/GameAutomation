"""Genshin domain input recovery. Never reuse the frame that lost focus."""

from contextlib import contextmanager
import time

from ext_intf import LaunchError


def desktop_free():
    """Only an idle shell may be asked for focus. Never click to activate."""
    import win32api
    import win32gui

    hwnd = win32gui.GetForegroundWindow()
    if hwnd and win32gui.GetClassName(hwnd) not in (
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "Progman",
        "WorkerW",
    ):
        return False
    return not any(
        win32api.GetAsyncKeyState(key) & 0x8000
        for key in (1, 2, 4, 16, 17, 18, 27, 91, 92, 65, 68, 83, 87)
    )


class StableForeground:
    """Bound to one capture scope, after the session's client and layout checks."""

    def __init__(self, ctrl, report):
        self.ctrl = ctrl
        self.report = report
        self.since = self.next_try = None
        self.discard_until = 0
        self.tries = 0

    def admit(self, frame):
        if frame.origin != "WGC" or frame.window.game != "genshin" or self.report.get("pending"):
            return frame.window.is_foreground
        now = time.monotonic()
        if frame.window.is_foreground:
            if self.since is not None:
                self.since = self.next_try = None
                self.discard_until = frame.captured_ns + 120_000_000
                self.report.setdefault("focus_events", []).append(
                    dict(event="returned", frame=frame.frame_id, session=frame.session_id)
                )
            return frame.captured_ns > self.discard_until
        if self.since is None:
            self.since, self.next_try = now, now + 0.18
            self.report.setdefault("focus_events", []).append(
                dict(event="lost", frame=frame.frame_id, session=frame.session_id)
            )
        if now - self.since >= 2.6:
            raise LaunchError("NOT_FOREGROUND", "原神未回到前台，没有重发输入")
        if self.tries < 2 and frame.input_ready and now >= self.next_try and desktop_free():
            self.tries += 1
            self.next_try = now + 0.42
            try:
                self.ctrl.request_foreground(frame, via_helper=self.tries == 2)
            except LaunchError as exc:
                if exc.code not in ("NOT_FOREGROUND", "STALE_FRAME"):
                    raise
        return False


@contextmanager
def focus_scope(session, ctrl, enabled=True):
    previous = getattr(session, "focus", None)
    if enabled:
        session.focus = StableForeground(ctrl, session.r)
    try:
        yield
    finally:
        if enabled:
            session.focus = previous


def interrupted_attack(rotation, op, evidence):
    """Skip only an interrupted normal attack, never invent a receipt or repeat a hold."""
    if (
        op not in ("gi_pair", "gi_triple", "gi_series", "gi_charge")
        or not rotation.policy
        or not rotation.pending
        or rotation.pending.operation != op
        or not evidence
        or evidence.get("operation") != op
    ):
        return False
    if evidence["pressed"] and getattr(rotation.pending, "reason", None) == "finish_kicks":
        rotation.extra_kicks += 1
    elif evidence["pressed"]:
        rotation.policy.cursor = (rotation.pending.index + 1) % len(rotation.steps)
        rotation.index = rotation.policy.cursor
    rotation.pending = None
    return True
