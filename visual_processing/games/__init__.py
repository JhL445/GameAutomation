"""Per-game visual layouts and extraction rules. No actions or task policy."""

from importlib import import_module

from ext_intf.launch import LaunchError

# Explicitly register trusted adapters. A game profile alone does not imply visual support.
ADAPTERS = {"starrail": ".starrail"}


def adapter_for(game: str):
    if game not in ADAPTERS:
        raise LaunchError("UNSUPPORTED_GAME", f"尚未注册 {game} 的画面识别器。")
    return import_module(ADAPTERS[game], __name__)
