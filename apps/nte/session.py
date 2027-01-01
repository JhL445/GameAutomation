"""Single-window capture and postcondition checks. Actual input is explicit."""

import time
from pathlib import Path

from apps.action_retry import RULES, ActionRetry, same_control
from apps.local_recovery import PairTail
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

# A scene decision can authorize the next navigation step. Completion, resource
# amounts, inventory, payment, combat and reward status are separate evidence.
NAVIGATION = frozenset(
    {
        "WORLD",
        "DOOR",
        "PHONE",
        "TYCOON",
        "CAFE",
        "BOND",
        "ROSTER",
        "PRESENTS",
        "INDEX",
        "TARGET",
        "UNKNOWN_TARGET",
        "TOTAL",
        "TAPE",
        "RECOMMENDED",
        "PASS",
        "CITY_POINTS",
        "TASKS_EARNED",
        "TASKS_FINAL",
        "LEVEL_REWARDS",
        "RESERVE",
        "VIAL",
    }
)


def authorized_page(review, frame, expected, pending, *, verified_entry=False):
    """Consume a scoped decision, never a suggestion from another turn or window."""
    if not review or not review.attempted or pending:
        return None
    gate = review.gate
    reply = gate.result or {}
    page = reply.get("scene")
    learned = (
        reply.get("choice") == "observe"
        and getattr(gate, "adaptation", None)
        and gate.adaptation.read_scene(frame) == "WORLD"
        and page == "WORLD"
    )
    if (
        not gate.accepted
        or (reply.get("choice") != "rejoin" and not learned)
        or (page not in NAVIGATION and not (verified_entry and page == "ENTRY"))
        or not gate.delegation
        or not gate.fresh(frame)
    ):
        return None
    from apps.agent_recovery import source

    audit = gate.delegation.audit
    if (
        gate.delegation.identity != source(frame)
        or audit.get("pending") is not False
        or page not in audit.get("expected", ())
        or (expected and page not in expected)
    ):
        return None
    return page


def paired_agreement(recheck, intent, scene, pair, *, verified):
    """An initial-task guess cannot demote the four completed end-of-day rows."""
    if recheck.agrees(scene):
        return True
    reply = recheck.result or {}
    audit = getattr(recheck.delegation, "audit", {})
    if (
        not verified
        or intent != "pass_tasks"
        or scene != "TASKS_FINAL"
        or reply.get("choice") != "rejoin"
        or reply.get("scene") != "TASKS_READY"
        or audit.get("pending") is not False
        or scene not in audit.get("expected", ())
    ):
        return False
    from visual_processing.games.nte_city import panel

    if len(pair) != 2 or not all(panel(f.pixels) == scene for f in pair):
        return False
    audit["local_refinement"] = {
        "suggested": "TASKS_READY",
        "verified": scene,
        "evidence": "four_complete_rows_and_claim_button",
    }
    return True


def transition_rejection(name, captured_ns, receipt, expected, unchanged=False):
    """Safety signals are handled first. A fading source is not a failed transition."""
    # The next FIGHT exposure after a burst carries a short-lived E cue.
    # Screens that leave combat still need the full settling interval.
    continuing = name == "FIGHT" and getattr(receipt, "action", None) in ("nte_chain", "nte_extend")
    if receipt and captured_ns - receipt.completed_ns < (1 if continuing else 200_000_000):
        return "settling"
    if name == "UNKNOWN":
        return "unrecognized_scene"
    if expected and name not in expected and name != "RECONNECT" and not unchanged:
        return "unexpected_scene"
    return None


def gallery_transition(intent, name, pixels):
    if intent != "inspect_gallery" or name != "UNKNOWN":
        return False
    from visual_processing.games.nte_city import gallery_loading

    return gallery_loading(pixels)


def adjacent(prev, name, frame):
    return bool(
        prev
        and prev[0] == name
        and prev[1].session_id == frame.session_id
        and prev[1].frame_id + 1 == frame.frame_id
        and 0 < frame.captured_ns - prev[1].captured_ns < 1_500_000_000
    )


