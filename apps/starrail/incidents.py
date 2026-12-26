"""Report local exceptions without using a previous action receipt as recovery proof."""

NETWORK = {"download", "login", "connection", "loading"}
TITLES = {
    "download": "资源下载失败",
    "login": "登录连接异常",
    "connection": "游戏内断线",
    "loading": "加载未确认",
    "unknown": "画面未确认",
    "signin": "活动签到待核实",
    "drops": "遗器详情未核实",
    "build": "培养信息不完整",
    "conflict": "状态冲突",
}
STATUS = {"open": "处理中", "recovered": "已恢复", "unresolved": "待复核"}


def category(task, obs, trigger):
    if obs and obs.facts.get("resource_retry"):
        return "download"
    if obs and obs.scene in ("LOGIN_NETWORK_ERROR", "NETWORK_ERROR"):
        return "login" if task.phase in ("entry", "world") else "connection"
    if task.phase in ("entry", "world") and trigger in ("unknown", "timeout"):
        return "loading"
    if task.phase in ("drops", "verify_grid"):
        return "drops"
    if task.phase in ("events", "event_detail", "signin_result", "signin_return"):
        return "signin"
    if task.closing_build:
        return "build"
    return "conflict" if trigger == "conflict" else "unknown"


def reference(obs):
    return (
        {
            "session_id": obs.frame.session_id,
            "frame_id": obs.frame.frame_id,
            "scene": obs.scene,
        }
        if obs is not None
        else None
    )


def record(task, obs, kind, trigger, *, attempts=0, action=None, reason="", unresolved=False):
    events = task.snapshot.setdefault("incidents", [])
    item = {
        "kind": kind,
        "phase": task.phase,
        "trigger": trigger,
        "frame": reference(obs),
        "attempts": attempts,
        "action": action,
        "reason": reason,
        "at": task.clock().isoformat(),
        "status": "unresolved" if unresolved else "open",
    }
    events.append(item)
    return item


def resolve(task, obs):
    """Only a newly confirmed, non-error pair may close an observation gap."""
    if obs.scene in (
        "UNKNOWN",
        "LOADING",
        "LOGIN_NETWORK_ERROR",
        "NETWORK_ERROR",
        "RELIC_BAG_FULL",
    ):
        return
    for item in task.snapshot.get("incidents", ()):
        if item["status"] != "open":
            continue
        if obs.scene == "ENTRY" and item["kind"] in ("connection", "login"):
            # The login screen alone is not proof of a new server connection.
            continue
        if item["kind"] in NETWORK and obs.scene not in (
            "ENTRY",
            "TRAIN_SUPPLY",
            "WORLD",
            "DAILY_TRAINING",
            "NAMELESS_HONOR",
            "BUILD_PLAN",
            "PHONE",
            "STAGE",
            "BATTLE_RESULT",
        ):
            continue
        if item["kind"] not in NETWORK and item["kind"] not in ("unknown", "conflict"):
            continue
        old = item.get("frame") or {}
        if old.get("session_id") == obs.frame.session_id and obs.frame.frame_id <= old.get(
            "frame_id", 0
        ):
            continue
        item.update(status="recovered", result=reference(obs), ended_at=task.clock().isoformat())


def lines(data):
    for row in data.get("incidents", []):

        def point(ref):
            if not ref:
                return "无帧"
            return f"{ref['scene']} {ref['session_id'][:8]}/{ref['frame_id']}"

        text = f"异常    {TITLES.get(row['kind'], row['kind'])} · {row['phase']} · {point(row.get('frame'))}"
        if row.get("attempts"):
            text += f" · 计数 {row['attempts']}"
        if row.get("action"):
            text += " · " + row["action"]
        if row.get("reply_valid") is False:
            text += f" · Ext Agent 未返回有效答复 ({row['elapsed_s']:.2f}s)"
        elif row.get("external"):
            text += f" · Ext Agent {row['external']} ({row['elapsed_s']:.2f}s)"
        status = row["status"]
        if status == "open" and data.get("status", data.get("result")) != "RUNNING":
            status = "unresolved"
        text += " · " + STATUS[status]
        if row.get("result"):
            text += " → " + point(row["result"])
        if row.get("reason"):
            text += " · " + row["reason"]
        yield text
