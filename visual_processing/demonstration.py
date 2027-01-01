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
from visual_processing.inspection import emit


class Trace:
    def __init__(self, directory, game, *, source, version=None):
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
        self._last_image = None

    def append(self, kind, **data):
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            print(
                json.dumps(
                    dict(event=kind, at_ns=time.perf_counter_ns(), **data), ensure_ascii=False
                ),
                file=stream,
            )
        emit(
            "trace",
            getattr(self, "previous", None),
            segment=self.directory,
            game=self.game,
            event=kind,
            data=data,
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
        name = f"{self.count:04d}.jpg"
        ok, jpeg = cv2.imencode(".jpg", frame.pixels[:, :, :3], [cv2.IMWRITE_JPEG_QUALITY, 94])
        if not ok:
            raise LaunchError("ENCODE_FAILED", "图像编码失败。")
        # Legacy replays address every frame by filename. Share identical, immutable
        # image bytes within this segment without losing the timing or action log.
        target = self.directory / name
        digest = hashlib.sha256(jpeg).hexdigest()
        linked = False
        if self._last_image and self._last_image[1] == digest:
            prior = self._last_image[0]
            try:
                if (
                    not prior.is_symlink()
                    and hashlib.sha256(prior.read_bytes()).hexdigest() == digest
                ):
                    target.hardlink_to(prior)
                    linked = True
            except OSError:
                # Some destinations (including exFAT) have no hard links.
                pass
        if not linked:
            with target.open("xb") as output:
                output.write(jpeg)
        self._last_image = target, digest
        self.previous = frame
        self.append(
            "frame",
            file=name,
            sha256=digest,
            frame=frame.metadata(),
            input_ready=frame.input_ready,
            dpi=frame.window.dpi,
            display_epoch=frame.window.display_epoch,
        )

    def send_burst(self, controller, command, intent, first, frame, rotation):
        """Keep the exact authorization pair alive until a timed combat input returns."""
        from ext_intf.control import PULSED

        if self.game == "genshin":
            # The earlier proposal pair must already be in *this* trace.
            # Check all record() invariants before entering the timed section.
            prev = self.previous
            allowed = (
                command.operation in PULSED["genshin"]
                and prev is not None
                and prev.session_id == first.session_id
                and prev.frame_id < first.frame_id
                and first.frame_id + 1 == frame.frame_id
                and prev.captured_ns < first.captured_ns
                and _identity(prev.window) == _identity(first.window)
            )
        else:
            allowed = (
                self.game == "nte"
                and self.previous is None
                and command.operation in ("nte_chain", "nte_extend", "field_skill")
            )
        if (
            not allowed
            or self.basis is not None
            or self.receipt is not None
            or first.origin != "WGC"
            or frame.origin != "WGC"
            or first.window.game != self.game
            or frame.window.game != self.game
            or first.session_id != frame.session_id
            or _identity(first.window) != _identity(frame.window)
            or first.captured_ns >= frame.captured_ns
        ):
            raise LaunchError("ACTION_DENIED", "实时战斗样本不匹配")
        command.point(frame)
        self.basis = frame
        at = time.perf_counter_ns()
        error = None
        try:
            receipt = controller.perform(frame, command)
        except Exception as exc:
            error = exc
            raise
        finally:
            self.record(first)
            self.record(frame)
            if rotation:
                self.append("rotation", **rotation)
            self.append("decision", intent=intent, command=asdict(command), dispatch_ns=at)
            if error:
                self.append("error", code=getattr(error, "code", type(error).__name__))
        self.receipt = receipt
        self.append("receipt", **asdict(receipt))
        return receipt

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


def events(path):
    return [
        json.loads(line)
        for line in (Path(path) / "events.jsonl").read_text(encoding="utf8").splitlines()
    ]


def load_image(path, item):
    import cv2
    import numpy as np

    file = Path(item["file"])
    if file.name != item["file"] or file.suffix != ".jpg":
        raise ValueError("非法训练图片路径")
    data = (Path(path) / file).read_bytes()
    if hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise ValueError("示范样本校验失败")
    im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    frame = item["frame"]
    if "image_size" in frame and (
        frame["client_size"] != [3840, 2160] or frame["image_size"] != [1920, 1080]
    ):
        raise ValueError("不支持的参考图像尺寸")
    if im is None or list(im.shape[1::-1]) != frame.get("image_size", frame["client_size"]):
        raise ValueError("示范样本尺寸不符")
    return im
