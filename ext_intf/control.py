"""04-A: foreground-only, bounded one-shot actions based on a recent frame."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

import pywintypes
import win32api
import win32con
import win32event
import win32gui
import win32process
import win32security
from win32com.shell import shell, shellcon

from .frame_capture import Frame, _geometry, _identity
from .launch import LaunchError, Profile
from .window_manager import WindowInfo, WindowManager
from .reference import client_point, is_scaled, model_view, target_matches


def integrity(pid: int) -> int:
    """Windows mandatory integrity RID. Typical normal/elevated values are 8192/12288."""
    process = win32api.OpenProcess(0x1000, False, pid)
    try:
        token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        try:
            sid, _ = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)
            return sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1)
        finally:
            token.Close()
    finally:
        process.Close()


def permissions(pid: int) -> dict:
    own = integrity(os.getpid())
    try:
        target = integrity(pid)
    except pywintypes.error as exc:
        if exc.winerror != 5:
            raise
        target = None
    return dict(
        controller_integrity=own,
        target_integrity=target,
        needs_elevation=None if target is None else target > own,
    )


FIELD_GAMES = ("genshin", "wuthering", "nte")
# Combat-only gestures, available solely to a bound, pre-armed loop.
WU_FLURRIES = ("wu_flurry", "wu_advance", "wu_return", "wu_strafe_left", "wu_strafe_right")
WU_PREPARED = (
    "wu_charge",
    "wu_sustain",
    "wu_lock",
    "wu_pair",
    "wu_series",
    "wu_link",
    *WU_FLURRIES,
)
SP_POINTS = frozenset(
    {
        (960, 765),
        (665, 236),
        (366, 236),
        (384, 614),
        (707, 560),
        (991, 560),
        (1275, 560),
        (1465, 987),
        (1495, 990),
    }
)
SP_MENU = (
    "sp_sweep_left",
    "sp_sweep_right",
    "sp_step",
    "sp_backstep",
    "sp_trim_left",
    "sp_trim_right",
    "field_guide",
    "field_walk",
    "field_interact",
    "field_burst",
    "field_left",
    "field_right",
)
PULSED = {
    "silverpalace": ("sp_heat", "sp_heavy", "sp_normals"),
    "wuthering": WU_PREPARED,
    "nte": ("nte_chain", "nte_extend"),
    "genshin": ("gi_pair", "gi_triple", "gi_series", "gi_charge"),
}
PULSED_ACTIONS = frozenset(op for group in PULSED.values() for op in group)
FIELD_COMBAT = (
    "field_heavy",
    "field_echo",
    "field_1",
    "field_2",
    "field_3",
    "field_4",
    "field_skill",
    "field_attack",
    "field_burst",
)
GENSHIN_KEYS = ("genshin_events", "genshin_pass")
FIELD_KEYS = (
    *FIELD_COMBAT,
    *GENSHIN_KEYS,
    "nte_guide",
    "nte_lock",
    "nte_step",
    "field_left",
    "field_right",
    "field_guide",
    "field_map",
    "field_interact",
    "field_walk",
    "field_back",
    "field_fine_left",
    "field_fine_right",
)
_ZZZ_KEYS = (
    "zzz_benefits",
    "f1",
    "f2",
    "f3",
    "map",
    "interact",
    "zzz_hold_attack",
    "zzz_ultimate",
    "zzz_hold_dodge",
    "zzz_next",
    "zzz_special",
    "zzz_tap_attack",
)


@dataclass(frozen=True)
class Command:
    """An operation bound to a single frame, never to a desktop coordinate."""

    session_id: str
    frame_id: int
    captured_ns: int
    origin: str
    operation: str
    box_client: tuple[int, int, int, int] | None = None

    @classmethod
    def for_frame(cls, frame, operation, box_client=None):
        return cls(
            frame.session_id,
            frame.frame_id,
            frame.captured_ns,
            frame.origin,
            operation,
            tuple(box_client) if box_client is not None else None,
        )

    def point(self, frame):
        if self.origin != "WGC" or frame.origin != "WGC":
            raise LaunchError("REPLAY_FRAME", "回放不能驱动实际输入。")
        if (self.session_id, self.frame_id, self.captured_ns) != (
            frame.session_id,
            frame.frame_id,
            frame.captured_ns,
        ):
            raise LaunchError("STALE_FRAME", "指令与依据帧不匹配。")
        if self.operation in PULSED.get(frame.window.game, ()) and self.box_client is None:
            return None
        if (
            self.operation
            in (
                *SP_MENU,
                "escape",
                "f4",
                "guide_down",
                "guide_up",
                "wu_events_down",
                "wu_bag_tabs_down",
                "wu_reward_down",
                *_ZZZ_KEYS,
                *FIELD_KEYS,
            )
            and self.box_client is None
        ):
            return None
        box = self.box_client
        if (
            self.operation != "click_element"
            or not frame.window.client_size
            or not box
            or len(box) != 4
            or any(type(x) is not int for x in box)
        ):
            raise LaunchError("INVALID_ACTION", "指令或元素区域无效。")
        l, t, r, b = box
        w, h = getattr(frame, "reference_size", None) or frame.window.client_size
        if not (0 <= l < r <= w and 0 <= t < b <= h):
            raise LaunchError("INVALID_ACTION", "元素区域超出客户区。")
        return (l + r) // 2, (t + b) // 2


@dataclass(frozen=True)
class Receipt:
    session_id: str
    frame_id: int
    action: str
    completed_ns: int
    elevated_helper: bool
    state: str = "SENT"


_EXIT = {
    10: "INVALID_ACTION",
    11: "STALE_WINDOW",
    12: "WINDOW_MOVING",
    13: "NOT_FOREGROUND",
    14: "STALE_FRAME",
    15: "INPUT_BUSY",
    16: "POINT_BLOCKED",
    17: "INPUT_REJECTED",
    18: "RELEASE_FAILED",
    19: "FOCUS_LOST_AFTER_SEND",
    20: "ACTION_DENIED",
    21: "HELPER_FAILED",
    22: "LAYOUT_CHANGED",
}


class InputController:
    """Explicit foreground requests are separate from one-shot game inputs."""

    silver_daily = False

    def __init__(self, profile: Profile, *, allow_elevation=False, backend=None):
        self._profile = profile
        self._wm = WindowManager(profile, backend)
        self._allow_elevation = allow_elevation
        self._folder = None
        self._used = set()
        self._focus_changed_ns = 0

    def __enter__(self):
        # Compile without privileges. Only the narrow native executable can request runas.
        framework = Path(win32api.GetWindowsDirectory()) / "Microsoft.NET/Framework64/v4.0.30319"
        source = Path(__file__).with_name("native") / "InputOnce.cs"
        self._folder = TemporaryDirectory(prefix="GameAutomation-")
        self._exe = Path(self._folder.name) / "GameAutomation.InputOnce.exe"
        try:
            build = subprocess.run(
                [
                    str(framework / "csc.exe"),
                    "/nologo",
                    "/noconfig",
                    "/platform:x64",
                    *(
                        ["/define:SP_DAILY"]
                        if self.silver_daily and self._profile.game == "silverpalace"
                        else []
                    ),
                    "/target:winexe",
                    f"/reference:{framework / 'System.dll'}",
                    f"/reference:{framework / 'System.Core.dll'}",
                    f"/out:{self._exe}",
                    str(source.resolve()),
                ],
                cwd=self._folder.name,
                capture_output=True,
                timeout=20,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if build.returncode:
                raise LaunchError("BUILD_FAILED", build.stdout.decode(errors="replace"))
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args):
        if self._folder:
            self._folder.cleanup()
            self._folder = None

    def _invoke(self, args, elevate):
        if not self._folder:
            raise LaunchError("CONTROL_CLOSED", "请在 with InputController(...) 中使用输入接口。")
        try:
            result = shell.ShellExecuteEx(
                lpFile=str(self._exe),
                lpDirectory=str(self._exe.parent),
                lpVerb="runas" if elevate else "open",
                lpParameters=subprocess.list2cmdline(args),
                fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
                nShow=win32con.SW_HIDE,
            )
        except pywintypes.error as exc:
            if exc.winerror == 1223:
                raise LaunchError("CANCELLED", "用户取消了管理员授权。") from exc
            raise
        handle = result.get("hProcess")
        if not handle:
            raise LaunchError("INPUT_UNCERTAIN", "没有输入进程句柄，请先检查当前画面。")
        try:
            # The helper checks its own deadline before sending. Do not kill it mid-key.
            if win32event.WaitForSingleObject(handle, 10000) != win32event.WAIT_OBJECT_0:
                raise LaunchError("INPUT_UNCERTAIN", "输入回执超时，请先重新观察，勿重试。")
            return win32process.GetExitCodeProcess(handle)
        finally:
            handle.Close()

    def escape(self, frame: Frame) -> Receipt:
        return self._send(frame, "escape", 0, 0)

    def _scaled_game(self, frame: Frame) -> bool:
        return (
            self._profile.game == frame.window.game
            and frame.window.game in ("silverpalace", "starrail", "zzz", *FIELD_GAMES)
            and is_scaled(frame)
        )

    def perform(self, frame: Frame, command: Command) -> Receipt:
        """Translate one bounded decision. Existing foreground/age checks still apply."""
        point = command.point(frame)
        if command.operation in PULSED_ACTIONS:
            raise LaunchError("ACTION_DENIED", "连续战斗手势必须由预热控制器复核。")
        if point is not None:
            return self.reviewed_click(frame, *point)
        if command.operation.startswith("sp_") and self._profile.game != "silverpalace":
            raise LaunchError("ACTION_DENIED", "白银之城专用动作不可跨游戏发送。")
        if self._profile.game == "silverpalace" and command.operation in SP_MENU:
            if (
                frame.window.game != "silverpalace"
                or not model_view(frame)
                or frame.window.window_mode != "fullscreen_like"
            ):
                raise LaunchError("ACTION_DENIED", "白银之城练习要求全屏参考画面。")
            return self._send(frame, command.operation, 0, 0)
        if command.operation in FIELD_KEYS:
            if (
                self._profile.game not in FIELD_GAMES
                or self._profile.game != frame.window.game
                or (
                    command.operation in ("nte_guide", "nte_lock", "nte_step")
                    and self._profile.game != "nte"
                )
                or (command.operation in GENSHIN_KEYS and self._profile.game != "genshin")
                or (
                    self._profile.game == "wuthering"
                    and command.operation
                    in ("field_4", "field_back", "field_fine_left", "field_fine_right")
                )
                or (self._profile.game in ("genshin", "nte") and command.operation == "field_echo")
                or frame.window.window_mode != "fullscreen_like"
                or not model_view(frame)
            ):
                raise LaunchError("ACTION_DENIED", "游戏或战斗布局不匹配。")
            return self._send(frame, command.operation, 0, 0)
        if command.operation in _ZZZ_KEYS:
            if (
                self._profile.game != "zzz"
                or frame.window.window_mode != "fullscreen_like"
                or not model_view(frame)
            ):
                raise LaunchError("ACTION_DENIED", "仅限绝区零全屏快捷键。")
            return self._send(frame, command.operation, 0, 0)
        if command.operation in ("wu_events_down", "wu_bag_tabs_down", "wu_reward_down"):
            if (
                self._profile.game != "wuthering"
                or frame.window.game != "wuthering"
                or frame.window.window_mode != "fullscreen_like"
                or not model_view(frame)
            ):
                raise LaunchError("ACTION_DENIED", "仅支持鸣潮全屏滚动。")
            if command.operation == "wu_reward_down":
                return self._send(frame, command.operation, 0, 0)
            x = 76 if command.operation == "wu_bag_tabs_down" else 260
            return self._send(frame, command.operation, *client_point(frame, x, 678))
        if command.operation in ("guide_down", "guide_up"):
            if (
                self._profile.game != "starrail"
                or frame.window.window_mode != "fullscreen_like"
                or (frame.window.client_size != (1920, 1080) and not self._scaled_game(frame))
            ):
                raise LaunchError("ACTION_DENIED", "仅支持星铁全屏指南分类滚动。")
            return self._send(frame, command.operation, *client_point(frame, 448, 675))
        return self.escape(frame) if command.operation == "escape" else self.f4(frame)

    def f4(self, frame: Frame) -> Receipt:
        """Single unmodified F4. Caller must verify the scene and actual key binding."""
        return self._send(frame, "f4", 0, 0)

    def click(self, frame: Frame, x: int, y: int) -> Receipt:
        if type(x) is not int or type(y) is not int:
            raise ValueError("点击坐标须为客户区整数像素。")
        return self._send(frame, "click", *client_point(frame, x, y))

    def reviewed_click(self, frame: Frame, x: int, y: int) -> Receipt:
        """Single reviewed click on an approved fullscreen game layout."""
        if self._profile.game == "silverpalace" and (x, y) not in SP_POINTS:
            if not self.silver_daily:
                raise LaunchError("ACTION_DENIED", "练习入口不支持该点击位置。")
            from apps.silverpalace.circuit import EXTRA_POINTS

            if (x, y) not in EXTRA_POINTS.values():
                raise LaunchError("ACTION_DENIED", "每日不支持该点击位置。")
        if (
            self._profile.game not in ("silverpalace", "starrail", "zzz", *FIELD_GAMES)
            or frame.window.window_mode != "fullscreen_like"
            or (frame.window.client_size != (1920, 1080) and not self._scaled_game(frame))
        ):
            raise LaunchError("ACTION_DENIED", "示范点击只适用于已核对的全屏布局。")
        if type(x) is not int or type(y) is not int:
            raise ValueError("点击坐标须为客户区整数像素。")
        return self._send(frame, "reviewed_click", *client_point(frame, x, y))

    def _check_target(self, frame: Frame, *, for_input: bool) -> WindowInfo:
        if self._profile.game != frame.window.game:
            raise LaunchError("ACTION_DENIED", "画面与控制目标不符。")
        if frame.origin != "WGC":
            raise LaunchError("REPLAY_FRAME", "回放帧仅用于离线分析，不能作为输入依据。")
        if self._profile.game in (
            "silverpalace",
            "starrail",
            "zzz",
            *FIELD_GAMES,
        ) and not model_view(frame):
            raise LaunchError("ACTION_DENIED", "仅允许已标准化的游戏画面。")
        if not frame.input_ready:
            raise LaunchError("DISPLAY_RECOVERING", "恢复期间的画面不能用于控制。")
        if frame.safety is not None:
            frame.safety.require_ready(frame.captured_ns)
        if for_input:
            key = frame.session_id, frame.frame_id
            if key in self._used:
                raise LaunchError("FRAME_USED", "每个依据帧只能提交一次动作。")
            self._used.add(key)
        window = frame.window
        timestamp = min(frame.received_ns, frame.captured_ns)
        if (
            timestamp < self._focus_changed_ns
            or time.perf_counter_ns() >= timestamp + 3_000_000_000
        ):
            raise LaunchError("STALE_FRAME", "画面已过期或早于焦点切换，请重新采集。")
        if not self._wm.is_valid(window):
            raise LaunchError("STALE_WINDOW", "输入目标已更换。")
        current = self._wm.get_info()
        if _identity(window) != _identity(current):
            raise LaunchError("STALE_WINDOW", "主窗口已更换。")
        if current.display_key != window.display_key:
            if frame.safety is not None:
                frame.safety.pause("LAYOUT_CHANGED")
            raise LaunchError("LAYOUT_CHANGED", "显示布局已变更，丢弃本次操作。")
        if for_input and not (window.is_foreground and current.is_foreground):
            raise LaunchError("NOT_FOREGROUND", "目标不在前台，停止输入。")
        if (
            not current.client_size
            or current.is_minimized
            or window.is_minimized
            or _geometry(current) != _geometry(window)
        ):
            raise LaunchError("WINDOW_MOVING", "客户区或缩放已改变。")
        return current

    def request_foreground(self, frame: Frame, *, via_helper=False) -> WindowInfo:
        """Ask Windows once for this verified window. Never send a key or restore a window."""
        target = self._check_target(frame, for_input=False)
        if target.is_foreground:
            return target
        try:
            if via_helper:
                is_hyp = self._profile.game in (
                    "zzz_launcher",
                    "nte_launcher",
                ) and target.client_size in ((1280, 720), (2240, 1260))
                publisher = (
                    self._profile.game == "wuthering_launcher"
                    and target.client_size == (2289, 1372)
                    and target.window_class.startswith("HwndWrapper[launcher_main;;")
                )
                sp_launcher = (
                    self._profile.game == "silverpalace_launcher"
                    and target.client_size == (2268, 1288)
                )
                if not (is_hyp or publisher or sp_launcher) and (
                    self._profile.game not in ("silverpalace", "starrail", "zzz", *FIELD_GAMES)
                    or (target.client_size != (1920, 1080) and not self._scaled_game(frame))
                    or target.window_mode != "fullscreen_like"
                ):
                    raise LaunchError("ACTION_DENIED", "焦点助手仅适用于已验证的全屏实例。")
                self._invoke_target(frame, target, "focus", 0, 0)
            else:
                win32gui.SetForegroundWindow(target.hwnd)
            # A successful API return alone does not prove the right window is now active.
            deadline = time.monotonic() + 0.5
            while True:
                current = self._check_target(frame, for_input=False)
                if current.is_foreground:
                    return current
                if time.monotonic() >= deadline:
                    raise LaunchError("NOT_FOREGROUND", "未确认目标游戏进入前台，停止输入。")
                time.sleep(0.05)
        except pywintypes.error as exc:
            raise LaunchError("NOT_FOREGROUND", "Windows 无法切换或确认游戏前台窗口。") from exc
        finally:
            self._focus_changed_ns = time.perf_counter_ns()

    def _send(self, frame, action, x, y):
        if getattr(frame, "reference_size", None) is not None and not self._scaled_game(frame):
            raise LaunchError("ACTION_DENIED", "此游戏尚未校准缩放后的操作。")
        current = self._check_target(frame, for_input=True)
        return self._invoke_target(frame, current, action, x, y)

    def activate_genshin_entry(self, frame):
        """Focus this confirmed login window, never click through an overlay."""
        self._activate_genshin(frame, "genshin_entry_focus")

    def activate_genshin_guide(self, frame):
        """Only for the held guide after the local IA has recognized its page twice."""
        self._activate_genshin(frame, "genshin_guide_focus")

    def _activate_genshin(self, frame, operation):
        target = self._check_target(frame, for_input=False)
        if (
            self._profile.game != "genshin"
            or not model_view(frame)
            or target.window_mode != "fullscreen_like"
            or not target_matches(target, self._profile.monitor)
        ):
            raise LaunchError("ACTION_DENIED", "原神窗口不匹配")
        if not target.is_foreground:
            try:
                self._invoke_target(frame, target, operation, 0, 0)
            finally:
                self._focus_changed_ns = time.perf_counter_ns()

    def activate_nte_entry(self, frame):
        """Activate only the uncovered fixed top strip of the NTE login screen."""
        target = self._check_target(frame, for_input=False)
        if (
            self._profile.game != "nte"
            or not model_view(frame)
            or target.window_mode != "fullscreen_like"
        ):
            raise LaunchError("ACTION_DENIED", "异环登录页窗口不匹配")
        if not target.is_foreground:
            try:
                self._invoke_target(frame, target, "nte_entry_focus", 0, 0)
            finally:
                self._focus_changed_ns = time.perf_counter_ns()

    def activate_rail_entry(self, frame):
        """Only after confirming the game's entry prompt on two fresh frames."""
        target = self._check_target(frame, for_input=False)
        if (
            self._profile.game != "starrail"
            or not model_view(frame)
            or target.window_mode != "fullscreen_like"
            or not target_matches(target, self._profile.monitor)
        ):
            raise LaunchError("ACTION_DENIED", "星铁登录页窗口不匹配")
        if not target.is_foreground:
            try:
                return self._invoke_target(frame, target, "rail_entry_focus", 0, 0)
            finally:
                self._focus_changed_ns = time.perf_counter_ns()

    def activate_wu_entry(self, frame):
        """Use only after confirming the WuWa entry page on fresh frames."""
        target = self._check_target(frame, for_input=False)
        if (
            self._profile.game != "wuthering"
            or not model_view(frame)
            or target.window_mode != "fullscreen_like"
            or not target_matches(target, self._profile.monitor)
        ):
            raise LaunchError("ACTION_DENIED", "鸣潮登录页窗口不匹配")
        if not target.is_foreground:
            try:
                return self._invoke_target(frame, target, "wu_entry_focus", 0, 0)
            finally:
                self._focus_changed_ns = time.perf_counter_ns()

    def manage_window(self, expected, action):
        """One narrowly scoped lifecycle operation, also checked inside the helper."""
        if not (
            (self._profile.game == "zzz" and action in ("place_zzz", "close_zzz"))
            or (self._profile.game == "silverpalace" and action == "close_field")
            or (self._profile.game in FIELD_GAMES and action in ("place_field", "close_field"))
        ):
            raise LaunchError("ACTION_DENIED", "不支持的窗口管理请求。")
        current = self._wm.get_info()
        if _identity(current) != _identity(expected) or not current.client_size:
            raise LaunchError("INSTANCE_CHANGED", "游戏实例已更换。")
        if current.display_key != expected.display_key or _geometry(current) != _geometry(expected):
            raise LaunchError("LAYOUT_CHANGED", "显示器或游戏窗口已变化。")
        self._invoke_checked(current, action, 0, 0, time.perf_counter_ns() + 3_000_000_000)

    def _invoke_target(self, frame, current, action, x, y):
        deadline = min(frame.received_ns, frame.captured_ns) + 3_000_000_000
        elevated = self._invoke_checked(current, action, x, y, deadline, frame.safety)
        return Receipt(frame.session_id, frame.frame_id, action, time.perf_counter_ns(), elevated)

    def _invoke_checked(self, current, action, x, y, deadline, safety=None, *, warm=None):
        pulsed = warm is not None and action in PULSED.get(self._profile.game, ())
        if action in PULSED_ACTIONS and not pulsed:
            raise LaunchError("ACTION_DENIED", "连续输入仅限对应游戏的预热战斗动作。")
        levels = permissions(current.pid)
        need = levels["needs_elevation"]
        if need is None:
            raise LaunchError("INTEGRITY_UNKNOWN", "无法确认目标权限，未发送。")
        if need and not self._allow_elevation:
            raise LaunchError("NEED_ELEVATION", "当前权限低于目标，未发送。")
        elevated = need or levels["controller_integrity"] >= 0x3000
        if elevated:
            width, height = current.client_size
            game = self._profile.game
            exe = self._profile.executable.name.lower()
            launcher = (
                game == "zzz_launcher"
                and exe == "hyp.exe"
                and current.window_class == "Qt51517QWindowIcon"
                and current.client_size in ((1280, 720), (2240, 1260))
                and (
                    action == "focus"
                    or (
                        action == "click"
                        and 0.805 <= x / width <= 0.848
                        and 0.858 <= y / height <= 0.896
                    )
                )
            )
            launcher = launcher or (
                game == "wuthering_launcher"
                and exe == "launcher_main.exe"
                and current.window_class.startswith("HwndWrapper[launcher_main;;")
                and (width, height) == (2289, 1372)
                and (
                    action == "focus"
                    or (action == "click" and 1900 <= x <= 2040 and 1200 <= y <= 1235)
                )
            )
            launcher = launcher or (
                game == "nte_launcher"
                and exe == "ntegame.exe"
                and current.window_class == "Qt51517QWindowOwnDC"
                and (width, height) in ((2240, 1260), (1280, 720))
                and (
                    action == "focus"
                    or (
                        action == "click"
                        and 0.855 <= x / width <= 0.91
                        and 0.865 <= y / height <= 0.90
                    )
                )
            )
            rail = game == "starrail" and exe == "starrail.exe"
            zzz = (
                game == "zzz"
                and exe == "zenlesszonezero.exe"
                and current.client_size in ((1920, 1080), (3840, 2160))
                and current.window_mode == "fullscreen_like"
                and action in ("escape", "focus", "click", "reviewed_click", *_ZZZ_KEYS)
            )
            lifecycle = (
                game == "zzz"
                and exe == "zenlesszonezero.exe"
                and action in ("place_zzz", "close_zzz")
            )
            field = (
                game in FIELD_GAMES
                and (
                    (
                        game == "nte"
                        and exe == "htgame.exe"
                        and current.window_class == "UnrealWindow"
                        and action != "field_echo"
                    )
                    or (
                        game == "genshin"
                        and exe == "yuanshen.exe"
                        and current.window_class == "UnityWndClass"
                    )
                    or (
                        game == "wuthering"
                        and exe == "client-win64-shipping.exe"
                        and current.window_class == "UnrealWindow"
                        and action != "field_4"
                    )
                )
                and (
                    action in ("close_field", "place_field")
                    or (
                        current.client_size in ((1920, 1080), (3840, 2160))
                        and current.window_mode == "fullscreen_like"
                        and (
                            pulsed
                            or action in ("escape", "focus", "reviewed_click", *FIELD_KEYS)
                            or (game == "nte" and action == "nte_entry_focus")
                            or (
                                game == "genshin"
                                and action in ("genshin_entry_focus", "genshin_guide_focus")
                            )
                            or (
                                game == "wuthering"
                                and action
                                in (
                                    "wu_entry_focus",
                                    "wu_events_down",
                                    "wu_bag_tabs_down",
                                    "wu_reward_down",
                                )
                            )
                        )
                    )
                )
            )
            launcher = launcher or (
                game == "silverpalace_launcher"
                and exe == "silverpalacelauncherglobal.exe"
                and current.window_class == "Qt693QWindowOwnDCIcon"
                and (width, height) == (2268, 1288)
                and (action == "focus" or (action == "click" and (x, y) == (1955, 1032)))
            )
            field = field or (
                game == "silverpalace"
                and exe == "silverpalaceclient-win64-shipping.exe"
                and current.window_class == "UnrealWindow"
                and (
                    action == "close_field"
                    or (
                        current.client_size in ((1920, 1080), (3840, 2160))
                        and current.window_mode == "fullscreen_like"
                        and (pulsed or action in ("escape", "focus", "reviewed_click", *SP_MENU))
                    )
                )
            )
            if (
                not field
                and not launcher
                and not ((rail or zzz or lifecycle) and current.window_class == "UnityWndClass")
            ):
                raise LaunchError("ACTION_DENIED", "未核对的游戏或操作，禁止提权输入。")
            if (
                action == "click"
                and not launcher
                and not (width * 0.35 <= x <= width * 0.65 and y >= height * 0.82)
            ):
                raise LaunchError("ACTION_DENIED", "提权点击仅限进入画面的下方中央区域。")
        layout = ";".join(
            ",".join(map(str, (name, int(primary), *bounds)))
            for name, primary, bounds in current.display_layout
        )
        args = [
            action,
            current.pid,
            current.hwnd,
            current.thread_id,
            round(current.process_started * 1000),
            self._profile.executable,
            current.window_class,
            *current.client_rect[:2],
            *current.client_size,
            current.dpi,
            deadline // 1_000_000,
            layout,
            x,
            y,
        ]
        if warm is not None:
            if not (
                (self._profile.game == "zzz" and action in _ZZZ_KEYS and action.startswith("zzz_"))
                or pulsed
                or (self._profile.game in FIELD_GAMES and action in FIELD_COMBAT)
            ):
                raise LaunchError("ACTION_DENIED", "预热仅限固定战斗操作。")
            args.append(warm)
        code = self._invoke([str(a) for a in args], need)
        if code:
            if code == 22 and safety is not None:
                safety.pause("LAYOUT_CHANGED")
            raise LaunchError(
                _EXIT.get(code, "INPUT_UNCERTAIN"),
                f"单次输入未获完整回执（{code}），请重新核对状态。",
            )
        return elevated
