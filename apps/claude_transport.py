"""Choose once, before dispatch. A missing host never opens an interactive window."""

import time
from hashlib import sha256

from apps.claude_brief import channel_rules, project
from apps.claude_channel import PROTOCOL, event_hash, validate_answer, validate_event
from apps.growth import atomic, read


def resident(cfg):
    """Only an identified, compatible and idle owner may take a new request."""
    from scripts.claude_channel_host import active_root, cli_owner, status

    mode = getattr(cfg, "transport", "cli")
    if mode == "cli":
        return None
    try:
        root = active_root()
    except RuntimeError:
        root = None
    if root is not None:
        host = read(root / "host.json")
        state = status(root, cfg)
        if state == "ready" and host.get("protocol") == PROTOCOL:
            return root
        if (
            state != "stopped"
            and host.get("session") == cfg.resume
            and not (root / "ended.json").exists()
        ):
            raise BlockingIOError(
                "Claude session is occupied by an incompatible or starting channel"
            )
    if mode in ("channels", "mobile"):
        raise ConnectionError("A ready native channel was explicitly required")
    if cli_owner(cfg.resume):
        raise BlockingIOError("Another application owns this session")
    return None


def make_event(req, image):
    from apps.claude_control import _public, decision_fields

    if req["kind"] == "training":
        if req.get("preview_sha256") != (sha256(image).hexdigest() if image is not None else None):
            raise ValueError("Training image mismatch")
        data = _public(req["training"])
        options = [*data["choices"], "defer"]
        rules = project(data, req["game"], req["kind"])
    else:
        data, rules = decision_fields(req, image)
        options = list(data["allowed"])
    # The phone may render only the final assistant message. Keep the hint
    # in the human-readable reason, separate from the fields the IA executes.
    title = "原神" if req["kind"] == "training" else data["game"]
    purpose = "异常复核" if req["kind"] == "review" else "养成"
    suffix = "·回放" if req["mode"] == "replay" else ""
    if image is not None and req["kind"] != "review":
        data["evidence"] = "optional"
    rules = (
        channel_rules(req["kind"], image is not None)
        + rules
        + f"reason 以「{title}·{purpose}{suffix}」开头，依据用一句短话。"
    )
    data.pop("ref", None)
    event = {
        "ref": "GA-CH-" + req["id"][:12].upper(),
        "game": req["game"],
        "mode": req["mode"],
        "kind": req["kind"],
        "data": {"rules": rules, **data},
        "options": options,
        "expires": req["expires"] - 0.35,
        "preview": sha256(image).hexdigest() if image is not None else None,
    }
    validate_event(event)
    return event


def send_event(root, cfg, event, image, cancel, *, bridge=None):
    from scripts.claude_channel_host import status

    validate_event(event)
    start = time.monotonic()
    until = start + event["expires"] - time.time()
    key = event_hash(event)
    ref = event["ref"]
    pending = root / "pending.json"
    preview = root / (ref + ".png")
    reply = root / (ref + ".json")
    occupied = read(pending)
    if status(root, cfg) != "ready" or occupied.get("expires", 0) > time.time():
        raise BlockingIOError("Channel is busy or closed")
    if cancel and cancel.is_set():
        raise InterruptedError("Cancelled before dispatch")
    if reply.exists() or (root / (ref + ".claimed")).exists():
        raise ValueError("Duplicate channel request")
    if occupied:
        # Only discard a known expired image in this host's private directory.
        from apps.claude_channel import REF

        if REF.fullmatch(str(occupied.get("ref", ""))):
            for suffix in (".png", ".query.json", ".images.json"):
                (root / (occupied["ref"] + suffix)).unlink(missing_ok=True)
    try:
        if image is not None:
            if sha256(image).hexdigest() != event["preview"] or len(image) > 5000000:
                raise ValueError("Invalid channel image")
            if bridge is None:
                preview.write_bytes(image)
        requested = time.time()
        atomic(pending, event)
        while time.monotonic() < until and time.time() < event["expires"]:
            if cancel and cancel.is_set():
                raise InterruptedError("Channel request cancelled")
            receipt = read(reply)
            if not receipt:
                if (root / "ended.json").exists():
                    raise ConnectionError("Host stopped during request")
                if bridge is not None:
                    bridge.service(root, event, key, cancel)
                time.sleep(0.025 if bridge is not None else 0.04)
                continue
            sent = read(root / "sent.json")
            if (
                receipt.get("session") != cfg.resume
                or receipt.get("binding") != key
                or sent.get("binding") != key
                or sent.get("ref") != ref
                or not requested <= sent["at"] <= receipt["at"] < event["expires"]
                or status(root, cfg) != "ready"
                or event_hash(read(pending)) != key
                or receipt.get("rejected")
            ):
                raise ValueError("Channel rejected or different binding")
            ledger = read(root / "fetched.json")
            fetched = ledger.get("binding") == key
            if bridge is not None:
                bridge.verify(ledger, fetched)
                if event["kind"] == "review" and "latest" not in ledger.get("views", []):
                    raise ValueError("Missing trigger evidence")
            if event["kind"] == "review" and not fetched:
                raise ValueError("Frame not fetched")
            answer = validate_answer(event, receipt["response"]).copy()
            answer.pop("ref")
            return answer, {
                "transport": "channels",
                "channel_ref": ref,
                "frame_read": fetched,
                "session_verified": True,
                "cli_wall_ms": round((time.monotonic() - start) * 1000),
            }
        raise TimeoutError("No bound response before deadline")
    finally:
        if read(pending).get("ref") == ref:
            pending.unlink(missing_ok=True)
        preview.unlink(missing_ok=True)
        if bridge is not None:
            bridge.cleanup(root, event)


