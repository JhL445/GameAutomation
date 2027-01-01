"""Sequential, local-only launcher queue. Adapters own their game and cleanup."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state" / "sweep"
GAMES = {"starrail": "星铁", "zzz": "绝区零", "wuthering": "鸣潮", "genshin": "原神"}
# Recording presets are independent of library order and the routine four-game run.
DEFAULT_LINEUP = "trio"
DEMO_LINEUPS = {
    "trio": ("starrail", "zzz", "wuthering"),
    "genshin": ("genshin",),
}
LABELS = {
    "waiting": "待执行",
    "running": "执行中",
    "done": "完成",
    "review": "待复核",
    "skipped": "已跳过",
    "cancelled": "已停止",
    "failed": "失败",
    "blocked": "未退出",
}
PREFIX = "@sweep "
VISION = "@vision "


def run_queue(
    adapter,
    cancel,
    notify,
    *,
    games=tuple(GAMES),
    folder=STATE,
    run_id=None,
    on_release=None,
    on_finish=None,
):
    """Start the next adapter only after the previous one has returned and exited."""
    games = tuple(games)
    if (
        not games
        or len(set(games)) != len(games)
        or not (
            set(games) <= GAMES.keys()
            or (set(games) <= GAMES.keys() | {"nte"} and on_finish is not None)
        )
    ):
        raise ValueError("无效的游戏队列")
    run_id = run_id or uuid4().hex
    rows = {g: {"status": "waiting", "message": ""} for g in games}
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "latest.json"

    def publish(game, status, message, *, finished=False):
        if game:
            rows[game] = {"status": status, "message": str(message)[:500]}
        report = {
            "id": run_id,
            "current": game,
            "finished": finished,
            "games": rows,
            "updated": datetime.now(timezone.utc).isoformat(),
        }
        raw = json.dumps(report, ensure_ascii=False)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(raw, encoding="utf8")
        tmp.replace(path)
        notify(raw)

    def update(message):
        publish(game, "running", message)

    for game in games:
        if cancel.is_set():
            break
        update("检查本机配置与运行状态")
        try:
            status, detail = adapter.execute(game, update)
            if status not in {"done", "review", "skipped", "failed"}:
                raise ValueError("无效的执行结果")
        except Exception as exc:  # noqa: BLE001 - isolate adapters, always verify exit
            status = "failed"
            detail = str(exc) or type(exc).__name__
        if cancel.is_set():
            status, detail = "cancelled", "已请求停止，请核对最后一步"
        try:
            released = adapter.released(game)
        except Exception as exc:  # noqa: BLE001 - unknown exit blocks handoff
            released, detail = False, str(exc)
        if not released:
            publish(game, "blocked", f"{detail} · 未确认游戏退出，已停止接力")
            break
        publish(game, status, detail)
        if on_release is not None and status in ("done", "review") and not cancel.is_set():
            on_release(game, run_id)
    for row in rows.values():
        if row["status"] == "waiting":
            row.update(status="cancelled", message="未启动")
    if on_finish is not None:
        on_finish(run_id, rows)
    publish(None, "", "", finished=True)
    return rows
