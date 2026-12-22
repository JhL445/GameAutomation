"""Continuous, latest-only visual observations. Own neither IA decisions nor input."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from math import isfinite
from threading import Condition, Thread

from ext_intf.frame_buffer import FrameBuffer
from ext_intf.frame_capture import Frame, FrameCapture
from ext_intf.launch import LaunchError

from .observation import Observation
from .processor import VisualProcessor


@dataclass(frozen=True)
class VisionRequest:
    level: str
    fps: int
    fields: tuple[str, ...] = ()

    def __post_init__(self):
        if (
            self.level not in ("L1", "L2", "L3")
            or type(self.fps) is not int
            or not 1 <= self.fps <= 30
        ):
            raise ValueError("Require L1..L3 and 1..30 FPS")
        if not isinstance(self.fields, tuple) or not all(isinstance(k, str) for k in self.fields):
            raise ValueError("fields must be a tuple of names")


@dataclass(frozen=True)
class StreamItem:
    observation: Observation
    request: VisionRequest
    started_ns: int
    ready_ns: int
    decision: object | None = None


class ObservationStream:
    """One worker owns capture and OCR. The IA supplies the scene policy.

    Use a dedicated processor per stream. Only replay sources are accepted via
    the offline constructor. No replay frame is promoted to a live observation.
    """

    def __init__(self, profile, policy, *, processor=None):
        if profile.game != policy.game:
            raise ValueError("Profile and perception policy disagree")
        self.game = profile.game
        self.policy = policy
        self.processor = processor if processor is not None else VisualProcessor()
        self.source = lambda: FrameCapture(
            profile, fps=policy.limit, realtime=policy.limit > 5, reference_1080=True
        )
        self.offline = False
        self._history = FrameBuffer(self.game)
        self.cv = Condition()
        self.pending = None
        self.error = None
        self.override = None
        self.follow_upgrades = False
        self.epoch = 0
        self.produced = self.replaced = self.cancelled = 0
        self.closed = False
        self.thread = Thread(target=self._run, name=f"VP-{self.game}")

    @classmethod
    def replay(cls, policy, source, *, processor=None):
        from types import SimpleNamespace

        result = cls(SimpleNamespace(game=policy.game), policy, processor=processor)
        result.offline = True
        result._history = FrameBuffer(result.game, origin="REPLAY")
        result.source = source
        return result

    @property
    def frames(self):
        """Non-consuming frame and VP history, independent of take()."""
        return self._history.reader

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        with self.cv:
            self.closed = True
            self.pending = None
            self.cv.notify_all()
        self.thread.join()
        self._history.close()

    def request(self, request: VisionRequest | None, *, follow_upgrades=False):
        """Pin a request, allow IA retries for this task, or resume defaults with None."""
        if request is not None and request.fps > self.policy.limit:
            raise ValueError("Request exceeds this game's rate limit")
        with self.cv:
            if self.closed:
                raise RuntimeError("Stream closed")
            if request != self.override or follow_upgrades != self.follow_upgrades:
                self.follow_upgrades = follow_upgrades
                self.epoch += 1
                self.override = request
                self.pending = None
                self.cv.notify_all()

    def _run(self):
        try:
            asyncio.run(self._produce())
        except Exception as exc:  # noqa: BLE001 - forward worker errors to take()
            self._history.close()
            with self.cv:
                self.error = exc
                self.pending = None
        finally:
            with self.cv:
                self.closed = True
                self.cv.notify_all()

    def _wait_until(self, due, generation):
        with self.cv:
            delay = (due - time.perf_counter_ns()) / 1e9
            # Windows condition waits can round to the next timer tick.
            # Finish the last tick with the high-resolution sleep timer,
            # outside the lock and without changing system timer resolution.
            if delay > 0.016:
                self.cv.wait_for(
                    lambda: self.closed or self.epoch != generation,
                    delay - 0.016,
                )
            tail = (due - time.perf_counter_ns()) / 1e9
            interrupted = self.closed or self.epoch != generation
        if not interrupted and tail > 0:
            time.sleep(tail)

    async def _produce(self):
        self.processor.prepare(self.game)
        with self.source() as camera:
            plan = self.policy.select(None)
            due = 0
            generation = 0
            retry = None
            while True:
                self._wait_until(due, generation)
                with self.cv:
                    if self.closed:
                        return
                    if generation != self.epoch:
                        retry = None
                    generation = self.epoch
                    req = retry or self.override or plan
                if req.fps > self.policy.limit:
                    raise ValueError("Policy exceeds capture rate")
                start = time.perf_counter_ns()
                try:
                    frame = camera.read()
                except StopIteration:
                    if not self.offline:
                        raise
                    return
                if frame.window.game != self.game or frame.origin != (
                    "REPLAY" if self.offline else "WGC"
                ):
                    raise LaunchError("STREAM_SOURCE", "Unexpected frame source")
                if isinstance(frame, Frame):
                    frame = self._history.share(frame)
                result = await self.processor.process(
                    frame, level=req.level, requested=req.fields, temporal=True
                )
                ready = time.perf_counter_ns()
                with self.cv:
                    if self.closed:
                        return
                    if generation != self.epoch:
                        self.cancelled += 1
                        due = 0
                        continue
                    # The game IA owns both the cadence and any escalation.
                    decision = None
                    if hasattr(self.policy, "decide") and hasattr(result, "confidence"):
                        decision = self.policy.decide(result)
                    upgrade = decision.request if decision is not None else None
                    if upgrade and (
                        upgrade.level <= req.level or set(upgrade.fields) != set(req.fields)
                    ):
                        raise ValueError(
                            "upgrade must increase depth and preserve requested fields"
                        )
                    retry = upgrade if self.override and self.follow_upgrades else None
                    # Clearing an explicit task must not leak its requested fields
                    # into the next scene-driven observation.
                    plan = (upgrade if self.override is None else None) or self.policy.select(
                        result
                    )
                    self.produced += 1
                    if isinstance(frame, Frame):
                        self._history.observe(
                            frame,
                            scene=result.scene,
                            level=req.level,
                            facts=result.facts,
                            issues=getattr(result, "issues", ()),
                        )
                    self.replaced += int(self.pending is not None)
                    self.pending = StreamItem(result, req, start, ready, decision)
                    self.cv.notify_all()
                    # Slow OCR never causes a later burst of catch-up requests.
                    due = start + round(1e9 / (retry or self.override or plan).fps)

    def take(self, *, after_ns=0, timeout=4, max_age_ms=500):
        """Require a later source frame. This is not permission to send control."""
        if not (isfinite(timeout) and timeout > 0 and isfinite(max_age_ms) and max_age_ms > 0):
            raise ValueError("positive timeout and age required")
        deadline = time.monotonic() + timeout
        with self.cv:
            while True:
                if self.error is not None:
                    raise self.error
                if self.pending is not None:
                    item, self.pending = self.pending, None
                    f = item.observation.frame
                    if min(f.received_ns, f.captured_ns) > after_ns and (
                        self.offline
                        or 0 <= time.perf_counter_ns() - f.captured_ns < max_age_ms * 1e6
                    ):
                        return item
                if self.closed:
                    raise StopIteration
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LaunchError("FRAME_TIMEOUT", "No matching fresh observation")
                self.cv.wait(remaining)
