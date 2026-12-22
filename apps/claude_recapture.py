"""A planning turn may request one newer frame from the IA's existing reader."""

import time
from hashlib import sha256
from uuid import uuid4

from apps.claude_brief import channel_rules
from apps.terra import planning_preview
from ext_intf import LaunchError
from ext_intf.frame_buffer import FrameReader
from ext_intf.frame_capture import Frame, _geometry, _identity

REQUEST = "recapture"


def offer(event, *, buffered=False):
    """The extra choice exists only on the channel, never in the game's plan."""
    if (
        event["kind"] != "plan"
        or not event["preview"]
        or event["data"].get("evidence") != "optional"
        or REQUEST in event["options"]
        or "follow_up_of" in event["data"]
    ):
        raise ValueError("Cannot offer another capture")
    options = [*event["options"], REQUEST]
    need = (
        "候选仅代表可执行，不证明特训状态或推荐关卡。用本次证据核实这两项。"
        if event["game"] == "zzz"
        else ""
    )
    action = "读取同一 VI 缓存中的更新帧" if buffered else "请本地补拍一次同窗口"
    rules = (
        need + f"已读本次图仍缺证或页面切换中，可选 recapture {action}，"
        "在 reason 注明缺什么。它不会点击或切页。证据足够就直接决策。" + event["data"]["rules"]
    )
    return {
        **event,
        "options": options,
        "data": {**event["data"], "allowed": options, "rules": rules},
    }


def _check_frame(old, new, mode, requested_ns):
    if (
        not isinstance(new, Frame)
        or not old.session_id
        or new.session_id != old.session_id
        or new.origin != old.origin
        or new.frame_id <= old.frame_id
        or new.captured_ns <= old.captured_ns
        or _identity(old.window) != _identity(new.window)
        or _geometry(old.window) != _geometry(new.window)
        or new.window.display_key != old.window.display_key
        or new.reference_size != old.reference_size
    ):
        raise ValueError("Stale or mismatched capture")
    if mode == "live" and (
        new.captured_ns < requested_ns or not new.window.is_foreground or new.window.is_minimized
    ):
        raise ValueError("Inactive or cached live frame")


def fresh_event(event, source, audit, cancel):
    """Read only after a verified recapture reply. The original deadline is shared."""
    previous, read_next = source
    timeout = min(4.0, event["expires"] - time.time() - 0.5)
    if timeout <= 0:
        raise TimeoutError("No time left for a new frame")
    if cancel and cancel.is_set():
        raise InterruptedError("Cancelled before capture")
    start = time.perf_counter_ns()
    buffered = isinstance(read_next, FrameReader)
    try:
        if buffered:
            frame = read_next.get_frame_after(previous.captured_ns, timeout=timeout, latest=True)
        else:
            frame = read_next(timeout=timeout)
    except LookupError as exc:
        raise TimeoutError("No recent buffered frame") from exc
    except LaunchError as exc:
        audit["failure"] = exc.code
        raise OSError("Local frame capture failed") from exc
    if cancel and cancel.is_set():
        raise InterruptedError("Cancelled during capture")
    if time.perf_counter_ns() - start > timeout * 1e9:
        raise TimeoutError("Frame capture timed out")
    _check_frame(previous, frame, event["mode"], 0 if buffered else start)
    if buffered:
        from apps.terra import preview

        if (
            event["mode"] == "live"
            and not 0 <= time.perf_counter_ns() - frame.captured_ns <= 1_500_000_000
        ):
            raise ValueError("Expired buffered frame")
        image = preview(frame.pixels)
    else:
        image = planning_preview(event["game"], event["mode"], frame)
    digest = sha256(image).hexdigest()
    if digest == event["preview"]:
        raise ValueError("Preview unchanged")
    audit.update(
        from_frame=previous.frame_id,
        to_frame=frame.frame_id,
        gap_ms=round((frame.captured_ns - previous.captured_ns) / 1e6),
        capture_ms=round((time.perf_counter_ns() - start) / 1e6),
        preview_sha256=digest,
    )
    # Give the second event a separate receipt. Retain the original set of
    # choices, including defer/stop, without the intermediate capture option.
    data = {**event["data"], "follow_up_of": event["ref"]}
    data["rules"] = (
        "本次为补帧。先用 current_frame(ref) 读取新图，依据新图决策，"
        "仍缺证就 defer。理由写出可见状态和依据。"
        + data["rules"].removeprefix(channel_rules("plan", True))
    )
    return {
        **event,
        "data": data,
        "ref": "GA-CH-" + uuid4().hex[:12].upper(),
        "preview": digest,
    }, image
