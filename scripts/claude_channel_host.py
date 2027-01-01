"""Open or reuse the bound interactive terminal. Never submit prompts or approvals."""

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psutil

from apps.claude_channel import BASE, PROTOCOL, SERVER, conversation, running
from apps.claude_cli import PROJECT, _session_lock
from apps.claude_control import Binding
from apps.claude_owner import BLOCKED, ChannelBlocked, parked, verified_owner
from apps.claude_sessions import (
    ALIASES,
    CHANNEL_TITLES,
    TITLES,
    prepare,
    remember,
    resolve,
    routes,
    session_flags,
)
from apps.growth import atomic, read
from ext_intf import LaunchError


def cli_owner(sid):
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() != "claude.exe":
            continue
        try:
            args = p.cmdline()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as exc:
            raise BlockingIOError("Unable to verify the current session owner") from exc
        if sid in args or any(arg.endswith("=" + sid) for arg in args):
            return p.pid
    return None


def configuration(cfg, root):
    from apps.claude_cli import permission_flags

    python = sys.executable.replace("\\", "/")
    child = ["-B", "-m", "apps.claude_channel"]
    hook = shlex.join([python, *child, "hook", root.name])
    settings = {
        "hooks": {
            event: [{"hooks": [{"type": "command", "command": hook, "timeout": 8}]}]
            for event in ("SessionStart", "Stop")
        }
    }
    atomic(root / "settings.json", settings)
    atomic(
        root / "servers.json",
        {
            "mcpServers": {
                SERVER: {
                    "type": "stdio",
                    "command": sys.executable,
                    "args": [*child, "serve", root.name],
                }
            }
        },
    )
    return [
        cfg.claude,
        *session_flags(cfg),
        "--effort",
        cfg.effort,
        *permission_flags(cfg, channel=SERVER),
        "--strict-mcp-config",
        "--mcp-config",
        str(root / "servers.json"),
        "--settings",
        str(root / "settings.json"),
        "--dangerously-load-development-channels",
        "server:" + SERVER,
    ]


def pointer(game):
    if game is not None and game not in CHANNEL_TITLES:
        raise ValueError("Unknown Claude game")
    return BASE / (f"current-{game}.json" if game else "current.json")


def active_root(game=None):
    key = read(pointer(game)).get("key", "")
    if len(key) != 32 or not all(c in "0123456789abcdef" for c in key):
        raise RuntimeError("No local channel host")
    return BASE / key


def alive(host):
    pid = host.get("pid")
    if not pid or not psutil.pid_exists(pid):
        return False
    if "started" not in host:
        return True
    try:
        return psutil.Process(pid).create_time() == host["started"]
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied as exc:
        raise BlockingIOError("无法核对已打开的通道进程。") from exc


def status(root, cfg):
    host = read(root / "host.json")
    active = conversation(read(root / "identity.json")) or host.get("session")
    if active != cfg.resume or host.get("game") != getattr(cfg, "scope_game", None):
        return "other_session"
    if (root / "ended.json").exists() or not alive(host):
        return "stopped"
    # A user can change models inside the same authenticated session.
    if host.get("tool_access", "restricted") != getattr(cfg, "tool_access", "restricted"):
        return "permissions_changed"
    if host.get("effort") != cfg.effort:
        return "binding_changed"
    server = read(root / "mcp.json")
    pid = server.get("pid")
    present = type(pid) is int and pid > 0 and psutil.pid_exists(pid)
    if present and "started" in host:
        cli = verified_owner(root, host, server, executable=cfg.claude)
        if not cli:
            return "registration_conflict"
        if parked(cli):
            return "parked"
    if not running(root, host["session"]):
        return "waiting_session"
    return "ready" if present else "waiting_channel"


def terminal_state(cfg):
    """Local readiness only. This cannot prove a phone received a message."""
    try:
        root = active_root(getattr(cfg, "scope_game", None))
    except RuntimeError:
        return "stopped"
    info = read(root / "host.json")
    if (root / "ended.json").exists() or not alive(info):
        return "stopped"
    state = status(root, cfg)
    if state in ("binding_changed", "other_session") or info.get("protocol") != PROTOCOL:
        raise BlockingIOError("A different channel is active. Its session was left alone.")
    return state


