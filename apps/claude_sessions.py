"""Local routing for the original Claude thread and independent Channels sessions."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
from uuid import UUID, uuid4

from apps.claude_channel import BASE
from apps.claude_context import transcript
from apps.growth import atomic, read

TITLES = {
    "starrail": "崩铁",
    "zzz": "绝区零",
    "wuthering": "鸣潮",
    "genshin": "原神",
    "nte": "异环",
}
# Keep the production pool independent of optional demonstration sessions.
CHANNEL_TITLES = {**TITLES, "silverpalace": "白银之城"}
ALIASES = {
    **{k: k for k in CHANNEL_TITLES},
    "wuwa": "wuthering",
    "hsr": "starrail",
    "sp": "silverpalace",
}
SCHEMA = "claude-channels/by-game/v1"


@contextmanager
def profile_lock(game=None):
    """A dispatch pins only its route. Registry writers exclude all dispatches."""
    from ext_intf.windows import launch_lock

    if game is not None and game not in CHANNEL_TITLES:
        raise ValueError("unknown channel")
    with ExitStack() as stack:
        if game is None:
            stack.enter_context(launch_lock("claude.channel.profiles"))
        for key in CHANNEL_TITLES if game is None else (game,):
            stack.enter_context(launch_lock("claude.channel.profiles." + key))
        yield


def routes(shared):
    """Never generate a session on a request path, a missing receipt or a timeout."""
    path = BASE / "routes.json"
    owner = sha256(str(UUID(shared)).encode()).hexdigest()
    if not path.exists():
        return {"schema": SCHEMA, "owner": owner, "mode": "shared", "sessions": {}}
    data = read(path)
    ids = data.get("sessions")
    if (
        data.get("schema") != SCHEMA
        or data.get("owner") != owner
        or data.get("mode") not in ("shared", "games")
        or not isinstance(ids, dict)
        or set(ids) - CHANNEL_TITLES.keys()
        or any(not isinstance(v, str) or str(UUID(v)) != v for v in ids.values())
        or len(set(ids.values())) != len(ids)
        or shared in ids.values()
    ):
        raise ValueError("Claude profile registry does not match this workspace binding")
    return data


def prepare(shared, games):
    """Called only by an explicit terminal command, under the registry lock."""
    data = routes(shared)
    for game in games:
        if game not in CHANNEL_TITLES:
            raise ValueError("unknown game")
        if game not in data["sessions"]:
            data["sessions"][game] = str(uuid4())
    data["mode"] = "games" if games else "shared"
    atomic(BASE / "routes.json", data)
    return data


def resolve(cfg, game):
    data = routes(cfg.resume)
    if (
        game in CHANNEL_TITLES
        and game not in TITLES
        and (data["mode"] != "games" or game not in data["sessions"])
    ):
        raise BlockingIOError(f"请先运行 claude-ga {game} 创建独立示范通道。")
    if data["mode"] == "shared":
        return cfg
    sid = data["sessions"].get(game)
    if not sid:
        raise BlockingIOError(f"{game} 没有专属会话。运行 claude-ga all 补齐通道。")
    if cfg.transport == "cli":
        raise ValueError("CLI-only configuration cannot use dedicated Channels")
    # Demo-only profiles stay restricted. Each explicitly enabled live game
    # inherits the workspace policy, even before joining the default queue.
    if game not in TITLES and game not in getattr(cfg, "live_games", ()):
        cfg = replace(cfg, tool_access="restricted", show=False)
    return replace(cfg, resume=sid, scope_game=game, transport="channels")


def session_flags(cfg):
    """Use a clean UUID exactly for a new game. Do not fork the shared transcript."""
    game = getattr(cfg, "scope_game", None)
    if not game:
        return ["--resume", cfg.resume, "--remote-control", "GameAutomation · Ext Agent"]
    title = "GameAutomation · " + CHANNEL_TITLES[game]
    sid = str(UUID(cfg.resume))
    history = transcript(sid)
    known = BASE / "known" / (sid + ".json")
    if history.is_file() and history.stat().st_size:
        atomic(known, {"game": game})
        command = ["--resume", sid]
    elif known.exists():
        raise FileNotFoundError(f"{game} 之前的会话文件缺失，已保留绑定。")
    else:
        command = ["--session-id", sid, "--name", title]
    return [*command, "--remote-control", title]


def remember(cfg):
    game = getattr(cfg, "scope_game", None)
    if game and transcript(cfg.resume).is_file() and transcript(cfg.resume).stat().st_size:
        atomic(BASE / "known" / (str(UUID(cfg.resume)) + ".json"), {"game": game})


def assert_game(cfg, game):
    scope = getattr(cfg, "scope_game", None)
    if scope is not None and (scope != game or cfg.transport != "channels"):
        raise ValueError("Claude request outside this game's dedicated channel")
