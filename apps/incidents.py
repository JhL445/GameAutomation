"""Observation-only recovery evidence. No screenshot or account data in the ledger."""

from datetime import UTC, datetime

from apps.state_watch import Streak

TITLES = {
    "connection": "游戏内网络异常",
    "login": "登录连接异常",
    "loading": "加载未确认",
    "download": "资源下载失败",
    "update": "版本更新待处理",
    "maintenance": "停机维护",
    "conflict": "状态冲突",
    "unknown": "画面未确认",
    "exhausted": "本地重试耗尽",
    "timeout": "等待超时",
    "invariant": "操作结果未确认",
    "bag": "背包已满",
    "blocked": "输入被阻挡",
    "drops": "装备详情待核实",
    "signin": "签到待核实",
    "build": "培养信息不完整",
    "retry": "本地重试",
    "revive": "鸣潮队员低血或倒下，退本恢复",
}
STATUS = {"open": "处理中", "recovered": "已恢复", "unresolved": "待复核"}
SIGNALS = {
    "network_notice": "NETWORK_ERROR",
    "update_notice": "UPDATE_REQUIRED",
    "RECONNECT": "RECONNECT",
}


def stamp():
    return datetime.now(UTC).isoformat()


def reference(frame, scene):
    if frame is not None:
        return {
            "session_id": frame.session_id,
            "frame_id": frame.frame_id,
            "scene": scene,
        }


def begin(rows, phase, frame, scene, kind, trigger, **details):
    row = {
        "phase": phase,
        "kind": kind,
        "trigger": trigger,
        "at": stamp(),
        "frame": reference(frame, scene),
        "status": "open",
        **details,
    }
    rows.append(row)
    return row


def finish(rows):
    for row in rows:
        if row["status"] == "open":
            row.update(status="unresolved", ended_at=stamp())


def verified(rows, frame, scene, phase, *, restarted=False):
    """Only called by the owning IA after it has accepted new evidence."""
    if (
        not frame
        or not scene
        or scene.upper()
        in (
            "ENTRY",
            "READY",
            "LOADING",
            "UNKNOWN",
            "RECONNECT",
            "NETWORK_ERROR",
            "UPDATE_REQUIRED",
            "FULL",
            "BAG_FULL",
        )
    ):
        return
    for row in rows:
        if row["status"] != "open" or row.get("pending"):
            continue
        before = row.get("frame") or {}
        if before.get("session_id") == frame.session_id:
            if frame.frame_id <= before.get("frame_id", 0):
                continue
        elif not (restarted and row.get("startup")):
            continue
        if row.get("startup") and scene.upper() not in (
            "WORLD",
            "DOOR",
            "MONTHLY",
            "BLESSING",
            "MONTHLY_CARD",
            "MONTHLY_RECEIPT",
            "MONTHLY_RECEIVED",
            "DAILY_START",
            "DAILY_200",
            "DAILY_300",
            "DONE",
        ):
            continue
        row.update(
            status="recovered",
            result=reference(frame, scene),
            exit_phase=phase,
            ended_at=stamp(),
        )


def lines(data):
    def point(ref):
        return f"{ref['scene']} {ref['session_id'][:8]}/{ref['frame_id']}" if ref else "无帧"

    for row in data.get("incidents", ()):
        status = STATUS.get(row["status"], "待复核")
        parts = [
            TITLES.get(row["kind"], row["kind"]),
            str(row.get("phase") or "—"),
            point(row.get("frame")),
        ]
        if row.get("attempts"):
            parts.append(f"计数 {row['attempts']}")
        if row.get("action"):
            parts.append(row["action"])
        if row.get("reply_valid") is False:
            parts.append("Ext Agent 未返回有效答复")
        elif row.get("external"):
            parts.append("Ext Agent " + row["external"])
        if row.get("elapsed_s") is not None:
            parts.append(f"{row['elapsed_s']:.2f}s")
        if row.get("reason"):
            parts.append(row["reason"])
        parts.append(status)
        if row.get("result"):
            parts.append("→ " + point(row["result"]))
        yield " · ".join(parts)


class Interruption:
    """Wait for auto-reconnect. Never translate modal text into a button press."""

    def __init__(self, review):
        self.review = review
        self.sequence = Streak(gap_s=2)
        self.item = None

    def observe(self, frame, signal, *, startup=False, pending=False, expected=(), trace=None):
        scene = SIGNALS.get(signal) if isinstance(signal, str) else None
        if not scene:
            self.sequence.clear()
            return None
        window = self.review
        if not window.fresh(frame):
            return "wait"
        elapsed = self.sequence.push(frame, scene)
        if self.item is None or self.item["frame"]["scene"] != scene:
            kind = "update" if scene == "UPDATE_REQUIRED" else "login" if startup else "connection"
            self.item = begin(
                window.owner.incidents,
                window.node,
                frame,
                scene,
                kind,
                "network",
                startup=startup,
                pending=pending,
                action="等待重连" if kind != "update" else "等待版本检查",
            )
            if trace:
                trace.append("interruption", incident=self.item.copy())
            window.owner.changed()
        self.item.update(attempts=self.sequence.count, observed_s=round(elapsed, 2))
        if self.sequence.count < 3 or elapsed < 2:
            return "wait"
        window.network_after_wait()
        if window.attempted:
            return "wait"
        if window.ask(
            frame,
            "network",
            scene=scene,
            expected=expected,
            pending=pending,
            startup=startup,
            attempts=self.sequence.count,
            trace=trace,
            incident=self.item,
        ):
            return "extend"
        if window.owner.advisor:
            window.unresolved()
            return "stop"
        return "wait"
