"""Local, opt-in visual samples. Export a complete pair or leave no published sample."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from tempfile import TemporaryDirectory

from ext_intf.frame_capture import Frame
from .games import adapter_for
from ext_intf.launch import LaunchError
from .observation import Observation

TRACE_ROOT = Path(__file__).resolve().parents[1] / "traces" / "visual"
SAMPLE_SCHEMA = "gameautomation.sample.v1"
SEMANTIC_FIELDS = ("scene", "status", "detail", "facts", "elements", "issues")


def save_trace(observation: Observation, root: Path = TRACE_ROOT) -> Path:
    """Publish the PNG and JSON together in a unique session/frame directory."""
    return _publish(observation.frame, observation.as_dict(evidence=True), "observation.json", root)


def record_frame(frame: Frame, root: Path = TRACE_ROOT) -> Path:
    """Agent-first collection: no OCR, local prediction or inferred label."""
    adapter = adapter_for(frame.window.game)
    adapter.check_layout(frame)
    source = {
        **frame.metadata(),
        "dpi": frame.window.dpi,
        "window_mode": frame.window.window_mode,
        "process_started": frame.window.process_started,
    }
    item = dict(schema=SAMPLE_SCHEMA, game_schema=adapter.GAME_SCHEMA, source=source)
    return _publish(frame, item, "sample.json", root)


def _publish(frame, item, filename, root):
    import cv2

    if frame.origin != "WGC":
        raise LaunchError("REPLAY_FRAME", "回放不生成新的采集记录。")
    if (
        not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", frame.session_id)
        or type(frame.frame_id) is not int
        or frame.frame_id < 1
    ):
        raise LaunchError("TRACE_INVALID", "无效的会话或帧号。")
    parent = Path(root) / frame.window.game / frame.session_id
    target = parent / f"{frame.frame_id:06d}"
    try:
        parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise LaunchError("TRACE_EXISTS", "该帧已有记录，不覆盖原样本。")
        ok, png = cv2.imencode(".png", frame.pixels, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise LaunchError("ENCODE_FAILED", "无法编码采集帧。")
        item["trace"] = dict(
            image="frame.png",
            sha256=sha256(png).hexdigest(),
            saved_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        )
        with TemporaryDirectory(prefix=".writing-", dir=parent) as staging:
            stage = Path(staging)
            (stage / "frame.png").write_bytes(png)
            (stage / filename).write_text(
                json.dumps(item, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                encoding="utf8",
            )
            # Windows may briefly hold a fresh PNG open for indexing. Retry publication only.
            for wait in (0.03, 0.1, 0.25, None):
                try:
                    stage.rename(target)
                    break
                except PermissionError:
                    if wait is None or target.exists():
                        raise
                    time.sleep(wait)
        return target / filename
    except (OSError, cv2.error) as exc:
        raise LaunchError("TRACE_WRITE_FAILED", f"样本写入失败，未确认保存。{exc}") from exc
