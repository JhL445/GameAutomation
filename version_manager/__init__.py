"""Version checks independent of window capture, input, and process management."""

from __future__ import annotations

from datetime import datetime, timezone
from http.client import HTTPException
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import starrail

ROOT = Path(__file__).resolve().parents[1] / "state" / "versions"
ADAPTERS = {"starrail": starrail}


def latest_check(game: str, root: Path = ROOT):
    if game not in ADAPTERS:
        return {}
    try:
        data = json.loads((root / f"{game}.json").read_text(encoding="utf8"))
        if isinstance(data, dict) and data.get("game") == game:
            return data
    except (OSError, ValueError):
        pass
    return {}


def _record(result, root):
    """Keep version changes, without storing the full launcher response."""
    game = result["game"]
    history = latest_check(game, root).get("history")
    if not isinstance(history, list):
        history = []
    installed = result["installed_version"]
    if installed and (
        not history or not isinstance(history[-1], dict) or history[-1].get("version") != installed
    ):
        history.append(dict(version=installed, observed_at=result["checked_at"]))
    root.mkdir(exist_ok=True, parents=True)
    out = NamedTemporaryFile("w", encoding="utf8", dir=root, delete=False, suffix=".tmp")
    temp = Path(out.name)
    try:
        with out:
            json.dump(dict(result, history=history[-20:]), out, ensure_ascii=False, indent=2)
        temp.replace(root / f"{game}.json")
    finally:
        temp.unlink(missing_ok=True)


def check(game: str, executable: Path, *, root: Path = ROOT):
    adapter = ADAPTERS.get(game)
    result = dict(
        game=game,
        state="VERSION_UNKNOWN",
        installed_version=None,
        latest_version=None,
        update_required=None,
        pre_download_available=None,
        pre_download_version=None,
        checked_at=datetime.now(timezone.utc).isoformat(),
    )
    if adapter is None:
        return dict(result, state="UNSUPPORTED", message="此游戏尚未适配版本检查")
    try:
        installed = adapter.installed(executable)
    except ValueError as exc:
        result.update(message=f"版本未核实，{exc}")
    else:
        result["installed_version"] = installed
        try:
            latest, available, pre = adapter.releases(adapter.fetch())
        except (
            OSError,
            HTTPException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
        ):
            result.update(message=f"本机 {installed}，正式版本查询失败，请检查网络或官方启动器")
        else:
            result.update(
                latest_version=latest, pre_download_available=available, pre_download_version=pre
            )
            current, target = adapter.number(installed), adapter.number(latest)
            if current < target:
                result.update(
                    state="UPDATE_REQUIRED",
                    update_required=True,
                    message=f"星铁 {installed} → {latest}，请在米哈游启动器完成更新后重试",
                )
            elif current == target:
                hint = f"，可预下载 {pre}" if available else ""
                result.update(
                    state="UP_TO_DATE",
                    update_required=False,
                    message=f"已是正式版本 {installed}{hint}",
                )
            else:
                result.update(message=f"本机 {installed} 高于正式分支 {latest}，版本未核实")
    try:
        _record(result, root)
    except OSError:
        result["message"] += "（未能保存版本记录）"
    return result
