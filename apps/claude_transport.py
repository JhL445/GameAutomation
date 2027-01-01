"""Choose once, before dispatch. A missing host never opens an interactive window."""

import time
from hashlib import sha256

from apps.claude_brief import channel_rules, project, research_rules
from apps.claude_channel import (
    PROTOCOL,
    conversation,
    event_hash,
    validate_answer,
    validate_event,
)
from apps.claude_cli import full_access
from apps.claude_owner import BLOCKED, ChannelBlocked
from apps.growth import atomic, read


def resident(cfg):
    """Only an identified, compatible and idle owner may take a new request."""
    from scripts.claude_channel_host import active_root, cli_owner, status

    mode = getattr(cfg, "transport", "cli")
    if mode == "cli":
        return None
    try:
        root = active_root(getattr(cfg, "scope_game", None))
    except RuntimeError:
        root = None
    if root is not None:
        host = read(root / "host.json")
        state = status(root, cfg)
        if state == "ready" and host.get("protocol") == PROTOCOL:
            return root
        if state in BLOCKED:
            raise ChannelBlocked(state)
        if state == "permissions_changed":
            raise BlockingIOError("Claude 工具权限已经更新，请退出旧终端并重开 claude-ga")
        if (
            state != "stopped"
            and (conversation(read(root / "identity.json")) or host.get("session")) == cfg.resume
            and not (root / "ended.json").exists()
        ):
            raise BlockingIOError(
                "Claude session is occupied by an incompatible or starting channel"
            )
    if mode in ("channels", "mobile"):
        if getattr(cfg, "scope_game", None):
            raise ConnectionError(
                f"{cfg.scope_game} 的通道未就绪。运行 claude-ga status 查看，claude-ga all 补开。"
            )
        raise ConnectionError("A ready native channel was explicitly required")
    if cli_owner(cfg.resume):
        raise BlockingIOError("Another application owns this session")
    return None


def make_event(req, image, *, allow_tools=False):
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
    prefix = channel_rules(req["kind"], image is not None)
    if req["game"] == "silverpalace" and data.get("control", {}).get("scope") == "sp_practice_v1":
        purpose = "零消耗选本" if req["phase"] == "plan" else "练习补丁"
        prefix += "仅使用本次图和状态，不操作桌面、不花费、不领取。"
    elif (
        req["game"] == "silverpalace"
        and data.get("control", {}).get("scope") == "sp_daily_review_v1"
    ):
        purpose = "每日异常恢复"
        prefix += "只读本次画面，决定回交 LA 的下一分支。不得直接操作桌面或付款。"
    elif req["game"] == "silverpalace":
        purpose = "示范标注"
        prefix += "仅看本次归档帧，禁止其他工具。只标注当前场景和画面证据，不规划操作或推断结果。"
    elif req.get("local") == "discovery":
        purpose = "学习复核"
        prefix += "除读本次图外禁用其他工具。"
    elif allow_tools and not data.get("control", {}).get("adaptive"):
        if image is None:
            prefix = "本次无附图。"
        prefix += research_rules(req["kind"])
        if (
            req["mode"] == "replay"
            and req["kind"] == "training"
            and req["game"] == "genshin"
            and (data.get("farm") or {}).get("lookup") is True
        ):
            prefix += (
                "本轮验证联网补查。须在本条请求内实际调用 WebSearch 或 WebFetch 核实公开资料后独立判断，"
                "不要沿用上轮回答或用缓存链接代替工具查询。若本轮工具无法取得有效资料则 defer。"
            )
        if (
            req["mode"] == "replay"
            and req["kind"] == "plan"
            and req["game"] == "wuthering"
            and req.get("candidate", {}).get("echo_route", {}).get("verify_research") is True
        ):
            prefix += (
                "本次为工具验证。以当前工具列表为准。"
                "使用 Read 阅读 docs/Ext-Agent-Handbook.md，使用 WebSearch 核实鸣潮无音区获取声骸的机制。"
                "理由中注明来源域名或工具失败情况。"
            )
    if req["mode"] == "replay" and data.get("control", {}).get("simulation_only") is True:
        prefix += "仅模拟当时可选动作，按同样的格式返回，禁止实际操作、启动或关闭任何程序。"
    rules = prefix + rules + f"reason 以「{title}·{purpose}{suffix}」开头，依据用一句短话。"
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


class ReadDeadline:
    """Two timers inside one immutable, bounded channel request."""

    def __init__(self, start, expires, record):
        self.start, self.expires, self.record = start, expires, record
        self.read_at = None

    def check(self, now, read_latest):
        if self.read_at is None and read_latest and now < self.start + 40:
            self.read_at = now
            self.record["first_read_s"] = round(now - self.start, 3)
        deadline = self.start + 40 if self.read_at is None else self.read_at + 25
        if now >= min(self.expires, deadline):
            self.record["timeout_stage"] = "image" if self.read_at is None else "decision"
            raise TimeoutError("Live review deadline reached")


def queued_only(cfg, ref):
    """Read only transport metadata on timeout. A claim is not proof of delivery to the model."""
    import json
    import re
    from pathlib import Path
    from uuid import UUID

    from apps.claude_channel import BASE, REF

    try:
        if not REF.fullmatch(ref) or str(UUID(cfg.resume)) != cfg.resume:
            return False
        project = re.sub("[^A-Za-z0-9]", "-", str(BASE.parents[1]))
        path = Path.home() / ".claude" / "projects" / project / (cfg.resume + ".jsonl")
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 512 * 1024))
            for line in reversed(stream.readlines()):
                if ref.encode("ascii") not in line:
                    continue
                row = json.loads(line)
                return (
                    row.get("type") == "queue-operation"
                    and row.get("operation") == "enqueue"
                    and f'ref="{ref}"' in str(row.get("content", ""))
                )
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return False


