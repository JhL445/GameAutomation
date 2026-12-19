"""Retry only the current failed challenge, before any reward interaction."""

from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.demonstration import Trace


def retry_defeat(profile, owner, vision, folder, *, guard):
    trace = Trace(folder, "wuthering", source="local", version=vision.version)
    with (
        FrameCapture(profile, reference_1080=True, fps=4) as cam,
        InputController(profile, allow_elevation=True) as ctrl,
    ):
        previous = None
        for _ in range(6):
            guard()
            frame = cam.read()
            w = frame.window
            if not (
                frame.input_ready
                and frame.origin == "WGC"
                and w.is_foreground
                and (w.pid, w.hwnd, w.process_started) == owner
            ):
                raise LaunchError("INSTANCE_CHANGED", "失败页窗口已变化")
            proof = vision.retry_button(frame.pixels)
            if not proof:
                previous = None
                continue
            trace.record(frame)
            trace.append("defeat", labels=proof, frame_id=frame.frame_id)
            if (
                previous
                and previous.frame_id + 1 == frame.frame_id
                and (0 < frame.captured_ns - previous.captured_ns < 1_000_000_000)
            ):
                guard()
                cmd = Command.for_frame(frame, "click_element", tuple(proof[-1]["box"]))
                receipt = trace.send(ctrl, cmd, "retry_defeat")
                after = cam.read()
                validate_after(receipt, frame, after)
                trace.record(after)
                return
            previous = frame
    raise LaunchError("UNVERIFIED", "未核实失败标题与重新挑战、退出副本两个按钮")