def open_or_reuse(cfg, *, wait=90, cancel=None):
    """Wait for the user's interactive consent before starting any timed requests."""
    from ext_intf.windows import launch_lock

    if cfg.transport == "cli":
        raise ValueError("The selected transport is CLI only. Choose auto or channels first.")
    # Serialize cold starts until the new host has published its identity.
    with launch_lock("claude.channel.open"):
        state = terminal_state(cfg)
        if state == "permissions_changed":
            raise BlockingIOError("请在原终端 /exit 后重新运行 claude-ga 以启用新权限。")
        child = None
        until = time.monotonic() + wait
        if cancel and cancel.is_set():
            raise InterruptedError("Channel startup cancelled")
        if state == "stopped":
            if cli_owner(cfg.resume):
                raise BlockingIOError("The bound session is already open elsewhere.")
            python = Path(sys.executable)
            if python.name.lower() == "pythonw.exe":
                python = python.with_name("python.exe")
            child = subprocess.Popen(
                [
                    str(python),
                    "-B",
                    "-m",
                    "scripts.claude_channel_host",
                    "host",
                    *([cfg.scope_game] if getattr(cfg, "scope_game", None) else []),
                ],
                creationflags=subprocess.CREATE_NEW_CONSOLE,
                cwd=PROJECT,
            )
            state = "opening"
        if state != "ready" and state not in BLOCKED:
            print(
                "Check the Claude terminal for server:ga_control. Keep that terminal open.",
                flush=True,
            )
        while state != "ready":
            if state in BLOCKED:
                raise ChannelBlocked(state)
            if cancel and cancel.is_set():
                raise InterruptedError("Channel startup cancelled")
            if child and child.poll() is not None:
                raise ConnectionError("The interactive terminal closed before setup.")
            if time.monotonic() >= until:
                return state
            time.sleep(0.25)
            current = terminal_state(cfg)
            if current == "stopped":
                if state != "opening":
                    raise ConnectionError("The channel stopped during setup.")
                continue
            state = current
        return state


def host_environment():
    """Keep the model's native window or an explicit user override."""
    return os.environ.copy()


def host(cfg, *, probe=False):
    if not os.isatty(0) or not os.isatty(1):
        raise RuntimeError("The development channel requires an interactive terminal")
    with _session_lock(cfg.resume):
        if cli_owner(cfg.resume):
            raise RuntimeError("Close the existing session owner first")
        root = BASE / uuid4().hex
        root.mkdir(parents=True)
        cmd = configuration(cfg, root)
        atomic(
            root / "host.json",
            {
                "session": cfg.resume,
                "game": getattr(cfg, "scope_game", None),
                "pid": os.getpid(),
                "started": psutil.Process().create_time(),
                "effort": cfg.effort,
                "tool_access": getattr(cfg, "tool_access", "restricted"),
                "at": time.time(),
                "protocol": PROTOCOL,
            },
        )
        atomic(pointer(getattr(cfg, "scope_game", None)), {"key": root.name})
        print(
            "GameAutomation | Local IA | Only confirm server:ga_control if you trust it.",
            flush=True,
        )
        result = None
        try:
            # Claude owns the terminal. Never write a prompt or automate confirmations.
            child = subprocess.Popen(cmd, cwd=PROJECT, env=host_environment())
            if probe:
                deadline = time.monotonic() + 60
                while child.poll() is None and time.monotonic() < deadline:
                    if status(root, cfg) == "ready":
                        break
                    time.sleep(0.25)
                # Only the new probe may be closed, and only before a session starts.
                if child.poll() is None and not (root / "identity.json").exists():
                    atomic(root / "unconfirmed.json", {"seconds": 60})
                    child.terminate()
            result = child.wait()
        finally:
            atomic(root / "ended.json", {"code": result, "at": time.time()})
            remember(cfg)
        if result and not probe and sys.stdin.isatty():
            input("Claude exited. Press Enter to close this window.")
        return result


