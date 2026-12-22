"""Bounded VI history. Publishing never consumes the IA's observation queue."""

import time
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, replace
from math import isfinite
from threading import Condition
from weakref import ref

from .frame_capture import Frame, _geometry, _identity


class FrameReader:
    """A non-consuming view of a single capture. Returns detached, input-disabled frames."""

    def __init__(self, store):
        self._store = store

    @property
    def closed(self):
        with self._store._cv:
            return self._store._closed

    @staticmethod
    def _snapshot(frame):
        import numpy as np

        # Immutable backing storage, even if a consumer tries to re-enable writes.
        pixels = np.frombuffer(frame.pixels.tobytes(), dtype=frame.pixels.dtype).reshape(
            frame.pixels.shape
        )
        return replace(frame, pixels=pixels, input_ready=False, safety=None, _reader=None)

    def window_at(self, frame):
        """Freeze the trigger and at most one predecessor, never a later screen."""
        rows = self._store._select()
        for i, held in enumerate(rows):
            if held.frame_id != frame.frame_id:
                continue
            if (
                held.session_id != frame.session_id
                or held.captured_ns != frame.captured_ns
                or held.window != frame.window
                or held.origin != frame.origin
                or held.reference_size != frame.reference_size
            ):
                raise ValueError("Trigger does not belong to this stream")
            return FrameWindow(self._snapshot(held), self._snapshot(rows[i - 1]) if i else None)
        raise LookupError("Trigger is no longer in the stream")

    def get_latest_frame(self):
        return self._snapshot(self._store._select()[-1])

    def get_frame(self, frame_id):
        if type(frame_id) is not int or frame_id <= 0:
            raise ValueError("Positive frame id required")
        for frame in self._store._select():
            if frame.frame_id == frame_id:
                return self._snapshot(frame)
        raise LookupError("Frame not in this buffer")

    def get_frame_after(self, timestamp_ns, *, timeout=0, latest=False):
        """Use the capture clock, not the receipt time or wall clock."""
        if type(timestamp_ns) is not int or timestamp_ns < 0:
            raise ValueError("Invalid capture timestamp")
        available = self._store._select(timestamp_ns, timeout)
        return self._snapshot(available[-1 if latest else 0])

    def get_recent_frames(self, n):
        if type(n) is not int or n <= 0:
            raise ValueError("Positive count required")
        return tuple(self._snapshot(f) for f in self._store._select()[-n:])

    def get_latest_observation(self):
        """Return a copy of the last completed VP result, which can lag the newest frame."""
        with self._store._cv:
            self._store._expire()
            return deepcopy(self._store._observation)


@dataclass(frozen=True)
class FrameWindow:
    """Short-lived read-only evidence at one decision boundary, never an input basis."""

    trigger: Frame
    prior: Frame | None = None

    def __post_init__(self):
        t, p = self.trigger, self.prior
        if t.input_ready or t.safety is not None or t.pixels.flags.writeable:
            raise ValueError("Read-only trigger required")
        if p is not None and (
            p.input_ready
            or p.safety is not None
            or p.pixels.flags.writeable
            or p.session_id != t.session_id
            or p.origin != t.origin
            or _identity(p.window) != _identity(t.window)
            or _geometry(p.window) != _geometry(t.window)
            or p.window.display_key != t.window.display_key
            or p.reference_size != t.reference_size
            or p.frame_id >= t.frame_id
            or p.captured_ns >= t.captured_ns
        ):
            raise ValueError("Invalid history for this trigger")

    def get_frame(self, frame_id):
        for item in (self.trigger, self.prior):
            if item is not None and frame_id == item.frame_id:
                return item
        raise LookupError("Frame outside evidence window")

    @property
    def closed(self):
        return False