def cached_gallery_return(manager, review, before, receipt, pair, *, intent, pending, expected):
    """Read the last two unknown exposures after leave. A lookup never retries leave."""
    from apps.adaptive_readers import READERS, read_page
    from apps.adaptive_rules import Pattern, Trial
    from apps.agent_recovery import Delegation, source

    if (
        manager.game != "nte"
        or review.owner.game != "nte"
        or review.attempted
        or review.node != "pay.GALLERY_REWARD"
        or intent != "leave"
        or pending
        or set(expected or ()) != {"WORLD", "DOOR"}
        or not before
        or not receipt
        or receipt.state != "SENT"
        or receipt.session_id != before.session_id
        or receipt.frame_id != before.frame_id
        or receipt.completed_ns <= before.captured_ns
    ):
        return None
    a, b = pair
    if (
        not adjacent(("UNKNOWN", a), "UNKNOWN", b)
        or receipt.completed_ns < before.ready_ns
        or min(a.received_ns, b.received_ns) <= receipt.completed_ns
        or a.frame_id <= before.frame_id
        or a.captured_ns - receipt.completed_ns < 200_000_000
        or b.captured_ns - receipt.completed_ns > 120_000_000_000
    ):
        return None
    for f in (before, a, b):
        if (
            f.window.game != "nte"
            or f.window.is_minimized
            or source(f) != source(before)
            or (
                manager.mode == "live"
                and (f.origin != "WGC" or not f.input_ready or not f.window.is_foreground)
            )
            or (manager.mode == "replay" and (f.origin != "REPLAY" or f.input_ready))
        ):
            return None
    spec = READERS["nte", review.node]
    pattern = Pattern("nte", review.node, tuple(sorted(expected)), *spec[2:], "learn_reader")
    row = manager.entry(pattern)
    if not row or read_page(b.pixels, "nte", review.node) != spec:
        return None
    d = Delegation(identity=source(before))
    trial = Trial(manager, pattern, before, None, d, row)
    if not all(trial.admit_reader(f) for f in pair):
        return None
    trial.audit.update(
        trigger={
            "session_id": before.session_id,
            "frame_id": before.frame_id,
            "scene": "GALLERY_REWARD",
        },
        receipt_ns=receipt.completed_ns,
        intent=intent,
    )
    trial.accept(trial.lookup())
    review.owner.adaptations.append(trial)
    return trial


def can_exit_guide(state, observation):
    return (
        not state.get("pending")
        and state.get("boxes") == 5
        and state.get("activity") == 100
        and observation.scene == "DAILY_DONE"
        and observation.facts.get("activity") == 100
        and observation.facts.get("boxes") == 5
    )


