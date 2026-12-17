"""Optional single-producer stream. No input or game semantics."""

from threading import Condition, Event, Thread
import time

from .frame_capture import FrameCapture
from .launch import LaunchError


class LatestStream:
    def __init__(self, profile, observe, *, fps=30):
        self.profile, self.observe, self.fps = profile, observe, fps
        self.cv, self.stop = Condition(), Event()
        self.thread = Thread(target=self._produce)
        self.pending = self.error = None
        self.replaced = 0

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()

    def _produce(self):
        try:
            with FrameCapture(
                self.profile, fps=self.fps, realtime=True, reference_1080=True
            ) as cam:
                while not self.stop.is_set():
                    frame = cam.read()
                    value = self.observe(frame)
                    with self.cv:
                        self.replaced += int(self.pending is not None)
                        self.pending = frame, value
                        self.cv.notify()
        except Exception as exc:
            with self.cv:
                self.error = exc
                self.cv.notify()

    def take(self, after_ns=0, timeout=4):
        end = time.monotonic() + timeout
        with self.cv:
            while True:
                if self.error:
                    raise self.error
                if self.pending is not None:
                    frame, value = self.pending
                    self.pending = None
                    if (
                        min(frame.received_ns, frame.captured_ns) > after_ns
                        and time.perf_counter_ns() - frame.received_ns < 150_000_000
                    ):
                        return frame, value
                wait = end - time.monotonic()
                if wait <= 0:
                    raise LaunchError("FRAME_TIMEOUT", "实时流没有可用的新帧。")
                self.cv.wait(wait)