class FrameBuffer:
    """One producer, many readers. Raw immutable capture arrays stay in RAM only."""

    def __init__(self, game, *, origin="WGC", capacity=12, max_bytes=96 * 1024 * 1024, seconds=6):
        if (
            not game
            or origin not in ("WGC", "REPLAY")
            or type(capacity) is not int
            or type(max_bytes) is not int
            or min(capacity, max_bytes) < 1
            or not isfinite(seconds)
            or seconds <= 0
        ):
            raise ValueError("Invalid frame buffer configuration")
        self.game, self.origin = game, origin
        self.capacity, self.max_bytes = capacity, max_bytes
        self.horizon_ns = round(seconds * 1e9)
        self._cv = Condition()
        self._frames = deque()
        self._bytes = 0
        self._identity = self._last = self._observation = None
        self._closed = False
        self.reader = FrameReader(self)

    def clear(self):
        with self._cv:
            self._frames.clear()
            self._bytes = 0
            self._observation = None
            self._cv.notify_all()

    def close(self):
        with self._cv:
            self._closed = True
            self.clear()

    def _expire(self):
        if not self._frames:
            return
        now = self._frames[-1].captured_ns if self.origin == "REPLAY" else time.perf_counter_ns()
        while self._frames and (
            len(self._frames) > self.capacity
            or self._bytes > self.max_bytes
            or now - self._frames[0].captured_ns > self.horizon_ns
        ):
            old = self._frames.popleft()
            self._bytes -= old.pixels.nbytes
            if self._observation and self._observation["frame_id"] == old.frame_id:
                self._observation = None

    def publish(self, frame):
        """Store only owned capture frames. Ineligible live frames clear the visible history."""
        if not isinstance(frame, Frame):
            raise TypeError("Expected a captured Frame")
        w = frame.window
        identity = frame.session_id, _identity(w)
        with self._cv:
            if self._closed:
                raise RuntimeError("Frame buffer closed")
            if (
                not frame.session_id
                or w.game != self.game
                or frame.origin != self.origin
                or self._identity not in (None, identity)
                or (self.origin == "REPLAY" and frame.input_ready)
            ):
                self.clear()
                raise ValueError("Different capture session or origin")
            if self._last and (
                frame.frame_id <= self._last[0] or frame.captured_ns <= self._last[1]
            ):
                raise ValueError("Frame order regressed")
            self._identity, self._last = identity, (frame.frame_id, frame.captured_ns)
            if self.origin == "WGC" and (
                not frame.input_ready or w.is_minimized or not w.is_foreground
            ):
                self.clear()
                return
            if self._frames:
                prev = self._frames[-1]
                if (
                    _geometry(prev.window) != _geometry(w)
                    or prev.window.display_key != w.display_key
                    or prev.reference_size != frame.reference_size
                ):
                    self.clear()
            if frame.pixels.nbytes > self.max_bytes:
                self.clear()
                return
            if frame.pixels.flags.writeable:
                pixels = frame.pixels.copy()
                pixels.flags.writeable = False
                frame = replace(frame, pixels=pixels)
            self._frames.append(frame)
            self._bytes += frame.pixels.nbytes
            self._expire()
            self._cv.notify_all()

    def share(self, frame):
        self.publish(frame)
        return replace(frame, _reader=ref(self.reader))

    def observe(self, frame, *, scene, level, facts, issues=()):
        """Publish only lightweight metadata, without retaining VP's mutable observation."""
        with self._cv:
            self._expire()
            if (
                not self._frames
                or self._frames[-1].frame_id != frame.frame_id
                or self._frames[-1].session_id != frame.session_id
                or self._frames[-1].captured_ns != frame.captured_ns
            ):
                return
            self._observation = {
                "game": self.game,
                "frame_id": frame.frame_id,
                "captured_ns": frame.captured_ns,
                "scene": scene,
                "level": level,
                "facts": deepcopy(facts),
                "issues": list(issues),
            }

    def _select(self, after=-1, timeout=0):
        if not isfinite(timeout) or timeout < 0:
            raise ValueError("Invalid wait")
        end = time.monotonic() + timeout
        with self._cv:
            while not self._closed:
                self._expire()
                available = tuple(f for f in self._frames if f.captured_ns > after)
                if available:
                    return available
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise LookupError("No matching frame")
                self._cv.wait(remaining)
            raise LookupError("Frame buffer closed")
