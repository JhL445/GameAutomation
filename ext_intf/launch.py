"""Manage game profiles, launch, attach, verify and stop games on Windows."""

from __future__ import annotations

import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event

import yaml

import version_manager

TEMPLATES = Path(__file__).resolve().parents[1] / "profiles"
PROFILES = TEMPLATES.parent / ".local" / "profiles"


def profile_ids():
    """Local profiles override shipped examples without altering versioned files."""
    return sorted({p.stem for folder in (TEMPLATES, PROFILES) for p in folder.glob("*.yaml")})


class LaunchError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Profile:
    game: str
    executable: Path
    window_class: str
    monitor: str
    unity_monitor: int | str
    timeout_seconds: int
    name: str = ""
    subtitle: str = ""
    mode: str = "direct"
    launcher: Path | None = None
    steam_app_id: int | None = None
    placement: str = "unity"
    order: int = 100
    icon: Path | None = None
    restore_primary_on_exit: bool = False

    def manual(self) -> Profile:
        """Use ordinary game startup without a Unity monitor flag, then check the primary."""
        from dataclasses import replace

        return replace(self, monitor="primary", unity_monitor="auto", placement="window")


def profile_path(game: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_]+", game):
        raise LaunchError("INVALID_GAME", "游戏 ID 只能含小写字母、数字和下划线。")
    path = PROFILES / f"{game}.yaml"
    # Path.is_reserved() was deprecated in Python 3.13, used by the capture venv.
    reserved = (
        os.path.isreserved(path.name) if hasattr(os.path, "isreserved") else path.is_reserved()
    )
    if reserved:
        raise LaunchError("INVALID_GAME", "请更换 Windows 保留的文件名。")
    return path


