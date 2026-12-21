"""Single-window capture and postcondition checks. Actual input is explicit."""

import time
from pathlib import Path

from apps.action_retry import RULES, ActionRetry, same_control
from dataset_paths import DATASET
from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view
from visual_processing.demonstration import Trace

from .agent import VERSION
from .evidence import FailureWindow

ROOT = Path(__file__).resolve().parents[2]
TRACES = DATASET / "nte"


class Session:
    def __init__(
        self,
        camera,
        controller,
        vision,
        owner,
        folder=None,
        *,
        processor=None,
        state=None,
    ):
        from apps.paired_control import PairGate
        from apps.state_watch import Streak

        self.processor = processor
        self.gate = PairGate("nte") if processor else None
        self.next_sample = 0
        self.entry_streak = Streak()
        self.camera, self.controller, self.vision = camera, controller, vision
        self.owner = owner
        self.folder = folder
        self.state = state if state is not None else {}
        self.intent = None
        self.guard = None
        self.serial = 0
        self.focus_requested = False
        self.last = None
        self.observed = None
        self.supervisor = None
        self.review = None
        self.prompt_ocr = None
        self.receipt = None
        self.navigation = None
        self.trace = None
        self.pair = None

    def prompt(self, frame, scene):
        """Only the free login prompts are eligible. Keep raw readings in the trace."""
        import asyncio

        from visual_processing import Region, WindowsOCR
        from visual_processing.games.menu_ocr import for_image
        from visual_processing.games.nte_menu import free_prompt
        from visual_processing.observation import compact

        if scene not in ("ENTRY", "MONTHLY", "MONTHLY_RECEIPT", "GIFT_RECEIPT"):
            return False
        local = for_image(frame.pixels)
        verified = free_prompt(local, scene)
        if verified:
            self.state["prompt"] = {
                "text": verified,
                "scene": scene,
                "accepted": True,
                "frame": frame.frame_id,
                "session_id": frame.session_id,
                "regions": list(local.lines.values()),
                "method": "PP-OCRv6_rec_small",
            }
            return True

        if self.prompt_ocr is None:
            self.prompt_ocr = WindowsOCR()

        regions = []

        def read(rect, threshold=None):
            lines = asyncio.run(
                self.prompt_ocr.read(Region(frame, rect), scale=3, invert=True, threshold=threshold)
            )
            regions.append(
                {
                    "roi_client": rect,
                    "threshold": threshold,
                    "lines": [{"text": line.text, "box_client": line.box_client} for line in lines],
                }
            )
            return compact("".join(line.text for line in lines))

        if scene == "ENTRY":
            for threshold in (185, 165, None):
                text = read((870, 895, 1050, 957), threshold)
                ok = text in ("进入游戏", "点击进入游戏")
                if ok:
                    break
        elif scene in ("MONTHLY_RECEIPT", "GIFT_RECEIPT"):
            title = read((847, 435, 1071, 498))
            for threshold in (None, 165):
                text = read((818, 922, 1107, 991), threshold)
                ok = title == "获得物品" and text.endswith("关闭") and "空" in text
                if ok:
                    break
        else:
            title = read((795, 106, 1125, 174))
            text = read((812, 931, 1116, 1007))
            ok = title == "异晶开采凭证" and text in (
                "点击领取今日奖励",
                "点领取今日奖励",
                "领取今日奖励",
            )
        self.state["prompt"] = {
            "text": text,
            "scene": scene,
            "accepted": ok,
            "frame": frame.frame_id,
            "session_id": frame.session_id,
            "regions": regions,
        }
        return ok

    def observe(self, timeout=35, *, expected=None, active=None, opening=False):
        evidence = FailureWindow(self, expected)
        if self.supervisor:
            node = (self.gate.locator.current if self.gate else None) or self.state.get(
                "node", "login"
            )
            self.review = self.supervisor.window(node)
        try:
            return self._observe(timeout, expected, active, opening, evidence)
        except Exception as exc:
            try:
                evidence.save(self, exc)
            except Exception as trace_error:  # noqa: BLE001 - preserve control failure
                # A full disk must not hide the original stop or clear a pending input.
                self.state["trace_error"] = type(trace_error).__name__
                exc.add_note(f"NTE trace unavailable: {type(trace_error).__name__}")
            raise

    def _observe(self, timeout, expected, active, opening, evidence):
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
            self.observed = f
            if self.review and not self.review.fresh(f):
                prev = None
                continue
            name = self.vision.read(f.pixels)
            if (
                not self.guard
                and name in ("ENTRY", "MONTHLY", "MONTHLY_RECEIPT")
                and not self.prompt(f, name)
            ):
                name = "UNKNOWN"
            if (
                not self.guard
                and w.is_foreground
                and name in ("ENTRY", "RECONNECT", "WORLD", "DOOR")
            ):
                self.entry_streak.push(f, name)
            else:
                self.entry_streak.clear()
            if not w.is_foreground:
                if not self.serial and name == "UNKNOWN":
                    evidence.tail.append((f, name))
                    evidence.reject("inactive_unrecognized")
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
                elif name in ("WORLD", "MONTHLY", "MONTHLY_RECEIPT"):
                    self.controller.request_foreground(f, via_helper=True)
                    self.focus_requested = True
                prev = None
                continue
            if name == "DETAIL" and expected == ("MARK_CHANGED",):
                detail = self.vision.cassette(f.pixels)
                if detail and detail["mark"] in ("lock", "discard"):
                    name = "MARK_CHANGED"
            evidence.tail.append((f, name))
            # During a switch the entire key strip briefly dims. Do not
            # finalize the input receipt until the active slot is unambiguous.
            if opening and name == "FIGHT" and not self.vision.fresh(f.pixels):
                evidence.reject("opening_unconfirmed")
                prev = None
                continue
            if (
                active is not None
                and name == "FIGHT"
                and not self.vision.active_slot(f.pixels, active)
            ):
                evidence.reject("slot_unconfirmed")
                prev = None
                continue
            if name == "FULL":
                if self.supervisor:
                    from apps.incidents import begin

                    begin(
                        self.supervisor.incidents,
                        self.review.node,
                        f,
                        name,
                        "bag",
                        "blocked",
                        pending=True,
                        reason="空幕背包已满",
                    )
                raise LaunchError("BAG_FULL", "空幕背包已满，请检查库存，勿重试本笔领取")
            if self.guard and self.review:
                blocked = bool(self.state.get("pending") or (self.receipt and not self.navigation))
                pause = self.review.interruption.observe(
                    f, name, pending=blocked, expected=expected or (), trace=self.trace
                )
                if pause:
                    evidence.reject("reconnecting")
                    if (
                        self.trace
                        and self.review.interruption.sequence.count in (1, 2)
                        and self.trace.previous is not f
                    ):
                        self.trace.record(f)
                    prev = last_marker = None
                    if pause == "stop":
                        raise LaunchError("RECONNECT_IN_RUN", "重连超出本地预案，保留当前节点")
                    if pause == "extend":
                        end = time.monotonic() + self.review.duration
                    continue
            elif name == "RECONNECT" and self.guard:
                # The login retry policy has no authority during a paid batch.
                raise LaunchError("RECONNECT_IN_RUN", "已进入游戏，网络重连时保留未决操作")
            unchanged = (
                self.navigation
                and self.receipt
                and expected
                and name == self.navigation[0]
                and name not in expected
            )
            if expected and name not in expected and name != "RECONNECT" and not unchanged:
                evidence.reject("unexpected_scene")
                prev = None
                continue
            if name == "UNKNOWN" or (
                self.receipt and f.captured_ns - self.receipt.completed_ns < 200_000_000
            ):
                if name == "UNKNOWN":
                    evidence.reject("unrecognized_scene")
                prev = None
                continue
            if name == "VICTORY" and not self.gate:
                # Brief occlusion by the moving party and camera easing are common.
                # A VP-backed session instead passes missing markers to the
                # paired reader. Filtering them here would suppress L2 recovery.
                # Keep sampling before committing a pair to the navigation trace.
                if victory_since is None:
                    victory_since = time.monotonic()
                point = self.vision.marker(f.pixels)
                if point is None and time.monotonic() - victory_since < 3:
                    evidence.reject("marker_occluded")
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
                if unchanged:
                    _, point, retry = self.navigation
                    if prev[1].captured_ns < retry.next_ns or not all(
                        same_control(self.last.pixels, x.pixels, point) for x in pair
                    ):
                        prev = None
                        continue
                if self.gate:
                    import asyncio

                    status = asyncio.run(
                        self.gate.inspect(
                            self.processor,
                            pair,
                            record=evidence.assessed,
                            request=self.gate.policy.SEEK if name == "VICTORY" else None,
                        )
                    )
                    evidence.status = status
                    if status != "verified":
                        evidence.reject(status, pair=True)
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
                            levels=[p["levels"] for p in evidence.vp],
                            status=status,
                            session_id=f.session_id,
                            frame_id=f.frame_id,
                        )
                if unchanged:
                    # The gate admits the origin for inspection only. Returning
                    # from observe still requires the caller's destination.
                    outcome = retry.confirmed_pair(
                        f.captured_ns, pending=bool(self.state.get("pending"))
                    )
                    details = dict(
                        frame_id=f.frame_id,
                        previous_frame_id=prev[1].frame_id,
                        session_id=f.session_id,
                        **retry.evidence(),
                    )
                    self.state["action_feedback"] = details
                    if self.trace:
                        self.trace.append("action_feedback", **details)
                    if outcome == "exhausted":
                        raise LaunchError("NODE_REVIEW", "异环菜单切换未生效")
                    if outcome == "retry":
                        if self.supervisor:
                            from apps.incidents import begin

                            begin(
                                self.supervisor.incidents,
                                self.review.node,
                                f,
                                name,
                                "retry",
                                "action_retry",
                                attempts=retry.failures,
                                action=self.intent,
                            )
                            self.supervisor.changed()
                        navigation = self.navigation
                        self.pair, self.receipt = pair, None
                        self.submit(self.intent, point)
                        retry.sent(self.receipt.completed_ns)
                        self.navigation = navigation
                    prev = None
                    continue
                self.navigation = None
                if self.review and self.guard:
                    if not self.review.agrees(name):
                        raise LaunchError("NODE_CONFLICT", "恢复目的地与新画面不一致")
                    self.supervisor.confirm(f, name, self.review.node)
                self.pair = pair
                if self.trace:
                    for frame in self.pair:
                        self.trace.record(frame)
                    self.trace.append("result", scene=name, frame_id=f.frame_id)
                    self.state["trace_point"] = {
                        "event": "result",
                        "node": self.state.get("node"),
                        "observed": name,
                        "session_id": f.session_id,
                        "frame_id": f.frame_id,
                        "trace": self.trace.directory.name,
                        "previous_frame_id": prev[1].frame_id,
                    }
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
        self.intent = intent
        self.serial += 1
        if self.folder:
            self.trace = Trace(
                self.folder / f"{self.serial:03}-{intent}",
                "nte",
                source="local",
                version=self.state.get("package") or VERSION,
            )
            self.trace.record(first)
            self.trace.record(f)
            self.state["trace_point"] = {
                "event": "decision",
                "node": self.state.get("node"),
                "intent": intent,
                "session_id": f.session_id,
                "frame_id": f.frame_id,
                "trace": self.trace.directory.name,
                "previous_frame_id": first.frame_id,
            }
            self.receipt = self.trace.send(self.controller, cmd, intent)
        else:
            self.receipt = self.controller.perform(f, cmd)
        if self.gate:
            from dataclasses import asdict

            node = self.gate.locator.current
            self.navigation = None
            source = self.gate.last.scene
            edge = f"{source}>{intent}"
            if (
                isinstance(move, tuple)
                and edge in RULES["nte"]
                and not self.state.get("pending")
                and self.receipt.state == "SENT"
            ):
                self.navigation = (
                    source,
                    move,
                    ActionRetry("nte", edge, self.receipt.completed_ns, session=f.session_id),
                )
            allowed = {k.split(".")[1] for k in self.gate.locator.config.views[node].edges}
            # The per-command postcondition in observe() can only narrow this set.
            self.gate.sent(asdict(self.receipt), allowed | {self.gate.last.scene, "RECONNECT"})
