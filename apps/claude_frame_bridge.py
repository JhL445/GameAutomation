"""Read-only, request-scoped bridge between the resident MCP process and the VI owner."""

import base64
import json
import time
from hashlib import sha256
from uuid import uuid4

from apps.claude_brief import channel_rules
from apps.claude_channel import event_hash, running
from apps.claude_recapture import _check_frame
from apps.growth import atomic, read
from apps.terra import preview
from ext_intf.frame_buffer import FrameWindow


def selection(args, anchor):
    """No path, session, window or other process identifiers may come from the model."""
    view = args.get("view", "history")
    if (
        view not in ("history", "latest", "pair")
        or set(args) - {"ref", "view", "frame_id"}
        or (
            "frame_id" in args
            and (
                view == "latest" or type(args["frame_id"]) is not int or args["frame_id"] != anchor
            )
        )
    ):
        raise ValueError("Frame outside the offered scope")
    return ("history", "latest") if view == "pair" else (view,)


def _paths(root, event):
    return tuple(root / (event["ref"] + suffix) for suffix in (".query.json", ".images.json"))


def request_frames(root, sid, event, args):
    """MCP side. Ask the IA process for a projection. Never open a capture source here."""
    source = event["data"]["frame_source"]
    if "latest_id" in source and "view" not in args:
        args = {**args, "view": "latest" if "frame_id" not in args else "history"}
    kinds = selection(args, source["frame_id"])
    if source.get("latest_id") == source["frame_id"] and "history" in kinds:
        raise ValueError("No preceding frame")
    key = event_hash(event)
    receipt = root / "fetched.json"
    previous = read(receipt)
    seen = previous["views"] if previous.get("binding") == key else []
    if set(seen).intersection(kinds):
        raise ValueError("Already read")
    query, result = _paths(root, event)
    nonce = uuid4().hex
    end = time.monotonic() + min(5, event["expires"] - time.time())
    try:
        atomic(query, {"binding": key, "nonce": nonce, "args": args})
        while time.monotonic() < end:
            if not running(root, sid) or event_hash(read(root / "pending.json")) != key:
                break
            response = read(result)
            if response.get("nonce") != nonce:
                time.sleep(0.015)
                continue
            if response.get("binding") != key or response.get("error"):
                break
            images = response["images"]
            if [x["view"] for x in images] != list(kinds):
                break
            content = []
            for entry in images:
                data = entry.pop("data")
                if sha256(base64.b64decode(data, validate=True)).hexdigest() != entry["sha256"]:
                    raise ValueError("Frame payload changed")
                label = {k: entry[k] for k in ("view", "frame_id", "captured_ns")}
                content.extend(
                    [
                        {
                            "type": "text",
                            "text": json.dumps(label, separators=(",", ":")),
                        },
                        {"type": "image", "mimeType": "image/png", "data": data},
                    ]
                )
            if (
                event_hash(read(root / "pending.json")) != key
                or not running(root, sid)
                or time.time() >= event["expires"]
            ):
                break
            atomic(receipt, {"binding": key, "views": [*seen, *kinds], "nonce": nonce})
            return {"content": content}
        raise ValueError("No fresh image in this request")
    finally:
        query.unlink(missing_ok=True)
        result.unlink(missing_ok=True)