def _plan_exchange(root, cfg, event, image, cancel, recapture, record):
    """Keep both evidence rounds under one writer lock, host and deadline."""
    from apps.claude_recapture import REQUEST, fresh_event, offer

    start = time.monotonic()
    if record is None:
        raise ValueError("Missing capture ledger")
    from ext_intf.frame_buffer import FrameReader

    if isinstance(recapture[1], FrameReader):
        from apps.claude_frame_bridge import FrameBridge

        bridge = FrameBridge(*recapture, record)
        try:
            image = bridge.anchor_preview(event)
        except LookupError as exc:
            raise ValueError("Frame no longer available") from exc
        if read(root / "mcp.json").get("frame_buffer") == 1:
            record["frame_transport"] = "native"
            return send_event(root, cfg, bridge.offer(event), image, cancel, bridge=bridge)
        record["frame_transport"] = "legacy"
        record.pop("frame_reads")
    first = offer(event, buffered=isinstance(recapture[1], FrameReader))
    answer, stats = send_event(root, cfg, first, image, cancel)
    if answer["choice"] != REQUEST:
        return answer, stats
    audit = {
        "channel_ref": stats["channel_ref"],
        "frame_read": stats["frame_read"],
        "elapsed_ms": stats["cli_wall_ms"],
        "choice": REQUEST,
        "verified": stats["session_verified"],
    }
    record["recapture"] = audit
    if not stats["frame_read"]:
        raise ValueError("New frame requested without reading the current preview")
    if resident(cfg) != root:
        raise ConnectionError("Channel host changed before capture")
    follow_up, fresh = fresh_event(event, recapture, audit, cancel)
    if resident(cfg) != root:
        raise ConnectionError("Channel host changed during capture")
    final, result = send_event(root, cfg, follow_up, fresh, cancel)
    if not result["frame_read"] or final["choice"] == REQUEST:
        raise ValueError("Unverified follow-up decision")
    result["cli_wall_ms"] = round((time.monotonic() - start) * 1000)
    return final, result


def exchange(cfg, req, payload, cli, *, image=None, cancel=None, recapture=None, record=None):
    """Select one transport for this event. Never redispatch a timeout or rejection."""
    if cancel and cancel.is_set():
        raise InterruptedError("Cancelled")
    root = resident(cfg)
    if root is None:
        answer, stats = cli(cfg, req, payload)
        return answer, {**stats, "transport": "cli"}
    from ext_intf import LaunchError
    from ext_intf.windows import launch_lock

    event = make_event(req, image)
    # Hosts started before optional planning evidence support still own the
    # session. Negotiate before dispatch. Never resend or change the writer.
    if (
        event["data"].get("evidence") == "optional"
        and read(root / "mcp.json").get("plan_preview") is not True
    ):
        image = None
        event = make_event({**req, "preview_sha256": None}, None)
    try:
        with launch_lock("channel.replay." + cfg.resume):
            if recapture is not None and image is not None:
                from ext_intf.frame_buffer import FrameWindow

                if isinstance(recapture[1], FrameWindow):
                    from apps.claude_frame_bridge import FrameBridge

                    if record is None:
                        raise ValueError("Missing VI evidence ledger")
                    if event["kind"] not in read(root / "mcp.json").get("frame_scopes", ()):
                        record["frame_transport"] = "single"
                        return send_event(root, cfg, event, image, cancel)
                    bridge = FrameBridge(*recapture, record)
                    record["frame_transport"] = "native"
                    try:
                        image = bridge.anchor_preview(event)
                    except LookupError as exc:
                        raise ValueError("Trigger outside the supplied evidence") from exc
                    return send_event(root, cfg, bridge.offer(event), image, cancel, bridge=bridge)
            if recapture is not None and image is not None and event["kind"] == "plan":
                return _plan_exchange(root, cfg, event, image, cancel, recapture, record)
            return send_event(root, cfg, event, image, cancel)
    except LaunchError as exc:
        raise BlockingIOError("Concurrent channel writer") from exc
