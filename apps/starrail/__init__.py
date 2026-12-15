"""Local Star Rail task decisions. Game capture and input remain in ext_intf."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from .policy import power_step, relic_step, weekly_step

FEEDBACK = Path(__file__).resolve().parents[2] / "state" / "starrail" / "feedback"


def decide(request, *, now=None, feedback_dir=FEEDBACK):
    """Return one intent, retaining unresolved cases independently of capture logs."""
    now = now or datetime.now(timezone.utc)
    kind = request["kind"]
    strategy, view = request.get("strategy", {}), request.get("view", {})
    if not isinstance(strategy, dict) or not isinstance(view, dict):
        raise ValueError("strategy 和 view 必须是 JSON 对象。")
    if kind == "weekly":
        result = weekly_step(strategy, view, now)
    elif kind == "power":
        result = power_step(view.get("cost"), view.get("power"), view.get("payment"))
    elif kind == "relic":
        result = relic_step(strategy, view)
    else:
        raise ValueError("不支持的星铁任务。")
    return _with_feedback(result, kind, strategy, view, now, feedback_dir)


def _with_feedback(result, kind, strategy, view, now, feedback_dir):
    if "feedback" not in result or feedback_dir is None:
        return result
    fields = (
        "target",
        "origin",
        "stage",
        "remaining",
        "before_battle",
        "game_day",
        "new_drop",
        "set_verified",
        "relic",
        "cost",
        "power",
        "payment",
        "panel_target",
        "candidates",
        "issues",
        "phase",
        "scene",
        "mode",
    )
    note = dict(
        kind=kind,
        reason=result["feedback"],
        decision=result["decision"],
        strategy_target=strategy.get("target"),
        revision=strategy.get("revision"),
        facts={k: view[k] for k in fields if k in view},
    )
    digest = sha256(json.dumps(note, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    path = Path(feedback_dir) / (digest + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    note.update(
        recorded_at=now.isoformat(),
        frame_id=view.get("frame_id"),
        session_id=view.get("session_id"),
    )
    try:
        with path.open("x", encoding="utf8") as out:
            json.dump(note, out, ensure_ascii=False, indent=2)
    except FileExistsError:
        pass  # Repeated frames of the same case keep the first reference.
    result["note"] = path.name
    return result


def run_weekly(strategy, exchange, *, clock=None, feedback_dir=FEEDBACK):
    """Drive Monday tasks through the caller's local observation/control adapter.

    Each exchange performs one intent and returns the fresh task view. After
    combat it must include the newly observed shared reward count, even on failure.
    """
    view, seen = {}, set()

    def stop(message):
        return _with_feedback(
            dict(decision="REVIEW", feedback=message), "weekly", strategy, view, now, feedback_dir
        )

    while True:
        now = clock() if clock else datetime.now(timezone.utc)
        result = decide(
            dict(kind="weekly", strategy=strategy, view=view), now=now, feedback_dir=feedback_dir
        )
        action = result["decision"]
        if action not in (
            "READ_ECHO",
            "READ_FIRST_ROW",
            "SELECT_ECHO",
            "CHECK_PAYMENT",
            "RUN_ECHO_ONCE",
        ):
            return result
        if action in seen:
            return stop("操作后画面未推进，停止重试")
        seen.add(action)
        remaining = view.get("remaining")
        fresh = exchange(result)
        if not isinstance(fresh, dict) or not fresh:
            return stop("缺少新观测，停止重试")
        view = dict(fresh)
        if action == "RUN_ECHO_ONCE":
            view["before_battle"] = remaining
            seen.clear()
        elif remaining is not None and view.get("remaining") != remaining:
            return stop("选本或核对体力期间领奖次数发生变化")
