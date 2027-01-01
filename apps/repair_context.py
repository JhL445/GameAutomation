"""Compact SM handoff for the registered repair sites.

Keep the controller's state distinct from what an uncertain VP just observed.
Only the pre-trigger evidence is visible to the author. The LA owns the next pair.
"""

from hashlib import sha256

from apps.terra_context import context

ANCHORS = {
    "starrail": "B7.stage",
    "zzz": "daily.CAFE_DIALOG",
    "nte": "seek.VICTORY",
    "genshin": "daily",
    "wuthering": "B1.pass",
}
SILVER = {
    "pay": "settle.PAY",
    "seek": "seek.SEEK",
    "post": "daily",
    "return": "world",
    "menu": "world",
    "schedule": "daily.DAILY",
    "balance": "daily",
    "pass": "pass.PASS",
    "pass_tasks": "pass.PASS",
    "pass_levels": "pass.PASS_REWARDS",
    "mail": "extras.MAIL",
    "events": "extras.EVENTS",
    "city": "property",
    "income": "property.PROPERTY",
}
GOALS = {
    "starrail": "核实调次后的实际次数、难度与预算，再由 LA 决定能否进入组队。",
    "zzz": "确认对话是否已推进，恢复咖啡店日常流程。",
    "nte": "战后对准纪念品，交还寻路。连续无进展的相同移动不能照发。",
    "genshin": "复核已提交的委托回执，交还公会流程。不得重领。",
    "wuthering": "确认当前是世界、终端还是电台，以便 LA 接回电台检查。",
    "silverpalace": "恢复对应导航步骤；交互已发出不等于支付成功，保留原精力账本。",
}
LEDGER = {
    "starrail": ("expected", "target", "unit", "balance"),
    "zzz": ("clicks",),
    "nte": ("previous", "repeats"),
    "genshin": ("exchange_count",),
    "wuthering": (),
    "silverpalace": ("unsettled", "payment_seen", "attempts", "planned", "won"),
}


def handoff(game, site, fields, recent=()):
    from apps.executor_repair import EXTRA

    extra = (game, site.node) in EXTRA
    phase = fields.get("phase") if game == "silverpalace" else site.node
    if extra:
        key = phase
    elif game == "silverpalace":
        key = SILVER.get(phase, "daily")
    else:
        key = ANCHORS[game]
    ctx = context(game, "review", {"phase": key})
    if ctx["anchor"] != key:
        raise ValueError("unresolved repair node")
    card = ctx["nodes"][key]
    actions = []
    for op, receipt in recent[-4:]:
        if (
            not isinstance(op, str)
            or not op.isidentifier()
            or len(op) > 48
            or receipt not in ("SENT", "NOT_SENT", "UNKNOWN")
        ):
            raise ValueError("invalid repair history")
        actions.append({"op": op, "receipt": receipt})
    return {
        "schema": "repair-handoff/v1",
        "state": key,
        "step": phase,
        "node": card,
        "goal": site.scope if extra else GOALS[game],
        "recent": actions,
        "ledger": {k: fields[k] for k in (site.ledger if extra else LEDGER[game]) if k in fields},
        "return_to": "LA 核对两个新帧及原生转移条件后只执行一步。SENT 仅表示已发出。",
    }


def offer(record, event, frame, prior=None):
    """Freeze a VI window before locking the event. Never serve later test frames."""
    from apps.claude_frame_bridge import FrameBridge
    from apps.terra import preview
    from ext_intf.frame_buffer import FrameReader, FrameWindow

    window = None
    reader = getattr(frame, "frames", None)
    if prior is None and reader is not None:
        try:
            window = reader.window_at(frame)
        except LookupError:
            # Ring eviction must not select another session or a future frame.
            pass
    if window is None:
        window = FrameWindow(
            FrameReader._snapshot(frame),
            FrameReader._snapshot(prior) if prior is not None else None,
        )
    bridge = FrameBridge(frame, window, record)
    bridge.width = 1280
    event = bridge.offer(event)
    if window.prior is not None:
        image = preview(window.prior.pixels, max_width=bridge.width)
        event["data"]["history_sha256"] = sha256(image).hexdigest()
    return event, bridge


def verified_reads(record, frame):
    event = record["event"]
    data = event["data"]
    source = data.get("frame_source")
    if source is None:
        return "handoff" not in data and event["mode"] == "replay"
    if "handoff" not in data:
        return False
    latest = (source["latest_id"], source["latest_ns"], event["preview"])
    if latest[:2] != (frame.frame_id, frame.captured_ns):
        return False
    expected = {"latest": latest}
    if source["frame_id"] != source["latest_id"]:
        expected["history"] = (
            source["frame_id"],
            source["captured_ns"],
            data["history_sha256"],
        )
    seen = set()
    for read in record.get("frame_reads", []):
        view = read["view"]
        if view in seen or expected.get(view) != (
            read["frame_id"],
            read["captured_ns"],
            read["sha256"],
        ):
            return False
        seen.add(view)
    return "latest" in seen
