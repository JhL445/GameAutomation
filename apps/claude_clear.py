"""Explicit one-game /clear transaction. The host and its MCP child stay alive."""

import time
from uuid import UUID, uuid4

import psutil

from apps.claude_channel import conversation
from apps.claude_guide import load_guide
from apps.growth import atomic, read


def accept_clear(root, host, identity, data):
    """Called only by the SessionStart hook. No network sender can nominate an ID."""
    request = read(root / "clear-request.json")
    try:
        nonce = canonical_id(request["id"])
        new = canonical_id(data["session_id"])
        if (
            data["source"] != "clear"
            or request["game"] != host["game"]
            or request["old"] != conversation(identity)
            or host["session"] != identity["session"]
            or new in request["reserved"]
            or new == request["old"]
            or time.time() >= request["until"]
            or (root / "pending.json").exists()
            or not (root / (nonce + ".clear-attempt")).is_file()
            or (root / "ended.json").exists()
        ):
            return None
        for p in psutil.Process().parents():
            if (
                p.pid == request["pid"]
                and p.create_time() == request["created"]
                and p.ppid() == host["pid"]
            ):
                return nonce
    except (KeyError, ValueError, TypeError, psutil.Error):
        pass
    return None


def canonical_id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Invalid session or clear ID")
    return value


def commit(root, shared, request, identity):
    """Compare-and-swap while the profile lock excludes all sends and mode changes."""
    from apps import claude_sessions as slots

    game = request["game"]
    entries = slots.routes(shared)
    new = canonical_id(conversation(identity))
    old = request["old"]
    if (
        entries["mode"] != "games"
        or entries["sessions"].get(game) != old
        or read(root / "identity.json") != identity
        or read(root / "clear-request.json") != request
        or time.time() >= request["until"]
        or identity.get("session") != read(root / "host.json").get("session")
        or identity.get("source") != "clear"
        or identity.get("clear_id") != request["id"]
        or identity.get("game") != game
        or identity.get("guide") != load_guide(game).revision
        or new == shared
        or new in entries["sessions"].values()
        or (slots.BASE / "known" / (new + ".json")).exists()
        or (root / "pending.json").exists()
        or (root / "ended.json").exists()
    ):
        raise ValueError("Unverified clear, no route changed")
    # This index only verifies old reports. It never grants a dispatch route.
    atomic(slots.BASE / "retired" / (old + ".json"), {"game": game, "owner": entries["owner"]})
    atomic(slots.BASE / "known" / (new + ".json"), {"game": game})
    entries["sessions"][game] = new
    atomic(slots.BASE / "routes.json", entries)
    return new


def clear_game(game, *, timeout=30):
    from apps.claude_console import submit_clear, target
    from apps.claude_control import Binding
    from apps.claude_sessions import routes
    from ext_intf.windows import launch_lock

    shared = Binding.load(game, "replay", shared=True).resume
    load_guide(game)
    with launch_lock("claude.channel.open"), launch_lock("claude.channel.profiles"):
        cfg, root, cli = target(game)
        registry = routes(shared)
        if registry["sessions"].get(game) != cfg.resume:
            raise BlockingIOError("Session changed")
        request = dict(
            id=str(uuid4()),
            game=game,
            old=cfg.resume,
            pid=cli.pid,
            created=cli.create_time(),
            until=time.time() + timeout,
            reserved=[shared, *registry["sessions"].values()],
        )
        path = root / "clear-request.json"
        if read(path).get("until", 0) > time.time():
            raise BlockingIOError("Clear already pending")
        atomic(path, request)
        try:
            submit_clear(game, request["id"])
            while time.time() < request["until"]:
                identity = read(root / "identity.json")
                if identity.get("clear_id") == request["id"]:
                    if not cli.is_running():
                        raise RuntimeError("Terminal exited during clear")
                    new = commit(root, shared, request, identity)
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError("未收到本次 /clear 的 SessionStart 回执。未重发，请检查终端。")
            while time.time() < request["until"]:
                try:
                    current, current_root, owner = target(game)
                except (BlockingIOError, psutil.NoSuchProcess):
                    time.sleep(0.1)
                    continue
                if current.resume == new and current_root == root and owner == cli:
                    print(game, "clear OK | same terminal | rules", identity["guide"], "| ready")
                    return 0
                raise RuntimeError("Terminal changed during clear")
            raise TimeoutError("新会话已绑定，等待原通道就绪。未启动新终端。")
        finally:
            path.unlink(missing_ok=True)
            (root / (request["id"] + ".clear-attempt")).unlink(missing_ok=True)
