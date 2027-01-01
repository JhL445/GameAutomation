"""Single-use prepared combat gesture. Only the time of the fresh frame crosses the gate."""

from concurrent.futures import ThreadPoolExecutor
import mmap
import struct
import time
from uuid import uuid4

from .control import Receipt, _ZZZ_KEYS, FIELD_COMBAT, FIELD_GAMES, PULSED
from .frame_capture import _identity, _geometry
from .launch import LaunchError
from .reference import model_view


class PreparedGesture:
    def __init__(self, controller, frame, action):
        game = controller._profile.game
        self.pulsed = action in PULSED.get(game, ())
        allowed = (
            (game == "zzz" and action in _ZZZ_KEYS and action.startswith("zzz_"))
            or self.pulsed
            or (
                game in FIELD_GAMES
                and action in FIELD_COMBAT
                and not (game == "genshin" and action == "field_echo")
                and not (game == "wuthering" and action == "field_4")
            )
        )
        if (
            not allowed
            or game != frame.window.game
            or not model_view(frame)
            or frame.window.window_mode != "fullscreen_like"
        ):
            raise LaunchError("ACTION_DENIED", "只能预热已验证的全屏战斗动作。")
        window = controller._check_target(frame, for_input=False)
        if not window.is_foreground or not frame.window.is_foreground:
            raise LaunchError("NOT_FOREGROUND", "预热需要游戏在前台。")
        self.controller, self.frame, self.action = controller, frame, action
        self.used = False
        self.sent_ns = None
        token = uuid4().hex
        self.signal = mmap.mmap(-1, 32, tagname="Local\\GA-" + token)
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.result = self.worker.submit(
            controller._invoke_checked,
            window,
            action,
            0,
            0,
            time.perf_counter_ns() + 8_000_000_000,
            frame.safety,
            warm=token,
        )

    @property
    def ready(self):
        if self.used or self.signal.closed:
            return False
        if self.result.done():
            self.result.result()
            raise LaunchError("INPUT_UNCERTAIN", "助手提前退出。")
        return self.signal[0] == 1

    def perform(self, frame, command, *, sustain=None):
        command.point(frame)
        if (
            command.operation != self.action
            or not self.ready
            or frame.session_id != self.frame.session_id
            or frame.frame_id <= self.frame.frame_id
            or frame.captured_ns <= self.frame.captured_ns
            or _identity(frame.window) != _identity(self.frame.window)
            or _geometry(frame.window) != _geometry(self.frame.window)
            or frame.window.display_key != self.frame.window.display_key
        ):
            raise LaunchError("ACTION_DENIED", "预热动作或观测不匹配。")
        self.used = True
        self.controller._check_target(frame, for_input=True)
        stamp = min(frame.received_ns, frame.captured_ns)
        if not 0 <= time.perf_counter_ns() - stamp < 150_000_000:
            raise LaunchError("STALE_FRAME", "实时动作帧已过期。")
        if self.pulsed:
            if not sustain or not sustain():
                raise LaunchError("STALE_FRAME", "无可确认的战斗画面")
            struct.pack_into("<q", self.signal, 24, time.perf_counter_ns())
        struct.pack_into("<q", self.signal, 8, stamp)
        self.signal[0] = 2
        if self.pulsed:
            # A heartbeat can only shorten the preselected mouse hold.
            # Stop renewing it immediately on a scene change or a stalled VP.
            try:
                while not self.result.done():
                    # NTE and Genshin wait for their next camera frame. WuWa has
                    # a separate continuously running capture worker.
                    time.sleep(0.035 if self.action in PULSED["wuthering"] else 0.005)
                    if not sustain():
                        break
                    struct.pack_into("<q", self.signal, 24, time.perf_counter_ns())
            finally:
                struct.pack_into("<q", self.signal, 24, 0)
        elevated = self.result.result()
        self.sent_ns = struct.unpack_from("<q", self.signal, 16)[0]
        self.tap_count = struct.unpack_from("<i", self.signal, 4)[0]
        return Receipt(
            frame.session_id, frame.frame_id, self.action, time.perf_counter_ns(), elevated
        )

    def final_progress(self):
        """Sample the existing native counters only after the helper has stopped."""
        if self.signal.closed or not self.result.done() or self.signal[0] != 2:
            return None
        return (
            struct.unpack_from("<q", self.signal, 16)[0],
            struct.unpack_from("<i", self.signal, 4)[0],
        )

    @property
    def unpressed(self):
        """Read native evidence before closing the mapping, never while emitting."""
        if self.signal.closed:
            return False
        if self.signal[0] != 2:
            return True
        return (
            self.result.done()
            and struct.unpack_from("<q", self.signal, 16)[0] == 0
            and struct.unpack_from("<i", self.signal, 4)[0] == 0
        )

    def close(self):
        if self.signal.closed:
            return
        if self.signal[0] != 2:
            self.signal[0] = 3
        self.worker.shutdown(wait=True)
        self.signal.close()
        self.frame = None
