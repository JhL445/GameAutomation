"""Identify the interactive channel owner, even when Claude forks with inherited settings."""

from pathlib import Path

import psutil

from apps.growth import read

BLOCKED = {
    "parked": "Claude 原会话已挂起。请在原标签页从 Agent 列表按 Esc 返回原对话。",
    "registration_conflict": "读帧进程与原终端不匹配。请检查对应游戏的常驻通道。",
}


class ChannelBlocked(BlockingIOError):
    def __init__(self, state):
        super().__init__(BLOCKED[state])
        self.channel_state = state


def owner(root, host, child):
    """Follow shell/venv shims only to the *nearest* CLI. Never skip a fork."""
    cli = child.parent()
    while cli is not None and cli.name().casefold() != "claude.exe":
        cli = cli.parent()
    if not cli:
        return None
    wrapper = cli.parent()
    if not wrapper or wrapper.pid != host["pid"] or wrapper.create_time() != host["started"]:
        return None
    args = cli.cmdline()
    if "--fork-session" in args or args.count("--resume") + args.count("--session-id") != 1:
        return None
    session_flag = "--resume" if "--resume" in args else "--session-id"
    for flag, value in (
        (session_flag, host["session"]),
        ("--settings", str(root / "settings.json")),
        ("--mcp-config", str(root / "servers.json")),
        ("--dangerously-load-development-channels", "server:ga_control"),
    ):
        if args.count(flag) != 1 or args[args.index(flag) + 1 :][:1] != [value]:
            return None
    return cli


def verified_owner(root, host, server=None, *, executable=None):
    """Check a new hook/worker or revalidate a registered reader (including v2)."""
    try:
        if server is None:
            child = psutil.Process()
        else:
            child = psutil.Process(server["pid"])
            if child.cmdline()[1:] != ["-B", "-m", "apps.claude_channel", "serve", root.name]:
                return None
            created = child.create_time()
            if server.get("started", created) != created or server["ready"] < created:
                return None
        cli = owner(root, host, child)
        if cli and (not executable or Path(cli.exe()).samefile(executable)):
            return cli
    except (psutil.Error, OSError, KeyError, ValueError, TypeError):
        return None
    return None


def parked(cli):
    """Agent view keeps the original CLI and MCP alive but queues messages indefinitely.

    Native CLI metadata is an optional *negative* signal only. Do not use it
    to establish ownership or infer readiness. Ignore stale PID records.
    """
    meta = read(Path.home() / ".claude" / "sessions" / f"{cli.pid}.json")
    if (
        not meta.get("parkedJobId")
        or meta.get("pid") != cli.pid
        or meta.get("kind") != "interactive"
    ):
        return False
    try:
        # Windows FILETIME, in 100-ns ticks since 1601.
        started = int(meta["procStart"]) / 10_000_000 - 11_644_473_600
        return abs(started - cli.create_time()) < 0.005
    except (psutil.Error, KeyError, TypeError, ValueError, OverflowError):
        return False