def current_terminal(cfg, *, status_only=False):
    """Run inline for claude-ga. Do not attach a second writer to an occupied ID."""
    state = terminal_state(cfg)
    if state == "stopped" and cli_owner(cfg.resume):
        state = "in_use"
    if status_only:
        print(state)
        return 0
    if state in BLOCKED:
        print(BLOCKED[state])
        return 1
    if state == "ready":
        print("GameAutomation 已在另一终端就绪。保留原终端即可，无需重复启动。")
        return 0
    if state == "permissions_changed":
        game = getattr(cfg, "scope_game", None)
        command = "claude-ga" + (" " + ("sp" if game == "silverpalace" else game) if game else "")
        print(f"当前终端仍使用旧工具权限。请在原终端 /exit 后重开 {command}，复用原会话。")
        return 1
    if state == "in_use":
        print("原会话正被其他 Claude 客户端占用。请先在原窗口结束该会话，再运行 claude-ga。")
        return 1
    if state != "stopped":
        print("已有终端正在启动，请在原终端检查 server:ga_control 的确认提示。")
        return 1
    return host(cfg)


def tab_command(wt, games):
    """Windows Terminal parses subcommands itself. No shell or inline prompts."""
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    cmd = [wt, "-w", "GameAutomation-Channels"]
    for i, game in enumerate(games):
        if i:
            cmd.append(";")
        cmd.extend(
            [
                "new-tab",
                "--title",
                "GA " + CHANNEL_TITLES[game],
                "--suppressApplicationTitle",
                "-d",
                str(PROJECT),
                str(python),
                "-E",
                "-s",
                "-B",
                "-X",
                "utf8",
                "-m",
                "scripts.claude_channel_host",
                "host",
                game,
            ]
        )
    return cmd


def select_mode(cfg, games):
    """Route future work only. Never displace an in-flight channel or close its terminal."""
    from apps.claude_sessions import profile_lock

    with profile_lock():
        current = routes(cfg.resume)
        for scope in (None, *CHANNEL_TITLES):
            try:
                active = active_root(scope)
            except RuntimeError:
                continue
            if read(active / "pending.json").get("expires", 0) > time.time():
                raise BlockingIOError("已有请求正在等待结果，未更改通道。")
        if games and cfg.transport == "cli":
            raise ValueError("当前配置只允许 CLI。")
        if not games and current["mode"] == "shared":
            return
        prepare(cfg.resume, games)


def pool(cfg, *, wait=8, require_ready=False):
    """One boot command. Reuse healthy tabs and let the user confirm each new channel."""
    from ext_intf.windows import launch_lock

    with launch_lock("claude.channel.open"):
        # An explicit "all" also resumes previously opened draft tabs. A live
        # readiness check must never require a game that has no executor.
        games = list(TITLES)
        if not require_ready:
            prepared = routes(cfg.resume)["sessions"]
            for g in CHANNEL_TITLES.keys() - TITLES.keys():
                if g in prepared:
                    try:
                        Binding.load(g, "replay", shared=True)
                    except ValueError:
                        continue
                    games.append(g)
        for game in games:
            Binding.load(game, "replay", shared=True)
        wt = shutil.which("wt.exe")
        if not wt:
            raise FileNotFoundError("找不到 Windows Terminal (wt.exe)，未切换模式。")
        select_mode(cfg, tuple(games))
        bindings = {g: resolve(cfg, g) for g in games}
        missing = []
        for game, binding in bindings.items():
            if terminal_state(binding) == "stopped" and not cli_owner(binding.resume):
                missing.append(game)
        if missing:
            print(
                "新标签页如提示，请分别确认 server:ga_control。已就绪的会话保持原样。", flush=True
            )
            subprocess.Popen(tab_command(wt, missing), cwd=PROJECT)
        deadline = time.monotonic() + wait
        while True:
            states = {g: terminal_state(b) for g, b in bindings.items()}
            if (
                all(s == "ready" for s in states.values())
                or any(s in BLOCKED for s in states.values())
                or time.monotonic() >= deadline
                or (not require_ready and all(states[g] != "stopped" for g in missing))
            ):
                break
            time.sleep(0.2)
        for g, s in states.items():
            print(g, s)
        return int(
            any(
                s != "ready" if require_ready else s in ("stopped", "permissions_changed", *BLOCKED)
                for s in states.values()
            )
        )