class FrameBridge:
    """The IA services at most two distinct reads under the active event lock."""

    def __init__(self, frame, reader, record):
        self.anchor, self.reader = frame, reader
        self.fixed = isinstance(reader, FrameWindow)
        self.width = 1600
        self.record = record
        self.served = record["frame_reads"] = []
        self.last = None
        self.attempts = 0

    def anchor_preview(self, event):
        """Resolve the request's original frame from this VI session, even on older hosts."""
        f = self.anchor
        held = self.reader.get_frame(f.frame_id)
        image = preview(held.pixels)
        if event["kind"] == "review" and sha256(image).hexdigest() != event["preview"]:
            self.width = 960
            image = preview(held.pixels, max_width=self.width)
        if (
            held.session_id != f.session_id
            or held.captured_ns != f.captured_ns
            or held.window.game != event["game"]
            or held.origin != f.origin
            or held.window != f.window
            or held.reference_size != f.reference_size
            or held.origin != {"live": "WGC", "replay": "REPLAY"}[event["mode"]]
            or (self.fixed and held is not self.reader.trigger)
            or sha256(image).hexdigest() != event["preview"]
        ):
            raise ValueError("Anchor does not match frame buffer")
        return image

    def offer(self, event):
        f = self.anchor
        body = dict(event["data"])
        if self.fixed:
            prior = self.reader.prior
            base = prior or f
            body["frame_source"] = {
                "frame_id": base.frame_id,
                "captured_ns": base.captured_ns,
                "latest_id": f.frame_id,
                "latest_ns": f.captured_ns,
            }
            mandatory = event["kind"] == "review"
            select = (
                "复核必须用 current_frame(ref,view) 读 latest 触发帧。按此帧判定场景。"
                if mandatory
                else "优先用数据，证据不足才用 current_frame(ref,view) 读 latest 当前依据帧。"
            )
            extra = (
                "需对比时可用 pair 合读，或另读 history 前帧。每帧限一次。"
                if prior
                else "本次只有 latest。"
            )
            body["rules"] = (
                select + extra + body["rules"].removeprefix(channel_rules(event["kind"], True))
            )
            return {**event, "data": body}
        body["frame_source"] = {"frame_id": f.frame_id, "captured_ns": f.captured_ns}
        task = (
            "核对历史日常奖励状态、最新特训状态与推荐关卡，理由简述两页依据。候选不证明推荐。"
            if event["mode"] == "replay"
            and event["game"] == "zzz"
            and not (body.get("snapshot") or {}).get("stage")
            else ""
        )
        body["rules"] = (
            task + "仅当证据不足时按需用 current_frame(ref,view)。"
            "history 读 frame_source 的历史帧，latest 取更新的最新帧，pair 一次读两帧。"
            "每种图最多一次，信息足够直接决策。"
            + body["rules"].removeprefix(channel_rules("plan", True))
        )
        return {**event, "data": body}

    def _view(self, kind, event, cancel):
        if self.fixed:
            frame = self.reader.prior if kind == "history" else self.reader.trigger
            if frame is None:
                raise ValueError("No preceding frame")
        elif kind == "history":
            frame = self.reader.get_frame(self.anchor.frame_id)
            if (
                frame.session_id != self.anchor.session_id
                or frame.captured_ns != self.anchor.captured_ns
            ):
                raise ValueError("Wrong historical capture")
        else:
            # A more recent frame may have arrived during model inference.
            end = time.monotonic() + min(3, event["expires"] - time.time())
            while True:
                if cancel and cancel.is_set():
                    raise InterruptedError("Cancelled while waiting for VI")
                left = end - time.monotonic()
                if left <= 0:
                    raise LookupError("No newer frame")
                try:
                    frame = self.reader.get_frame_after(
                        self.anchor.captured_ns, timeout=min(0.1, left), latest=True
                    )
                    break
                except LookupError:
                    if self.reader.closed:
                        raise
            _check_frame(self.anchor, frame, event["mode"], 0)
            if (
                event["mode"] == "live"
                and not 0 <= time.perf_counter_ns() - frame.captured_ns <= 1_500_000_000
            ):
                raise ValueError("Expired live preview")
        # The daily receipt only needs its large headings. Keep F2 text at full detail.
        width = (
            960
            if not self.fixed
            and kind == "history"
            and event["game"] == "zzz"
            and event["mode"] == "replay"
            else self.width
        )
        image = preview(frame.pixels, max_width=width)
        if len(image) > 5000000:
            raise ValueError("Preview too large")
        return {
            "view": kind,
            "frame_id": frame.frame_id,
            "captured_ns": frame.captured_ns,
            "sha256": sha256(image).hexdigest(),
            "width_limit": width,
            "data": base64.b64encode(image).decode("ascii"),
        }

    def service(self, root, event, key, cancel):
        query, result = _paths(root, event)
        req = read(query)
        nonce = req.get("nonce")
        if not nonce or nonce == self.last or req.get("binding") != key or self.attempts >= 3:
            return
        self.last = nonce
        self.attempts += 1
        response = {"binding": key, "nonce": nonce}
        start = time.monotonic()
        try:
            args = req["args"]
            views = selection(args, event["data"]["frame_source"]["frame_id"])
            if args["ref"] != event["ref"] or {x["view"] for x in self.served}.intersection(views):
                raise ValueError("Duplicate or mismatched query")
            # Wait for the newer frame first. A pair is invalid if the anchor was
            # evicted or the window changed during that wait.
            frames = {view: self._view(view, event, cancel) for view in reversed(views)}
            images = [frames[view] for view in views]
            if (
                time.time() >= event["expires"]
                or event_hash(read(root / "pending.json")) != key
                or read(query).get("nonce") != nonce
                or self.reader.closed
            ):
                raise ValueError("Stale request")
            elapsed = round((time.monotonic() - start) * 1000)
            self.served.extend(
                {
                    **{k: v for k, v in item.items() if k != "data"},
                    "batch": self.attempts,
                    "ready_ms": elapsed,
                }
                for item in images
            )
            response["images"] = images
        except (LookupError, ValueError, TypeError):
            response["error"] = True
        atomic(result, response)

    def verify(self, receipt, fetched):
        if bool(self.served) != fetched or (
            fetched
            and (
                receipt.get("nonce") != self.last
                or receipt.get("views") != [x["view"] for x in self.served]
            )
        ):
            raise ValueError("Unconfirmed frame reads")

    def cleanup(self, root, event):
        for path in _paths(root, event):
            path.unlink(missing_ok=True)