def send_event(root, cfg, event, image, cancel, *, bridge=None):
    from apps.claude_sessions import assert_game

    assert_game(cfg, event["game"])
    if getattr(cfg, "scope_game", None):
        from apps.claude_guide import load_guide
        from apps.claude_sessions import BASE as directory
        from apps.claude_sessions import profile_lock

        # Different games may review concurrently, but never rebind a live request.
        with profile_lock(cfg.scope_game):
            registry = read(directory / "routes.json")
            if (
                registry.get("mode") != "games"
                or registry.get("sessions", {}).get(event["game"]) != cfg.resume
            ):
                raise BlockingIOError("Game's configured channel has changed")
            # The independent patch experiment seals its exact prompt before
            # dispatch. Do not add hints or alter that evidence binding.
            if "kind" not in event or "propose_patch" in event["options"]:
                return _send_event(root, cfg, event, image, cancel, bridge=bridge)
            guide = load_guide(cfg.scope_game)
            identity = read(root / "identity.json")
            if conversation(identity) != cfg.resume or not identity.get("started"):
                raise BlockingIOError("Unverified game session")
            source = guide.source(root, identity)
            if not source:
                event = guide.refresh(event)
            answer, stats = _send_event(root, cfg, event, image, cancel, bridge=bridge)
            if not source:
                guide.acknowledge(root, identity)
            stats.update(guide_revision=guide.revision, guide_refreshed=not source)
            return answer, stats
    return _send_event(root, cfg, event, image, cancel, bridge=bridge)


def release_files(root, ref):
    """A Windows sharing violation during cleanup must not discard a verified reply."""
    for path in (root / "pending.json", root / (ref + ".png")):
        for delay in (0, 0.015, 0.035, 0.075, 0.15):
            if delay:
                time.sleep(delay)
            try:
                if path.name == "pending.json" and read(path).get("ref") != ref:
                    break
                path.unlink(missing_ok=True)
                break
            except PermissionError:
                continue


def check_delivery(root, ref, key, elapsed):
    """Separate publication to an MCP host from a model's response time."""
    sent = read(root / "sent.json")
    if sent.get("ref") == ref and sent.get("binding") == key:
        return True
    fault = read(root / "delivery-error.json")
    if fault.get("ref") == ref and fault.get("binding") == key:
        raise ConnectionError(f"Channel dispatch failed: {fault.get('error')}")
    if elapsed >= 12:
        raise TimeoutError("Channel did not acknowledge dispatch in 12s")
    return False


def _send_event(root, cfg, event, image, cancel, *, bridge=None):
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
    initial = status(root, cfg)
    if initial in BLOCKED:
        raise ChannelBlocked(initial)
    if initial != "ready" or occupied.get("expires", 0) > time.time():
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
        check_owner_at = time.monotonic() + 1
        acknowledged = False
        clock = None
        if (
            bridge is not None
            and event["game"] in ("nte", "genshin")
            and event["mode"] == "live"
            and event["kind"] == "review"
        ):
            clock = ReadDeadline(start, until, bridge.record)
        while time.monotonic() < until and time.time() < event["expires"]:
            if cancel and cancel.is_set():
                raise InterruptedError("Channel request cancelled")
            if clock:
                latest = False
                if clock.read_at is None and bridge.served:
                    fetched = read(root / "fetched.json")
                    latest = fetched.get("binding") == key and "latest" in fetched.get("views", [])
                clock.check(time.monotonic(), latest)
            receipt = read(reply)
            if not receipt:
                if (root / "ended.json").exists():
                    raise ConnectionError("Host stopped during request")
                if time.monotonic() >= check_owner_at:
                    if not acknowledged:
                        acknowledged = check_delivery(root, ref, key, time.monotonic() - start)
                    state = status(root, cfg)
                    if state in BLOCKED:
                        raise ChannelBlocked(state)
                    check_owner_at = time.monotonic() + 1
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
            timing = {
                "transport": "channels",
                "channel_ref": ref,
                "frame_read": fetched,
                "session_verified": True,
                "cli_wall_ms": round((time.monotonic() - start) * 1000),
            }
            if "kind" in event:
                from apps.claude_context import observe

                accounting = observe(root, cfg.resume, event)
                if accounting:
                    timing["context_usage"] = accounting
            return answer, timing
        raise TimeoutError("No bound response before deadline")
    except TimeoutError:
        if (
            bridge is not None
            and not bridge.served
            and event["mode"] == "live"
            and event["game"] == "genshin"
            and queued_only(cfg, ref)
        ):
            bridge.record["timeout_stage"] = "queue"
        raise
    finally:
        release_files(root, ref)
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
    from apps.claude_sessions import assert_game

    assert_game(cfg, req.get("game"))
    if cancel and cancel.is_set():
        raise InterruptedError("Cancelled")
    root = resident(cfg)
    if root is None:
        answer, stats = cli(cfg, req, payload)
        return answer, {**stats, "transport": "cli"}
    from ext_intf import LaunchError
    from ext_intf.windows import launch_lock

    event = make_event(req, image, allow_tools=full_access(cfg))
    from apps.claude_context import narrow

    narrow(event, read(root / "context.json"))
    # Hosts started before optional planning evidence support still own the
    # session. Negotiate before dispatch. Never resend or change the writer.
    if (
        event["data"].get("evidence") == "optional"
        and read(root / "mcp.json").get("plan_preview") is not True
    ):
        image = None
        event = make_event({**req, "preview_sha256": None}, None, allow_tools=full_access(cfg))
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