def load_profile(game: str) -> Profile:
    path = profile_path(game)
    if not path.is_file():
        path = TEMPLATES / path.name
    if not path.is_file():
        raise LaunchError("NO_PROFILE", f"找不到配置文件 {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        for field in ("executable", "launcher", "icon"):
            if data.get(field) is not None:
                data[field] = Path(data[field])
        p = Profile(game=game, **data)
        validate(p)
        return p
    except (ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        raise LaunchError("INVALID_PROFILE", f"{path.name} 配置有误：{exc}") from exc


def validate(p: Profile) -> None:
    if type(p.restore_primary_on_exit) is not bool:
        raise ValueError("restore_primary_on_exit 应为布尔值")
    if p.mode not in ("direct", "steam", "launcher") or p.placement not in ("unity", "window"):
        raise ValueError("不支持此启动方式或显示策略")
    if (
        not isinstance(p.executable, Path)
        or not p.executable.is_absolute()
        or p.executable.suffix.lower() != ".exe"
    ):
        raise ValueError("请填写游戏主程序 EXE 的绝对路径")
    if p.mode == "launcher" and (
        not p.launcher
        or not p.launcher.is_absolute()
        or p.launcher.suffix.lower() != ".exe"
        or p.launcher == p.executable
    ):
        raise ValueError("请单独填写官方启动器 EXE 的绝对路径")
    if p.mode == "steam" and (type(p.steam_app_id) is not int or not 0 < p.steam_app_id < 2**32):
        raise ValueError("Steam App ID 应为正整数")
    if p.mode != "direct" and p.placement == "unity":
        raise ValueError("Unity 启动参数仅适用于直接启动")
    if not isinstance(p.window_class, str) or not p.window_class:
        raise ValueError("请填写窗口类名，自动识别请使用 *")
    if not isinstance(p.name, str) or not isinstance(p.subtitle, str) or type(p.order) is not int:
        raise ValueError("名称、说明或排序格式错误")
    if not re.fullmatch(r"primary|secondary|DISPLAY[1-9]\d*", p.monitor):
        raise ValueError("monitor 应为 primary、secondary 或 DISPLAY 加编号")
    if p.unity_monitor != "auto" and (type(p.unity_monitor) is not int or p.unity_monitor < 1):
        raise ValueError("unity_monitor 应为 auto 或正整数")
    if type(p.timeout_seconds) is not int or not 5 <= p.timeout_seconds <= 600:
        raise ValueError("等待时间须为 5 至 600 秒")


def save_profile(p: Profile, *, create=False) -> None:
    path = profile_path(p.game)
    validate(p)
    if create and (TEMPLATES / path.name).exists():
        raise FileExistsError(p.game)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        k: str(v) if isinstance(v, Path) else v
        for k, v in asdict(p).items()
        if k != "game" and v is not None
    }
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    file = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(file.name)
    try:
        with file:
            file.write(body.encode("utf-8"))
        if create:
            tmp.rename(path)  # Windows refuses to overwrite an existing ID.
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class Display:
    device: str
    primary: bool
    bounds: Rect
    unity_index: int


@dataclass(frozen=True)
class Window:
    hwnd: int
    bounds: Rect
    minimized: bool = False


def select_display(displays: list[Display], selector: str) -> Display:
    if selector in ("primary", "secondary"):
        choices = [d for d in displays if d.primary == (selector == "primary")]
    else:
        choices = [d for d in displays if d.device == selector]
    if not choices:
        raise LaunchError("DISPLAY_MISSING", f"没有找到目标显示器 {selector}，请检查扩展屏幕。")
    if len(choices) > 1:
        raise LaunchError("AMBIGUOUS_DISPLAY", "有多个候选屏幕，请在配置中填写具体 DISPLAY 编号。")
    return choices[0]


def window_display(rect: Rect, displays: list[Display]) -> Display | None:
    def overlap(d: Display) -> int:
        l, t, r, b = d.bounds
        width = min(r, rect[2]) - max(l, rect[0])
        height = min(b, rect[3]) - max(t, rect[1])
        return max(0, width) * max(0, height)

    areas = [(d, overlap(d)) for d in displays]
    largest = max((a for _, a in areas), default=0)
    found = [d for d, a in areas if a == largest and a > 0]
    return found[0] if len(found) == 1 else None


class Manager:
    """A call returns a snapshot. Call status again for fresh window geometry."""

    def __init__(self, profile: Profile, backend=None, *, advance_wuthering=False):
        self.advance_wuthering = advance_wuthering
        if backend is None:
            from . import windows as backend
        self.p = profile
        self.os = backend
        self.on_state = None
        self.launcher_review = None

    @classmethod
    def for_display(
        cls, profile: Profile, monitor: str = "primary", backend=None, *, advance_wuthering=False
    ) -> Manager:
        """Scope launch, status and attach to one screen without saving the selection."""
        from dataclasses import replace

        if monitor == "primary":
            scoped = profile.manual()
        elif re.fullmatch(r"secondary|DISPLAY[1-9]\d*", monitor):
            scoped = replace(profile, monitor=monitor, unity_monitor="auto")
        else:
            raise LaunchError("INVALID_DISPLAY", "请使用 primary、secondary 或 DISPLAY 加编号。")
        return cls(scoped, backend, advance_wuthering=advance_wuthering)

    def _plan(self, displays: list[Display]) -> tuple[Display, list[str]]:
        target = select_display(displays, self.p.monitor)
        if self.p.mode == "steam":
            return target, ["-applaunch", str(self.p.steam_app_id)]
        if self.p.placement == "window":
            return target, []
        index = self.p.unity_monitor
        if index == "auto":
            index = target.unity_index
        if not 1 <= index <= len(displays):
            raise LaunchError("INVALID_INDEX", "指定的 Unity 编号超过当前屏幕范围。")
        return target, ["-monitor", str(index)]

    def _observe(self, pid: int, displays: list[Display], target: Display) -> dict:
        win = self.os.find_window(pid, self.p.window_class)
        fields = dict(pid=pid, target=target.device)
        if not win:
            return dict(fields, state="WAITING_WINDOW")
        if win.minimized:
            return dict(fields, state="MINIMIZED", hwnd=win.hwnd)
        actual = window_display(win.bounds, displays)
        device = actual.device if actual else None
        state = "ON_TARGET" if actual == target else "WRONG_DISPLAY" if actual else "OFFSCREEN"
        return dict(fields, state=state, actual=device, **asdict(win))

    def status(self, *, include_window: bool = False) -> dict:
        """Keep basic polling cheap; optional details reuse the selected PID and HWND."""
        displays = self.os.displays()
        pid = self.os.find_pid(self.p.executable)
        try:
            target = select_display(displays, self.p.monitor)
        except LaunchError as exc:
            return dict(state=exc.code, pid=pid, message=str(exc))
        if pid is None:
            return {"state": "NOT_RUNNING", "target": target.device}
        result = self._observe(pid, displays, target)
        if include_window and result.get("hwnd"):
            from .window_manager import WindowManager

            try:
                info = WindowManager(self.p, self.os).inspect(pid, result["hwnd"], displays)
                # Never publish a stale monitor classification beside a newer rectangle.
                if info.window_rect != result.get("bounds") or info.is_minimized != (
                    result["state"] == "MINIMIZED"
                ):
                    raise LaunchError("WINDOW_MOVING", "窗口位置正在变化，请重新读取。")
                result["window"] = asdict(info)
            except LaunchError as exc:
                if exc.code in ("STALE_WINDOW", "WINDOW_MOVING"):
                    return dict(
                        state="WAITING_WINDOW", pid=pid, target=target.device, message=str(exc)
                    )
                result["window_error"] = str(exc)
        return result

    def close(self, *, expected_pid: int | None = None) -> dict:
        """Terminate only the configured game, even if a display is disconnected."""
        pid = self.os.find_pid(self.p.executable)
        if pid is None:
            return dict(state="NOT_RUNNING", action="none")
        if expected_pid is not None and expected_pid != pid:
            raise LaunchError("INSTANCE_CHANGED", "游戏已重新启动，请核对新实例。")
        try:
            self.os.terminate(pid, self.p.executable)
        except LaunchError as exc:
            if (
                self.p.game not in ("zzz", "genshin", "wuthering", "nte", "silverpalace")
                or exc.code != "ACCESS_DENIED"
            ):
                raise
            from .zzz_launch import manage

            manage(self.p, pid, "close_zzz" if self.p.game == "zzz" else "close_field")
        return dict(state="CLOSED", action="terminated", pid=pid)

    def launch(self, *, dry_run: bool = False, cancel: Event | None = None) -> dict:
        with self.os.launch_lock(self.p.game):
            displays = self.os.displays()
            target, args = self._plan(displays)
            if not self.p.executable.is_file():
                raise LaunchError("EXE_MISSING", f"未找到游戏文件 {self.p.executable}")
            pid = self.os.find_pid(self.p.executable)
            if pid is not None and not dry_run:
                return self._wait(pid, displays, target, "attached", cancel)
            entry = self.p.executable
            if self.p.mode == "steam":
                entry = self.os.steam_executable()
            elif self.p.mode == "launcher":
                entry = self.p.launcher
            if not entry or not entry.is_file():
                raise LaunchError("LAUNCHER_MISSING", f"找不到启动入口 {entry}")
            if dry_run:
                return dict(
                    state="PLAN",
                    executable=str(self.p.executable),
                    args=args,
                    entry=str(entry),
                    mode=self.p.mode,
                    placement=self.p.placement,
                    target=asdict(target),
                    existing_pid=pid,
                    action="attach" if pid else "launch",
                )
            if cancel and cancel.is_set():
                return dict(state="WAIT_CANCELLED", action="none")
            version = None
            if self.p.game in version_manager.ADAPTERS:
                version = version_manager.check(self.p.game, self.p.executable)
                if cancel and cancel.is_set():
                    return dict(state="WAIT_CANCELLED", action="none")
                if version["update_required"] is True:
                    raise LaunchError("UPDATE_REQUIRED", version["message"])
                # The launcher or the user may have opened the game during the request.
                if self.os.displays() != displays:
                    raise LaunchError("LAYOUT_CHANGED", "检查版本期间显示器布局已变化")
                pid = self.os.find_pid(self.p.executable)
                if pid is not None:
                    return self._wait(pid, displays, target, "attached", cancel)
            if self.p.game == "nte" and self.p.mode == "launcher":
                from .nte_launch import launcher_profile

                popup = launcher_profile(self.p)
                active = self.os.find_pid(popup.executable)
                if active and self.os.find_window(active, popup.window_class):
                    return self._wait(None, displays, target, "launched", cancel)
            if self.p.game == "wuthering" and self.advance_wuthering and self.p.mode == "steam":
                from .wuthering_launch import launcher_profile

                publisher = launcher_profile(self.p)
                existing = self.os.find_pid(publisher.executable)
                if existing and self.os.find_window(existing, publisher.window_class):
                    return self._wait(None, displays, target, "launched", cancel)
            if self.p.game == "zzz" and self.p.mode == "steam":
                from .zzz_launch import launcher_profile

                hyp = launcher_profile(self.p)
                launcher_pid = self.os.find_pid(hyp.executable)
                if launcher_pid:
                    # Steam already tracks HYP while its only window is hidden in the tray.
                    # Windows Open on the same installed launcher restores that window.
                    visible = self.os.find_window(launcher_pid, hyp.window_class)
                    if not visible or visible.minimized:
                        if cancel and cancel.is_set():
                            return dict(state="WAIT_CANCELLED", action="none")
                        self.os.start(hyp.executable, [])
                    return self._wait(
                        None,
                        displays,
                        target,
                        "launched",
                        cancel,
                        tray_requested=not visible or visible.minimized,
                    )
            created = self.os.start(entry, args)
            # Steam and publisher launchers may exit or hand off to another process.
            pid = created if self.p.mode == "direct" else None
            result = self._wait(pid, displays, target, "launched", cancel)
            if version:
                result["version"] = version
            return result

    def attach(self) -> dict:
        displays = self.os.displays()
        target = select_display(displays, self.p.monitor)
        pid = self.os.find_pid(self.p.executable)
        if pid is None:
            raise LaunchError("NOT_RUNNING", "没有可关联的游戏实例。")
        return self._wait(pid, displays, target, "attached")

    def _wait(
        self,
        pid: int | None,
        displays: list[Display],
        target: Display,
        action: str,
        cancel: Event | None = None,
        *,
        tray_requested=False,
    ) -> dict:
        start = time.monotonic()
        tray_since = None
        activated = start
        deadline = start + self.p.timeout_seconds
        last_key = None
        moved = False
        watch_pending = (
            self.p.restore_primary_on_exit and not target.primary and action == "launched"
        )
        hyp_sent = False
        hyp_since = None
        restore_at = None
        if self.p.game == "nte" and self.p.mode == "launcher" and action == "launched":
            from .nte_launch import advance, launcher_profile

            hyp = launcher_profile(self.p)
        elif self.p.game == "zzz" and self.p.mode == "steam" and action == "launched":
            from .zzz_launch import advance, launcher_profile

            hyp = launcher_profile(self.p)
        elif (
            self.advance_wuthering
            and self.p.game == "wuthering"
            and self.p.mode == "steam"
            and action == "launched"
        ):
            from .wuthering_launch import advance, launcher_profile

            hyp = launcher_profile(self.p)
        else:
            hyp = None
        stable_since = start
        process_at = window_at = None
        while True:
            if cancel and cancel.is_set():
                # A task that owns a direct launch still needs its PID for cleanup.
                return dict(state="WAIT_CANCELLED", action=action, pid=pid)
            if pid is None:
                pid = self.os.find_pid(self.p.executable)
                if pid is None:
                    if time.monotonic() >= deadline:
                        return dict(state="TIMEOUT", last_state="WAITING_GAME", action=action)
                    if hyp and not hyp_sent:
                        try:
                            hyp_pid = self.os.find_pid(hyp.executable)
                        except LaunchError as exc:
                            # Tray activation can briefly expose two launcher processes.
                            # Wait for a unique owner without choosing a PID or clicking.
                            if (
                                self.p.game not in ("nte", "zzz", "wuthering")
                                or exc.code != "MULTIPLE_INSTANCES"
                                or time.monotonic() - activated >= 12
                            ):
                                raise
                            hyp_since = None
                            time.sleep(0.5)
                            continue
                        win = self.os.find_window(hyp_pid, hyp.window_class) if hyp_pid else None
                        if not win or win.minimized:
                            hyp_since = None
                            # NTE can leave a visible but iconic Qt window behind
                            # after exiting the game. It cannot supply button frames.
                            if self.p.game == "nte" and (win or restore_at is not None):
                                if self.os.displays() != displays:
                                    raise LaunchError("LAYOUT_CHANGED", "启动器等待时布局变化。")
                                if cancel and cancel.is_set():
                                    continue
                                if restore_at is None:
                                    self.os.restore_launcher(hyp_pid, win.hwnd, hyp)
                                    restore_at = time.monotonic()
                                elif time.monotonic() - restore_at >= 12:
                                    raise LaunchError("LAUNCHER_PENDING", "异环启动器仍未还原。")
                                elif time.monotonic() - restore_at >= 3 and not tray_requested:
                                    if self.os.find_pid(self.p.executable) is None:
                                        self.os.start(self.p.launcher, [])
                                        tray_requested = True
                                        activated = time.monotonic()
                            # Steam sometimes starts HYP in the tray on cold launch.
                            # Restore it once, never click an unverified game button.
                            if self.p.game == "zzz" and hyp_pid and not tray_requested:
                                if not tray_since or tray_since[0] != hyp_pid:
                                    tray_since = (hyp_pid, time.monotonic())
                                elif time.monotonic() - tray_since[1] >= 8:
                                    if self.os.displays() != displays:
                                        raise LaunchError(
                                            "LAYOUT_CHANGED", "启动器等待时布局变化。"
                                        )
                                    if (
                                        not (cancel and cancel.is_set())
                                        and self.os.find_pid(self.p.executable) is None
                                    ):
                                        self.os.start(hyp.executable, [])
                                        tray_requested = True
                                        activated = time.monotonic()
                            else:
                                tray_since = None
                        elif hyp_since is None:
                            tray_since = None
                            hyp_since = time.monotonic()
                        elif time.monotonic() - hyp_since >= 3:
                            if self.os.displays() != displays:
                                raise LaunchError("LAYOUT_CHANGED", "启动器等待时布局变化。")
                            if self.p.game == "nte":

                                def notify(label):
                                    if self.on_state:
                                        self.on_state(label, round(time.monotonic() - start, 2))

                                advance(self.p, cancel, notify=notify, review=self.launcher_review)
                                deadline = time.monotonic() + self.p.timeout_seconds
                            else:
                                advance(self.p, cancel)
                            hyp_sent = True
                    time.sleep(0.5)
                    continue
            if process_at is None:
                process_at = time.monotonic()
                if self.on_state:
                    self.on_state("PROCESS_STARTED", round(process_at - start, 2))
            if watch_pending:
                self.os.watch_display_exit(self.p, pid, target)
                watch_pending = False
            if not self.os.alive(pid):
                raise LaunchError("PROCESS_EXITED", f"进程 {pid} 在窗口就绪前退出。")
            if self.os.displays() != displays:
                raise LaunchError("LAYOUT_CHANGED", "显示器布局已变更，请重新执行 status。")
            snap = self._observe(pid, displays, target)
            now = time.monotonic()
            key = (snap["state"], snap.get("hwnd"), snap.get("bounds"))
            if window_at is None and snap.get("hwnd"):
                window_at = now
                if self.on_state:
                    self.on_state("WINDOW_FOUND", round(now - start, 2))
            if key != last_key:
                last_key, stable_since = key, now
            state = snap["state"]
            if (
                state == "WRONG_DISPLAY"
                and action == "launched"
                and not moved
                and now - stable_since >= 1.0
            ):
                try:
                    self.os.move_to_display(pid, snap["hwnd"], target)
                except LaunchError as exc:
                    if (
                        self.p.game not in ("zzz", "genshin", "wuthering", "nte", "silverpalace")
                        or target.primary
                        or exc.code != "MOVE_FAILED"
                        or len(displays) != 2
                    ):
                        raise
                    from .zzz_launch import manage

                    manage(self.p, pid, "place_zzz" if self.p.game == "zzz" else "place_field")
                moved = True
                stable_since = now
            stable_for = 0.75 if action == "attached" else 4.0
            if state == "ON_TARGET" and now - stable_since >= stable_for:
                break
            if state in {"WRONG_DISPLAY", "MINIMIZED", "OFFSCREEN"}:
                # WuWa may recreate its fullscreen surface on the secondary
                # display after the initial splash. Keep observing, never input.
                grace = 45 if self.p.game == "wuthering" and state == "WRONG_DISPLAY" else 10
                if now - stable_since >= (1 if action == "attached" else grace):
                    break
            if now >= deadline:
                snap["last_state"] = snap["state"]
                snap["state"] = "TIMEOUT"
                break
            time.sleep(0.25)
        result = dict(snap, action=action, elapsed_seconds=round(now - start, 2))
        if self.on_state:
            self.on_state(snap["state"], result["elapsed_seconds"])
        return result
