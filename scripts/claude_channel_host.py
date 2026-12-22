"""Open or reuse the bound interactive terminal. Never submit prompts or approvals."""

import argparse
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psutil

from apps.claude_channel import BASE, PROTOCOL, SERVER, running
from apps.claude_cli import PROJECT, _session_lock
from apps.claude_control import Binding
from apps.growth import atomic, read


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
        "--resume",
        cfg.resume,
        "--effort",
        cfg.effort,
        "--remote-control",
        "GameAutomation · Ext Agent",
        "--restricted",
        "--tools",
        "",
        "--allowedTools",
        f"mcp__{SERVER}__current_frame",
        "--no-chrome",
        "--permission-mode",
        "dontAsk",
        "--strict-mcp-config",
        "--mcp-config",
        str(root / "servers.json"),
        "--settings",
        str(root / "settings.json"),
        "--dangerously-load-development-channels",
        "server:" + SERVER,
    ]


def active_root():
    key = read(BASE / "current.json").get("key", "")
    if len(key) != 32 or not all(c in "0123456789abcdef" for c in key):
        raise RuntimeError("No local channel host")
    return BASE / key


def status(root, cfg):
    host = read(root / "host.json")
    if host.get("session") != cfg.resume:
        return "other_session"
    if (root / "ended.json").exists() or not host.get("pid") or not psutil.pid_exists(host["pid"]):
        return "stopped"
    # A user can change models inside the same authenticated session.
    if host.get("effort") != cfg.effort:
        return "binding_changed"
    if not running(root, cfg.resume):
        return "waiting_session"
    server = read(root / "mcp.json")
    if not server or not psutil.pid_exists(server["pid"]):
        return "waiting_channel"
    return "ready"


def terminal_state(cfg):
    """Local readiness only. This cannot prove a phone received a message."""
    try:
        root = active_root()
    except RuntimeError:
        return "stopped"
    info = read(root / "host.json")
    if (root / "ended.json").exists() or not info.get("pid") or not psutil.pid_exists(info["pid"]):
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
                [str(python), "-B", "-m", "scripts.claude_channel_host", "host"],
                creationflags=subprocess.CREATE_NEW_CONSOLE,
                cwd=PROJECT,
            )
            state = "opening"
        if state != "ready":
            print(
                "Check the Claude terminal for server:ga_control. Keep that terminal open.",
                flush=True,
            )
        while state != "ready":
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
    """Limit history growth only for claude-ga. Respect a user's existing override."""
    env = os.environ.copy()
    env.setdefault("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "100000")
    return env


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
                "pid": os.getpid(),
                "effort": cfg.effort,
                "at": time.time(),
                "protocol": PROTOCOL,
            },
        )
        atomic(BASE / "current.json", {"key": root.name})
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
    if state == "ready":
        print("GameAutomation 已在另一终端就绪。保留原终端即可，无需重复启动。")
        return 0
    if state == "in_use":
        print("原会话正被其他 Claude 客户端占用。请先在原窗口结束该会话，再运行 claude-ga。")
        return 1
    if state != "stopped":
        print("已有终端正在启动，请在原终端检查 server:ga_control 的确认提示。")
        return 1
    return host(cfg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("open", "ensure", "here", "host", "status", "probe", "probe-host"),
    )
    args = parser.parse_args()
    cfg = None
    from apps.terra_context import GAMES

    for game in GAMES:
        try:
            cfg = Binding.load(game, "replay")
            break
        except ValueError:
            continue
    if cfg is None:
        raise ValueError("No game has a usable Claude binding")
    if args.action in ("here", "status"):
        try:
            return current_terminal(cfg, status_only=args.action == "status")
        except (OSError, RuntimeError) as exc:
            print(f"claude-ga: {exc}", file=sys.stderr)
            return 1
    elif args.action in ("open", "ensure"):
        state = open_or_reuse(cfg, wait=90 if args.action == "ensure" else 3)
        print(state, flush=True)
        if args.action == "ensure" and state != "ready":
            print("Check the existing terminal for the ga_control prompt. No request was sent.")
            return 1
    elif args.action in ("host", "probe-host"):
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
