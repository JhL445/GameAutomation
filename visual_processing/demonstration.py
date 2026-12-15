"""Game-neutral action segments. No dependency on a recognizer or desktop capture."""

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from ext_intf.launch import LaunchError
from ext_intf.frame_capture import _identity
from ext_intf.feedback import validate_after


class Trace:
    def __init__(self, directory, game, *, source, version=None, images=False):
        self.images = images
        self.directory = Path(directory)
        self.directory.mkdir(exist_ok=False, parents=True)
        self.game = game
        self.append(
            "begin",
            schema="gameplay-trace/v1",
            game=game,
            source=source,
            version=version,
            utc=datetime.now(timezone.utc).isoformat(),
        )
        self.previous = self.receipt = self.basis = None
        self.count = 0

    def append(self, kind, **data):
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            print(
                json.dumps(
                    dict(event=kind, at_ns=time.perf_counter_ns(), **data), ensure_ascii=False
                ),
                file=stream,
            )

    def record(self, frame):
        import cv2

        if frame.origin != "WGC" or frame.window.game != self.game:
            raise LaunchError("INVALID_SOURCE", "示范仅接受目标游戏的新帧。")
        prev = self.previous
        if prev and (
            frame.session_id != prev.session_id
            or _identity(frame.window) != _identity(prev.window)
            or frame.captured_ns <= prev.captured_ns
        ):
            raise LaunchError("STALE_FRAME", "示范会话或目标已变化。")
        if self.receipt:
            validate_after(self.receipt, self.basis, frame)
        self.count += 1
        if not self.images:
            self.previous = frame
            return
        name = f"{self.count:04d}.jpg"
        ok, jpeg = cv2.imencode(".jpg", frame.pixels[:, :, :3], [cv2.IMWRITE_JPEG_QUALITY, 94])
        if not ok:
            raise LaunchError("ENCODE_FAILED", "图像编码失败。")
        with (self.directory / name).open("xb") as output:
            output.write(jpeg)
        self.append(
            "frame",
            file=name,
            sha256=hashlib.sha256(jpeg).hexdigest(),
            frame=frame.metadata(),
            input_ready=frame.input_ready,
            dpi=frame.window.dpi,
            display_epoch=frame.window.display_epoch,
        )
        self.previous = frame

    def send(self, controller, command, intent):
        if self.basis is not None or self.previous is None:
            raise LaunchError("ACTION_DENIED", "每段示范只能发送一个动作。")
        self.basis = self.previous
        self.append("decision", intent=intent, command=asdict(command))
        try:
            self.receipt = controller.perform(self.basis, command)
        except Exception as exc:
            self.append("error", code=getattr(exc, "code", type(exc).__name__))
            raise
        self.append("receipt", **asdict(self.receipt))
        return self.receipt
