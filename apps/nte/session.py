"""Single-window capture and postcondition checks. Actual input is explicit."""

import time
from pathlib import Path

from dataset_paths import DATASET
from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view
from visual_processing.demonstration import Trace

from .agent import VERSION

ROOT = Path(__file__).resolve().parents[2]
TRACES = DATASET / "nte"


class Session:
    def __init__(self, camera, controller, vision, owner, folder=None, *, processor=None):
        from apps.paired_control import PairGate
        from apps.state_watch import Streak

        self.processor = processor
        self.gate = PairGate("nte") if processor else None
        self.next_sample = 0
        self.entry_streak = Streak()
        self.camera, self.controller, self.vision = camera, controller, vision
        self.owner = owner
        self.folder = folder
        self.guard = None
        self.serial = 0
        self.focus_requested = False
        self.last = None
        self.receipt = None
        self.trace = None
        self.pair = None

    def observe(self, timeout=35, *, expected=None, active=None, opening=False):
        self.pair = None
        end = time.monotonic() + timeout
        prev = None
        last_marker = None
        victory_since = None
        asked_windows = False
        while time.monotonic() < end:
            try:
                if self.gate:
                    delay = self.next_sample - time.monotonic()
                    if delay > 0:
                        time.sleep(min(delay, max(0, end - time.monotonic())))
                    if time.monotonic() >= end:
                        break
                f = self.camera.read()
                if self.gate:
                    self.next_sample = time.monotonic() + 1 / self.gate.locator.request.fps
            except LaunchError as exc:
                if exc.code not in ("FRAME_TIMEOUT", "DISPLAY_RECOVERING"):
                    raise
                self.entry_streak.clear()
                prev = None
                time.sleep(0.1)
                continue
            if not f.input_ready:
                self.entry_streak.clear()
                prev = None
                continue
            w = f.window
            if (
                w.game != "nte"
                or f.origin != "WGC"
                or not model_view(f)
                or w.window_mode != "fullscreen_like"
                or (w.pid, w.hwnd, w.process_started, w.monitor, w.display_key) != self.owner
            ):
                raise LaunchError("INSTANCE_CHANGED", "窗口或布局不匹配")
            if self.receipt:
                validate_after(self.receipt, self.last, f)
            name = self.vision.read(f.pixels)
            if (
                not self.guard
                and w.is_foreground
                and name in ("ENTRY", "RECONNECT", "WORLD", "DOOR")
            ):
                self.entry_streak.push(f, name)
            else:
                self.entry_streak.clear()
            if not w.is_foreground:
                if self.focus_requested or self.receipt or self.serial:
                    raise LaunchError("NOT_FOREGROUND", "异环失焦")
                if name == "ENTRY":
                    if not (
                        prev
                        and prev[0] == "INACTIVE_ENTRY"
                        and prev[1].frame_id + 1 == f.frame_id
                        and 0 < f.captured_ns - prev[1].captured_ns < 1_500_000_000
                    ):
                        prev = ("INACTIVE_ENTRY", f)
                        continue
                    if not asked_windows:
                        asked_windows = True
                        try:
                            self.controller.request_foreground(f, via_helper=True)
                        except LaunchError as exc:
                            if exc.code != "NOT_FOREGROUND":
                                raise
                            # Let the login panel settle. Reconfirm from scratch
                            # before the one authorized activation on that panel.
                            time.sleep(4)
                            prev = None
                            continue
                    else:
                        self.controller.activate_nte_entry(f)
                        # Activation can itself start loading. Discard fade frames.
                        time.sleep(2)
                    self.focus_requested = True
                elif name in ("WORLD", "MONTHLY"):
                    self.controller.request_foreground(f, via_helper=True)
                    self.focus_requested = True
                prev = None
                continue
            # During a switch the entire key strip briefly dims. Do not
            # finalize the input receipt until the active slot is unambiguous.
            if opening and name == "FIGHT" and not self.vision.fresh(f.pixels):
                prev = None
                continue
            if (
                active is not None
                and name == "FIGHT"
                and not self.vision.active_slot(f.pixels, active)
            ):
                prev = None
                continue
            if name == "FULL":
                if self.trace:
                    self.trace.record(f)
                    self.trace.append("stop", scene="FULL", frame_id=f.frame_id)
                raise LaunchError("BAG_FULL", "空幕背包已满，请检查库存，勿重试本笔领取")
            if name == "RECONNECT" and self.guard:
                # The login retry policy has no authority during a paid batch.
                raise LaunchError("RECONNECT_IN_RUN", "已进入游戏，网络重连时保留未决操作")
            if name == "DETAIL" and expected == ("MARK_CHANGED",):
                detail = self.vision.cassette(f.pixels)
                if detail and detail["mark"] in ("lock", "discard"):
                    name = "MARK_CHANGED"
            if expected and name not in expected and name != "RECONNECT":
                prev = None
                continue
            if name == "UNKNOWN" or (
                self.receipt and f.captured_ns - self.receipt.completed_ns < 200_000_000
            ):
                prev = None
                continue
            if name == "VICTORY":
                # Brief occlusion by the moving party and camera easing are common.
                # Keep sampling before committing a pair to the navigation trace.
                if victory_since is None:
                    victory_since = time.monotonic()
                point = self.vision.marker(f.pixels)
                if point is None and time.monotonic() - victory_since < 3:
                    prev = last_marker = None
                    continue
                if (point is None) != (last_marker is None) or (
                    point
                    and last_marker
                    and max(abs(a - b) for a, b in zip(point, last_marker)) > 28
                ):
                    prev = None
                last_marker = point
            if (
                prev
                and prev[0] == name
                and prev[1].frame_id + 1 == f.frame_id
                and 0 < f.captured_ns - prev[1].captured_ns < 1_500_000_000
            ):
                pair = (prev[1], f)
                if self.gate:
                    import asyncio

                    status = asyncio.run(self.gate.inspect(self.processor, pair))
                    if status in ("external_review", "stop", "blocked"):
                        raise LaunchError("NODE_REVIEW", "异环状态复核失败 " + name)
                    if status != "verified":
                        prev = None
                        continue
                    actual = self.gate.last.scene
                    if actual != ("DETAIL" if name == "MARK_CHANGED" else name):
                        raise LaunchError("NODE_CONFLICT", "连续观测和操作前复核不一致")
                    if self.trace:
                        self.trace.append(
                            "node",
                            node=self.gate.locator.current,
                            level=self.gate.last.detail,
                            status=status,
                        )
                self.pair = pair
                if self.trace:
                    for frame in self.pair:
                        self.trace.record(frame)
                    self.trace.append("result", scene=name, frame_id=f.frame_id)
                    self.trace = None
                self.receipt = None
                return name
            prev = name, f
        raise LaunchError("UNVERIFIED", "没有连续两帧确认下一状态")

    def submit(self, intent, move):
        if self.guard:
            self.guard()
        if self.receipt or not self.pair:
            raise LaunchError("PENDING", "结果未复核")
        first, f = self.pair
        self.pair = None
        if isinstance(move, tuple):
            x, y = move
            cmd = Command.for_frame(
                f, "click_element", (2 * x - 5, 2 * y - 5, 2 * x + 5, 2 * y + 5)
            )
        else:
            cmd = Command.for_frame(f, move)
        self.last = f
        self.serial += 1
        if self.folder:
            self.trace = Trace(
                self.folder / f"{self.serial:03}-{intent}",
                "nte",
                source="local",
                version=VERSION,
            )
            self.trace.record(first)
            self.trace.record(f)
            self.receipt = self.trace.send(self.controller, cmd, intent)
        else:
            self.receipt = self.controller.perform(f, cmd)
        if self.gate:
            from dataclasses import asdict

            node = self.gate.locator.current
            allowed = {k.split(".")[1] for k in self.gate.locator.config.views[node].edges}
            # The per-command postcondition in observe() can only narrow this set.
            self.gate.sent(asdict(self.receipt), allowed | {self.gate.last.scene, "RECONNECT"})
