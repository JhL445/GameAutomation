"""Local, opt-in visual samples. Export a complete pair or leave no published sample."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from tempfile import TemporaryDirectory

from dataset_paths import DATASET
from ext_intf.frame_capture import Frame
from .games import adapter_for
from ext_intf.launch import LaunchError
from .observation import SCHEMA, Observation
from .visual import WindowsOCR
from ext_intf.window_manager import WindowInfo

TRACE_ROOT = DATASET / "visual"
SAMPLE_SCHEMA = "gameautomation.sample.v1"
SEMANTIC_FIELDS = ("scene", "status", "detail", "facts", "elements", "issues")


def save_trace(observation: Observation, root: Path = TRACE_ROOT) -> Path:
    """Publish the PNG and JSON together in a unique session/frame directory."""
    return _publish(observation.frame, observation.as_dict(evidence=True), "observation.json", root)


def _sample_adapter(game):
    # A v2-only draft may collect raw samples without offering the legacy v1 reader.
    if game == "silverpalace":
        from .games import silverpalace

        return silverpalace
    return adapter_for(game)


def record_frame(frame: Frame, root: Path = TRACE_ROOT) -> Path:
    """Agent-first collection: no OCR, local prediction or inferred label."""
    adapter = _sample_adapter(frame.window.game)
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


def sample_image(path: Path, item: dict) -> Path:
    """Resolve immutable live images by digest. Never read a path from a sample."""
    image = path.with_name("frame.png")
    if image.is_file():
        return image
    base = TRACE_ROOT.parent / "vp-live"
    parts = path.absolute().relative_to(base).parts
    key = item["trace"]["sha256"]
    if (
        len(parts) != 7
        or parts[1:3] != ("dataset", "samples")
        or parts[-1] != "observation.json"
        or path.resolve(strict=True) != path.absolute()
        or not re.fullmatch(r"[a-f0-9]{64}", key)
    ):
        raise ValueError("invalid shared image reference")
    shared = base / "shared" / (key + ".png")
    if shared.resolve(strict=True) != shared:
        raise ValueError("redirected shared image")
    return shared


def load_sample(path: Path):
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise LaunchError("CAPTURE_UNAVAILABLE", "回放需要安装 requirements-capture.txt。") from exc

    try:
        item = json.loads(path.read_text(encoding="utf-8-sig"))
        source = item["source"]
        from .levels import GAMES, SCHEMA as V2

        if item["schema"] == V2:
            if (
                source["game"] not in GAMES
                or item["level"] not in ("L1", "L2", "L3")
                or item.get("coordinates") != "image_px"
                or not isinstance(item["requested"], list)
                or not all(isinstance(k, str) for k in item["requested"])
                or not all(k in item for k in ("scene", "facts", "objects", "elements", "quality"))
            ):
                raise ValueError("invalid v2 observation")
            expected_schema = source["game"] + ".observation.v2"
        else:
            adapter = _sample_adapter if item["schema"] == SAMPLE_SCHEMA else adapter_for
            expected_schema = adapter(source["game"]).GAME_SCHEMA
        if (
            item["schema"] not in (SCHEMA, SAMPLE_SCHEMA, V2)
            or item["game_schema"] != expected_schema
            or source["source"] != "WGC"
            or item["trace"]["image"] != "frame.png"
            or source["pixel_format"] != "BGRA8"
        ):
            raise ValueError("采集格式或版本不匹配")
        if item["schema"] == SCHEMA and (
            item["detail"] not in ("brief", "full")
            or not all(key in item for key in SEMANTIC_FIELDS)
        ):
            raise ValueError("观测记录缺少字段")
        # The image location is fixed. Do not follow arbitrary paths in a recording.
        png = sample_image(path, item).read_bytes()
        if sha256(png).hexdigest() != item["trace"]["sha256"]:
            raise ValueError("图像校验失败，文件损坏或图文错配")
        pixels = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
        width, height = source["client_size"]
        left, top, right, bottom = source["client_rect"]
        reference = tuple(source["image_size"]) if "image_size" in source else None
        if reference is not None:
            from ext_intf.reference import UHD, MODEL

            if (
                (width, height) != UHD
                or reference != MODEL
                or source["window_mode"] != "fullscreen_like"
            ):
                raise ValueError("不支持的参考图像尺寸")
        image_width, image_height = reference or (width, height)
        if (
            pixels is None
            or pixels.shape != (image_height, image_width, 4)
            or pixels.dtype != np.uint8
            or right - left != width
            or bottom - top != height
        ):
            raise ValueError("图像与客户区不匹配")
        pixels.flags.writeable = False
        # Retain recorded geometry for analysis only. No live process or window identity.
        rect = tuple(source["client_rect"])
        window = WindowInfo(
            pid=0,
            hwnd=0,
            thread_id=0,
            process_started=0,
            window_class="",
            title="",
            game=source["game"],
            monitor=source["monitor"],
            is_foreground=False,
            client_rect=rect,
            window_rect=rect,
            client_size=(width, height),
            dpi=source["dpi"],
            dpi_scale=source["dpi"] / 96,
            window_mode=source["window_mode"],
            is_minimized=False,
            is_maximized=False,
            has_frame=False,
            mode_reason="replay",
        )
        frame = Frame(
            source["session_id"],
            source["frame_id"],
            window,
            source["captured_ns"],
            source["received_ns"],
            source["ready_ns"],
            pixels,
            origin="REPLAY",
            input_ready=False,
            reference_size=reference,
        )
    except (KeyError, TypeError, ValueError, OSError, cv2.error) as exc:
        raise LaunchError("TRACE_INVALID", f"无法回放此样本。{exc}") from exc
    return item, frame


async def replay(path: Path, ocr: WindowsOCR | None = None, *, evidence=False, model=None) -> dict:
    """Run today's extractor against the original image, without opening the game."""
    recorded, frame = load_sample(Path(path))
    if recorded["schema"] == SAMPLE_SCHEMA:
        raise LaunchError(
            "LABEL_REQUIRED", "该样本没有历史预测，请先标注，再通过 visual_dataset 评估。"
        )
    from .processor import VisualProcessor
    from .levels import SCHEMA as V2

    processor = VisualProcessor(ocr=ocr, model=model)
    if recorded["schema"] == V2:
        # A single stored frame cannot reproduce previous-frame context or runtime.
        current = await processor.metadata(
            frame, level=recorded["level"], requested=recorded["requested"], evidence=evidence
        )
        current = json.loads(json.dumps(current, ensure_ascii=False))
        changed = [
            k for k in ("scene", "facts", "elements", "objects") if recorded[k] != current[k]
        ]
        changed.extend(
            "quality." + k
            for k in ("status", "issues")
            if recorded["quality"].get(k) != current["quality"][k]
        )
        return dict(
            state="REPLAYED", matched=not changed, changed_fields=changed, observation=current
        )
    result = await processor.process(frame, brief=recorded["detail"] == "brief", evidence=evidence)
    # Compare JSON values, not Python tuple vs. list or the original timing.
    current = json.loads(json.dumps(result.as_dict(evidence=evidence), ensure_ascii=False))
    changed = [k for k in SEMANTIC_FIELDS if recorded[k] != current[k]]
    return dict(state="REPLAYED", matched=not changed, changed_fields=changed, observation=current)