def inspect_sessions(cfg, *, context=False):
    from apps.claude_context import context_snapshot

    registry = routes(cfg.resume)
    grouped = registry["mode"] == "games"
    if not grouped and not context:
        return current_terminal(cfg, status_only=True)
    for game in tuple(CHANNEL_TITLES) if grouped else (None,):
        if game and game not in registry["sessions"]:
            print(game, "not_prepared")
            continue
        item = resolve(cfg, game) if game else cfg
        state = terminal_state(item)
        print(game or "shared", state)
        if context:
            if game:
                from apps.claude_guide import load_guide

                guide = load_guide(game)
                source = None
                if state == "ready":
                    root = active_root(game)
                    source = guide.source(root, read(root / "identity.json"))
                print(
                    "  常驻规则",
                    guide.revision,
                    source or ("待下次任务补载" if state == "ready" else "待会话启动"),
                )
            try:
                report = context_snapshot(item.resume)
            except FileNotFoundError:
                print("  尚无本地记录")
                continue
            if report["boundaries"]:
                b = report["boundaries"][-1]
                print(
                    "  最近压缩",
                    b["trigger"],
                    b["preTokens"],
                    "->",
                    b["postTokens"],
                    "耗时(ms)",
                    b["durationMs"],
                    "压缩后首个实际输入",
                    b.get("next_input", "待观测"),
                )
            print("  最近实际输入", report["last_input"] or "待观测")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "open",
            "ensure",
            "here",
            "host",
            "status",
            "context",
            "all",
            "clear",
            "probe",
            "probe-host",
        ),
    )
    parser.add_argument("game", nargs="?", choices=tuple(ALIASES))
    args = parser.parse_args()
    requested = ALIASES.get(args.game)
    if args.action == "clear":
        if not requested:
            parser.error("clear requires exactly one game, e.g. claude-ga clear zzz")
        from apps.claude_clear import clear_game

        try:
            return clear_game(requested)
        except (OSError, ValueError, RuntimeError, KeyError, psutil.Error, LaunchError) as exc:
            print(f"claude-ga clear: {exc}", file=sys.stderr)
            return 1
    if requested and args.action not in ("here", "host"):
        parser.error("Game selection is available only for interactive hosts.")
    cfg = None
    from apps.terra_context import GAMES

    for game in (requested,) if requested else GAMES:
        try:
            cfg = Binding.load(game, "replay", shared=True)
            break
        except ValueError:
            continue
    if cfg is None:
        raise ValueError("No game has a usable Claude binding")
    if args.action in ("here", "status", "all", "context"):
        try:
            if args.action in ("status", "context"):
                return inspect_sessions(cfg, context=args.action == "context")
            if args.action == "all":
                return pool(cfg)
            select_mode(cfg, (requested,) if requested else ())
            return current_terminal(resolve(cfg, requested) if requested else cfg)
        except (OSError, RuntimeError, ValueError, LaunchError) as exc:
            print(f"claude-ga: {exc}", file=sys.stderr)
            return 1
    elif args.action in ("open", "ensure"):
        if routes(cfg.resume)["mode"] == "games":
            return pool(
                cfg,
                wait=90 if args.action == "ensure" else 8,
                require_ready=args.action == "ensure",
            )
        state = open_or_reuse(cfg, wait=90 if args.action == "ensure" else 3)
        print(state, flush=True)
        if args.action == "ensure" and state != "ready":
            print("Check the existing terminal for the ga_control prompt. No request was sent.")
            return 1
    elif args.action in ("host", "probe-host"):
        if requested:
            cfg = resolve(cfg, requested)
            if cfg.scope_game != requested:
                raise ValueError("Inactive game profile")
        return host(cfg, probe=args.action == "probe-host")
    else:
        if cli_owner(cfg.resume):
            raise RuntimeError("Session in use. Reuse the ready channel or close its owner.")
        subprocess.Popen(
            [sys.executable, "-B", "-m", "scripts.claude_channel_host", "probe-host"],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
            cwd=PROJECT,
        )


if __name__ == "__main__":
    raise SystemExit(main())