class Session:
    use_demonstrations = True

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
        from apps.tracking import TrackingController

        self.tracker = TrackingController("nte")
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
        self.party_state = None
        self.supervisor = None
        self.review = None
        self.prompt_ocr = None
        self.receipt = None
        self.navigation = None
        self.trace = None
        self.pair = None
        self.restoring = False

    def restore_party(self):
        """Ask the normal recovery channel for navigation. Only VP can clear the HP gate."""
        if self.receipt or self.state.get("pending") or not self.guard or not self.gate:
            raise LaunchError("HEALTH_PENDING", "有未决操作，暂不传送")
        self.restoring = True
        self.intent = "restore_party"
        self.navigation = None
        try:
            return self.observe(1.6, expected=("WORLD", "DOOR"))
        finally:
            self.restoring = False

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

    def observe(self, timeout=35, *, expected=None, active=None, opening=False, recovery=None):
        evidence = FailureWindow(self, expected)
        if recovery is not None:
            if recovery.owner is not self.supervisor or not recovery.attempted:
                raise ValueError("Unbound recovery window")
            self.review = recovery
        elif self.supervisor:
            node = (self.gate.locator.current if self.gate else None) or self.state.get(
                "node", "login"
            )
            self.review = self.supervisor.window(node)
        try:
            limit = 9 if self.restoring else 5
            for step in range(limit + 1):
                try:
                    return self._observe(timeout, expected, active, opening, evidence)
                except LaunchError as error:
                    if step == limit or not self._delegate(error, evidence, step):
                        raise
                    timeout = self.review.duration
                    if (
                        self.restoring
                        and (self.review.gate.result or {}).get("choice") == "control"
                    ):
                        timeout = min(timeout, 3.5)
                    evidence = FailureWindow(self, expected)
        except Exception as exc:
            try:
                evidence.save(self, exc)
            except Exception as trace_error:  # noqa: BLE001 - preserve control failure
                # A full disk must not hide the original stop or clear a pending input.
                self.state["trace_error"] = type(trace_error).__name__
                exc.add_note(f"NTE trace unavailable: {type(trace_error).__name__}")
            raise

    def recover_stall(self, scene, expected, actions):
        """A verified page need not be progress. Use the same recovery and rejoin checks."""
        if (
            not self.pair
            or self.observed is not self.pair[-1]
            or self.receipt
            or not self.supervisor
        ):
            raise LaunchError("UNVERIFIED", "停滞现场缺少可用的新帧")
        evidence = FailureWindow(self, expected)
        evidence.tail.extend((f, scene) for f in self.pair)
        evidence.reject("no_progress", pair=True)
        self.supervisor.context["stalled_actions"] = list(actions)[-6:]
        self.review = self.supervisor.window(
            self.review.node if self.review else self.state["node"]
        )
        try:
            if not self._delegate(LaunchError("UNVERIFIED", "连续动作没有进展"), evidence, 0):
                raise LaunchError("UNVERIFIED", "停滞恢复未获确认")
            return self.observe(self.review.duration, expected=expected, recovery=self.review)
        finally:
            self.supervisor.context.pop("stalled_actions", None)

    def _delegate(self, error, evidence, step):
        # Startup has its own login/restart budget. Never paper over safety failures.
        if (
            error.code not in ("UNVERIFIED", "NODE_REVIEW", "NODE_CONFLICT")
            or not self.guard
            or not self.supervisor
            or not self.review
            or not evidence.tail
            or not evidence.expected
        ):
            return False
        if not self.supervisor.advisor:
            from apps.adaptive_rules import AdaptiveRuleManager

            if not AdaptiveRuleManager("nte").has_rules():
                return False
        f, scene = evidence.tail[-1]
        if (
            f is not self.observed
            or scene in ("RECONNECT", "FULL", "EXIT", "ABORT")
            or evidence.status == "stop"
        ):
            return False
        pending = bool(self.state.get("pending"))
        if self.review.attempted:
            result = self.review.gate.result or {}
            choice = result.get("choice")
            if (
                not step
                or pending
                or choice not in ("dismiss_blank", "wait", "rescan", "control", "rejoin", "observe")
            ):
                return False
            # A loading wait can expose the booth or another map screen. Allow a fresh
            # assessment, never another consecutive wait on an unchanged screen.
            post_transfer = (
                self.restoring
                and choice == "wait"
                and not pending
                and scene in ("WORLD", "DOOR")
                and self.review.gate.fresh(f)
                and self.supervisor.context.get("prior_step", {}).get("choice") == "control"
            )
            if step >= 2 and choice not in ("control", "dismiss_blank") and not post_transfer:
                return False
            if (
                result["choice"] in ("dismiss_blank", "control")
                and not self.review.gate.delegation.used
            ):
                return False
            self.supervisor.context["prior_step"] = {
                "choice": result["choice"],
                "scene": result.get("scene"),
                "outcome": "仍未通过本地校验，依据最新帧继续恢复，勿重复提交。",
            }
            self.review = self.supervisor.window(self.review.node)
        self.guard()
        if self.folder and not self.trace:
            self.trace = Trace(
                self.folder / f"{self.serial:03}-recover-{f.frame_id}",
                "nte",
                source="local",
                version=self.state.get("package") or VERSION,
            )
        if self.trace:
            for item, _ in (*evidence.first, *evidence.tail):
                if not self.trace.previous or item.captured_ns > self.trace.previous.captured_ns:
                    self.trace.record(item)
            self.trace.append(
                "breakpoint",
                code=error.code,
                frame_id=f.frame_id,
                expected=evidence.expected,
                pending=self.state.get("pending"),
                node=self.review.node,
                intent=self.intent,
                reason=evidence.reason,
            )
        self.supervisor.context["intent"] = self.intent or self.state.get("pending")
        if not step:
            self.supervisor.context.pop("prior_step", None)
        self.supervisor.context["direct_navigation"] = (
            sorted(set(evidence.expected) & NAVIGATION) if not pending else []
        )
        self.review.enable(self.controller, trace=self.trace)
        attempts = self.gate.locator.attempts if self.gate else 0
        trigger = "exhausted" if attempts >= 3 else "timeout"
        issues = [error.code, evidence.reason or "pair"]
        # The first rejected exposure may already be obsolete by handoff.
        # Explain the current blocker instead of asking for the same banner again.
        if (
            scene == "VICTORY"
            and evidence.vp
            and evidence.vp[-1]["frame_id"] == f.frame_id
            and evidence.vp[-1]["reason"] == "marker_occluded"
        ):
            issues.append("marker_occluded")
        detail = None
        if evidence.reason == "no_progress" and scene == "VICTORY":
            detail = "已通关，定位纪念品无进展。仅接管朝向和靠近，看到领取提示即交回 LOOT，禁止代按交互或领取。"
        if self.intent == "practice_exit" and self.state.get("gallery_practice") and not pending:
            issues.append("unclaimed_exit")
            detail = (
                "零体力练习，已确认纪念品提示，现在要放弃本场未领取奖励并退出副本。"
                "可点击退出或确认放弃，禁止领取、补充、购买、重试或使用物品。"
                "到大世界或门口交回 WORLD 或 DOOR，LA 会自行核血并返回原本。"
            )
        if self.restoring:
            issues.append("party_recovery")
            detail = (
                "请逐步操作地图传送附近可用电话亭，免费恢复全队血量及倒地队员。"
                "只做恢复，不用道具、不付费、不进副本。加载时等待；恢复后交回 WORLD 或 DOOR，"
                "LA 会核验四人血条并按原计划返回。上次读数："
                + str(self.state.get("party_hp", {}).get("slots"))
            )
        if not pending and "GALLERY" in evidence.expected and "VICTORY" in evidence.expected:
            detail = (
                "如超时回到世界，按原目标返回雕塑展馆 VI 入口 GALLERY，"
                "由本地重读余额与原批次。不要代点挑战或领取。"
            )
        if not self.review.ask(
            f,
            trigger,
            scene=scene,
            expected=evidence.expected,
            attempts=attempts,
            pending=pending,
            issues=issues,
            detail=detail,
            level="L3",
            trace=self.trace,
        ):
            return False
        # Do not reset identity, receipt, business ledger or the original destination.
        if self.gate:
            self.gate.previous = self.gate.signature = self.gate.started = None
            self.gate.actions.clear()
            self.gate.locator.resume_observation()
        self.navigation = None
        return True

    def _observe(self, timeout, expected, active, opening, evidence):
        self.pair = None
        end = time.monotonic() + timeout
        prev = None
        last_marker = None
        recognized_hud = 0
        victory_since = None
        asked_windows = False
        focus_retries = 0
        loading, loading_recorded = None, False
        rechecked_hp = False
        tail = PairTail(1_500_000_000)
        previous_raw = None
        while True:
            try:
                if self.gate:
                    delay = self.next_sample - time.monotonic()
                    if delay > 0:
                        time.sleep(min(delay, max(0, end - time.monotonic())))
                # Only finish an already eligible destination pair. Never use
                # the extra read to retry a control on the old page.
                if time.monotonic() >= end and not (
                    self.gate
                    and prev
                    and expected
                    and self.guard
                    and not (self.review and self.review.attempted)
                    and tail.allow(
                        prev[1],
                        prev[0],
                        expected,
                        now_ns=time.perf_counter_ns(),
                        receipt=self.receipt,
                        trace=self.trace,
                    )
                ):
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
            if self.review and not self.review.admit(f):
                prev = None
                continue
            name = self.vision.read(f.pixels)
            if (
                not self.guard
                and name in ("ENTRY", "MONTHLY", "MONTHLY_RECEIPT")
                and not self.prompt(f, name)
            ):
                name = "UNKNOWN"
            raw = name
            # A rejoin can confirm the login reader but never synthesize an
            # entry prompt. Both frames must still say ENTRY locally.
            authority = (
                authorized_page(
                    self.review,
                    f,
                    expected,
                    self.state.get("pending"),
                    verified_entry=not self.guard and raw == "ENTRY",
                )
                if self.gate
                else None
            )
            if authority and raw == "UNKNOWN" and active is None and not opening:
                name = authority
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
                if name in ("ENTRY", "WORLD", "MONTHLY", "MONTHLY_RECEIPT"):
                    try:
                        if name == "ENTRY" and asked_windows:
                            self.controller.activate_nte_entry(f)
                            time.sleep(2)
                        else:
                            asked_windows = name == "ENTRY"
                            self.controller.request_foreground(f, via_helper=True)
                    except LaunchError as exc:
                        if exc.code != "NOT_FOREGROUND" or focus_retries >= 3:
                            raise
                        focus_retries += 1
                        prev = None
                        time.sleep(0.5)
                        continue
                    self.focus_requested = True
                prev = None
                continue
            if name == "DETAIL" and expected == ("MARK_CHANGED",):
                detail = self.vision.cassette(f.pixels)
                if detail and detail["mark"] in ("lock", "discard"):
                    name = "MARK_CHANGED"
            evidence.tail.append((f, name))
            if name == "VICTORY" and self.state.get("gallery_step") == "arena":
                from visual_processing.games.human_cues import souvenir_label

                if souvenir_label(f.pixels):
                    # Keep this frame for recovery. Only a full LOOT pair may authorize F.
                    prev = None
                    evidence.reject("souvenir_prompt_settling")
                    continue
            # During a switch the entire key strip briefly dims. Do not
            # finalize the input receipt until the active slot is unambiguous.
            if (
                getattr(self.vision, "city", False) is True
                and self.intent in ("enter", "repeat", "leave")
                and self.receipt
            ):
                # A visible HUD belongs to an actionable screen, not a long loading period.
                if name == "FIGHT" or (name == "UNKNOWN" and self.vision.team(f.pixels)):
                    recognized_hud += 1
                    if recognized_hud >= 3:
                        end = min(end, time.monotonic() + 5)
                else:
                    recognized_hud = 0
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
            # A logo animation keeps the original 90s transfer budget. It
            # cannot authorize a click, a new transfer or a successful entry.
            if self.receipt and gallery_transition(self.intent, name, f.pixels):
                if not loading_recorded and adjacent(loading, "LOADING", f):
                    loading_recorded = True
                    info = {
                        "intent": self.intent,
                        "session_id": f.session_id,
                        "frame_id": f.frame_id,
                        "previous_frame_id": loading[1].frame_id,
                        "status": "waiting",
                    }
                    self.state["transfer"] = info
                    if self.trace:
                        self.trace.append("gallery_loading", **info)
                loading = ("LOADING", f)
                prev = last_marker = None
                continue
            loading = None
            cached = None
            if (
                name == "UNKNOWN"
                and self.guard
                and self.gate
                and self.review
                and not self.review.attempted
                and self.intent == "leave"
                and self.receipt
                and active is None
                and not opening
                and len(evidence.tail) == 2
                and evidence.tail[0][1] == "UNKNOWN"
            ):
                from apps.adaptive_rules import AdaptiveRuleManager

                prior = evidence.tail[0][0]
                cached = cached_gallery_return(
                    AdaptiveRuleManager("nte"),
                    self.review,
                    self.last,
                    self.receipt,
                    (prior, f),
                    intent=self.intent,
                    pending=self.state.get("pending"),
                    expected=expected,
                )
                if cached:
                    name = authority = "WORLD"
                    prev, previous_raw = ("WORLD", prior), "UNKNOWN"
            reason = transition_rejection(name, f.captured_ns, self.receipt, expected, unchanged)
            if reason:
                if reason != "settling":
                    evidence.reject(reason)
                prev = last_marker = None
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
            if adjacent(prev, name, f):
                pair = (prev[1], f)
                hp = None
                # Party portraits fade in after the world. Wait for one fresh pair
                # only on an ambiguous landing. Never defer a confirmed red slot.
                if (
                    not rechecked_hp
                    and self.guard
                    and name in ("WORLD", "DOOR")
                    and self.intent in ("leave", "practice_exit", "confirm_practice_exit")
                    and not self.state.get("pending")
                    and time.monotonic() + 1.5 < end
                ):
                    from visual_processing.games.nte_city import party_health

                    hp = party_health(pair)
                    if hp["status"] == "unknown":
                        if self.trace:
                            for exposure in pair:
                                self.trace.record(exposure)
                            self.trace.append("party_resample", health=hp)
                        rechecked_hp = True
                        prev = None
                        continue
                if self.restoring:
                    from visual_processing.games.nte_city import party_health

                    hp = hp or party_health(pair)
                    if name not in ("WORLD", "DOOR") or hp["status"] != "full":
                        evidence.reject("party_not_restored", pair=True)
                        prev = None
                        continue
                if unchanged:
                    _, point, retry = self.navigation
                    if prev[1].captured_ns < retry.next_ns or (
                        point != "escape"
                        and not all(same_control(self.last.pixels, x.pixels, point) for x in pair)
                    ):
                        prev = None
                        continue
                if self.gate:
                    import asyncio

                    if authority == name and not opening and active is None:
                        # Local reader and external rejoin share the same edge
                        # check. A reader also needs two matching HUD exposures.
                        from .nodes import BY_SCENE

                        learned = cached or self.review.gate.adaptation
                        if learned and (
                            len(learned.fresh) != 2
                            or any(a is not b for a, b in zip(learned.fresh, pair))
                        ):
                            prev = None
                            continue
                        try:
                            self.gate.adopt_navigation(pair, BY_SCENE[name])
                        except ValueError as exc:
                            raise LaunchError(
                                "NODE_CONFLICT", "外部裁定与原节点或窗口冲突"
                            ) from exc
                        audit = (
                            cached.delegation.audit if cached else self.review.gate.delegation.audit
                        )
                        if learned:
                            self.gate.last.detail = "L3"
                            self.gate.last.evidence = {
                                "source": "local_reader",
                                "rule_id": learned.pattern.key,
                            }
                        audit.update(
                            scene_authority="local_reader" if learned else "ext_agent",
                            local_scenes=[previous_raw, raw],
                        )
                        if self.trace:
                            self.trace.append(
                                "reader_transition" if learned else "external_transition",
                                scene=name,
                                local_scenes=audit["local_scenes"],
                                frame_id=f.frame_id,
                                trigger=cached.audit["trigger"]
                                if cached
                                else audit["trigger_frame"],
                                node=BY_SCENE[name],
                            )
                        status = "verified"
                    else:
                        scan = (
                            name == "VICTORY"
                            and self.state.get("gallery_step") == "arena"
                            and not self.state.get("pending")
                            and self.guard
                        )
                        request = None
                        if name in ("VICTORY", "LOOT"):
                            request = self.tracker.select(
                                name == "VICTORY", reason="verify_souvenir"
                            )
                            self.next_sample = time.monotonic() + 1 / request.fps
                        status = asyncio.run(
                            self.gate.inspect(
                                self.processor,
                                pair,
                                record=evidence.assessed,
                                request=request,
                                search_pair=self.gate.policy.search_pair if scan else None,
                            )
                        )
                        if request is not None:
                            stable = (
                                name == "VICTORY"
                                and status == "verified"
                                and self.gate.last.detail == "L1"
                                and self.gate.last.facts.get("marker")
                            )
                            observed = self.tracker.select(
                                bool(stable),
                                reason=("verify_souvenir" if name == "LOOT" else "lost_or_prompt"),
                            )
                            if observed.level != request.level:
                                self.next_sample = time.monotonic() + 1 / observed.fps
                            self.tracker.record(self.trace, f)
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
                    if point == "escape" and not can_exit_guide(self.state, self.gate.last):
                        raise LaunchError("NODE_REVIEW", "退出指南前五档证据已变化")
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
                    if not paired_agreement(
                        self.review.gate,
                        self.intent,
                        name,
                        pair,
                        verified=evidence.status == "verified",
                    ):
                        raise LaunchError("NODE_CONFLICT", "恢复目的地与新画面不一致")
                    if self.review.attempted:
                        from apps.incidents import reference

                        result = [reference(item, name) for item in pair]
                        audit = getattr(self.review.gate.delegation, "audit", None)
                        if audit:
                            audit["verified_pair"] = result
                            audit["awaiting_ledger"] = self.state.get("pending")
                        if self.trace:
                            self.trace.append(
                                "rejoin", proof=result, pending=self.state.get("pending")
                            )
                    self.supervisor.confirm(f, name, self.review.node)
                    if cached and self.trace:
                        self.trace.append("local_rule", evidence=cached.audit.copy())
                self.pair = pair
                if (
                    name in ("WORLD", "DOOR", "VICTORY", "LOOT", "FIGHT")
                    and getattr(f.pixels, "ndim", None) == 3
                    and f.pixels.shape[:2] == (1080, 1920)
                ):
                    from .battle import observe_party

                    observe_party(self, pair, health=hp, world=name in ("WORLD", "DOOR"))
                if loading_recorded:
                    self.state["transfer"].update(
                        status="observed", destination=name, result_frame=f.frame_id
                    )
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
            previous_raw = raw
            prev = name, f
        raise LaunchError("UNVERIFIED", "没有连续两帧确认下一状态")

    def submit(self, intent, move, *, chain=None):
        if self.guard:
            self.guard()
        if self.receipt or not self.pair:
            raise LaunchError("PENDING", "结果未复核")
        if move == "nte_lock" and (
            intent != "relock"
            or self.state.get("pending")
            or self.state.get("lock_binding", "middle") != "middle"
            or not self.gate
            or self.gate.last.scene != "FIGHT"
            or not self.guard
        ):
            raise LaunchError("ACTION_DENIED", "中键仅限已确认战斗中的丢失目标恢复。")
        if chain is not None:
            if (
                move not in ("nte_chain", "nte_extend", "field_skill")
                or self.state.get("pending")
                or not self.guard
                or (self.gate and self.gate.last.scene != "FIGHT")
            ):
                raise LaunchError("ACTION_DENIED", "连续普攻仅限已确认的战斗。")
        sender = self.controller if chain is None else chain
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
            rotation = None
            if self.state.get("combat_step", {}).get("frame") == f.frame_id:
                rotation = dict(combo=self.state.get("human_combo"), **self.state["combat_step"])
                party = self.state.get("party", {})
                if party.get("frame_id") == f.frame_id and party.get("session_id") == f.session_id:
                    rotation["hp_percent"] = [m["hp_percent"] for m in party["members"]]
            self.state["trace_point"] = {
                "event": "decision",
                "node": self.state.get("node"),
                "intent": intent,
                "session_id": f.session_id,
                "frame_id": f.frame_id,
                "trace": self.trace.directory.name,
                "previous_frame_id": first.frame_id,
            }
            if chain is not None:
                self.receipt = self.trace.send_burst(sender, cmd, intent, first, f, rotation)
            else:
                self.trace.record(first)
                self.trace.record(f)
                if rotation:
                    self.trace.append("rotation", **rotation)
                self.receipt = self.trace.send(sender, cmd, intent)
        else:
            self.receipt = sender.perform(f, cmd)
        if self.gate:
            from dataclasses import asdict

            node = self.gate.locator.current
            self.navigation = None
            source = self.gate.last.scene
            edge = f"{source}>{intent}"
            exit_guide = (
                move == "escape"
                and edge == "DAILY_DONE>exit_guide"
                and can_exit_guide(self.state, self.gate.last)
            )
            if (
                (exit_guide or (isinstance(move, tuple) and intent != "exit_guide"))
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
