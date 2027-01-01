"""Task-aware HSM checks between the ZZZ locator and the local action policy."""

from apps.state_watch import ActionProgress, ProgressClock

from .vision_policy import FAST

# These receipts can lead to a read-only reassessment. A claim, a shop
# confirmation, combat submission or a mark always keeps its interlock.
NAVIGATION = {"ENTRY", "READY", "WORLD", "F2_COMBAT", "F2_TARGETS"}
TRAVEL = {
    "DAILY_START": "go_coffee",
    "DAILY_200": "go_lottery",
    "DAILY_300": "go_store",
}


def pending(status):
    row = status.get("pending") or {}
    # Acknowledged travel can wait for a new observation. Never send it
    # again, or treat a shop selection as navigation based on scene alone.
    travel = (
        row.get("scene") in TRAVEL
        and row.get("intent") == TRAVEL[row["scene"]]
        and (row.get("receipt") or {}).get("state") == "SENT"
    )
    # F2 navigation can be reviewed against the new tab, even if a NEW badge
    # obscures a template. Admit only these sent, non-spending controls.
    switch = {
        ("DONE", "DISC_DAILY"): [1162, 174, 1170, 182],
        ("DISC_TRAINING", "DISC_TRAINING"): [308, 598, 316, 606],
    }.get((row.get("scene"), row.get("intent")))
    cmd, receipt = row.get("command") or {}, row.get("receipt") or {}
    tab = (
        switch is not None
        and cmd.get("box_client") == switch
        and cmd.get("operation") == "click_element"
        and receipt.get("state") == "SENT"
        and receipt.get("action") == "reviewed_click"
        and bool(cmd.get("session_id"))
        and receipt.get("session_id") == cmd["session_id"]
        and row.get("frame") is not None
        and receipt.get("frame_id") == cmd.get("frame_id") == row["frame"]
    )
    return bool(
        status.get("farm_pending")
        or (status.get("rewards") or {}).get("pending")
        or (
            row
            and not travel
            and not tab
            and row.get("scene") not in NAVIGATION
            and row.get("phase") != "closing"
        )
    )


def destinations(agent):
    ctrl = agent.controller
    if agent.route == "daily":
        return (
            set(ctrl.agent.expected)
            | ({"DONE"} if ctrl.agent.accepts("DONE") else set())
            | ({"MONTHLY"} if ctrl.late_monthly() else set())
            | ({"F2_COMBAT", "F2_TARGETS"} if ctrl.awaiting_tab else set())
        )
    if agent.route == "material":
        phase = ctrl.agent.phase
        if phase == "YIXUAN":
            return (FAST - {"DISC_CHARGED"}) | {"MATERIAL_CLEAR"}
        return {"CHECK_POWER", "EXP_4"} if phase == "EXIT" else {phase}
    scene = ctrl.phase
    if scene == "LIST" and getattr(ctrl, "list_requested", None):
        return {"DISC_TRAINING", "DISC_LIST"}
    if scene == "STAGE" and ctrl.rounds and not ctrl.card_closed:
        return {"DISC_STAGE", "DISC_CARD"}
    if scene == "DONE":
        return {"DONE"}
    return {"DISC_" + scene} | ({"DISC_STAGE"} if scene == "TRANSFER" else set())


class RouteWatch:
    """Each accepted step keeps one task clock across bounded overlay detours."""

    def __init__(self, supervisor, agent):
        self.owner, self.agent = supervisor, agent
        self.clock = ProgressClock()
        self.actions = ActionProgress()
        self.confirmed = 0
        self.progress = None
        self.window = supervisor.window(agent.route)
        self.extended = None
        self.last_scene = None
        self.preflight = agent.route == "daily"
        self.prompt_since = None
        self.exhausted = False
        self.partial_pairs = []
        self.overlays = 0
        self.overlay_frames = []
        self.delivery_note = ""
        self.unknown_since = None

    @staticmethod
    def key(o):
        return (o.scene, {k: v for k, v in o.facts.items() if k not in ("latency_ms", "timer")})

    def sent(self, scene, intent, observation=None):
        if observation is not None and scene not in FAST:
            self.actions.sent(intent, self.key(observation))
        else:
            self.actions.clear()
        self.overlays = 0
        self.delivery_note = ""
        self.unknown_since = None
        self.overlay_frames.clear()
        self.prompt_since = None
        self.partial_pairs.clear()
        self.owner.record(self.window.node, scene, intent)
        self.confirmed += 1
        self.last_scene = scene
        self.preflight = self.preflight and scene in ("ENTRY", "READY")
        self.window = self.owner.window(self.window.node)
        self.extended = None

    @property
    def expected(self):
        return destinations(self.agent)

    def overlay(self, o, status):
        """A login/event detour must not advance the daily task or reissue a claim."""
        if self.agent.route != "daily" or pending(status) or not self.owner.advisor:
            self.overlay_frames.clear()
            return None
        w = self.window
        delegation = w.gate.delegation
        if (
            w.attempted
            and delegation
            and delegation.used
            and not w.gate.adaptation
            and w.fresh(o.frame)
            and (w.gate.result or {}).get("choice") in {"control", "dismiss_blank"}
            and self.overlays < 3
        ):
            # The command was consumed. A second popup needs its own current image.
            audit = getattr(delegation, "audit", {})
            scene = w.gate.result.get("scene")
            if audit.get("delivery") == "not_sent":
                self.delivery_note = f"上次 {scene} 指令因画面校验被拦，未发出。按新图重新决定操作，无需等该点击回执。"
            elif audit.get("completed_ns"):
                self.delivery_note = (
                    f"上次 {scene} 操作已发出，结果待核实。按新图检查回执，不可重复提交。"
                )
            else:
                self.delivery_note = ""
            self.unknown_since = None
            self.overlays += 1
            self.window = self.owner.window(w.node)
            self.overlay_frames.clear()
            return "observe"
        if (
            w.attempted
            or self.overlays >= 3
            or o.scene in self.expected
            or o.scene not in {"DAILY_REWARD", "BOX_REWARD", "FUND_PRIZE"}
            or o.facts.get("reward_prompt") != "确认"
            or o.detail != "L3"
        ):
            self.overlay_frames.clear()
            return None
        f = o.frame
        if self.overlay_frames:
            scene, session, number, stamp = self.overlay_frames[-1]
            if (
                scene != o.scene
                or session != f.session_id
                or number + 1 != f.frame_id
                or not 0 < f.captured_ns - stamp < 1_500_000_000
            ):
                self.overlay_frames.clear()
        self.overlay_frames.append((o.scene, f.session_id, f.frame_id, f.captured_ns))
        if len(self.overlay_frames) < 3:
            return "observe"
        w.watch.attempts = 3
        return "conflict"

    def interrupt(self, obs, status):
        """Treat a recognized dialog as an overlay, not a travel or login CTA."""
        signal = obs.facts.get("dialog")
        if not signal and not self.window.interruption.item:
            return None
        return self.window.interruption.observe(
            obs.frame,
            signal,
            startup=self.preflight and not status.get("rewards", {}).get("actions"),
            pending=pending(status),
            expected=self.expected,
        )

    def inspect(self, o, loc, now):
        """Only evaluate a conflict on confident completed VP reads."""
        w = self.window
        if loc.status == "stale":
            return None
        if self.exhausted:
            self.exhausted = False
            w.watch.attempts = 3
            return "exhausted"
        if loc.status == "external_review":
            return "exhausted" if loc.attempts >= 3 else "timeout"
        route = self.agent.route
        good = loc.status in {"enter", "hold", "tick", "partial"} and bool(loc.node)
        if good:
            w.node = loc.node
            self.owner.record(w.node, o.scene)
            if (
                self.owner.advisor
                and not w.attempted
                and loc.status == "hold"
                and o.scene not in FAST
                and o.scene != "LOADING"
                and self.actions.stalled(self.key(o))
            ):
                w.watch.attempts = len(self.actions.steps)
                self.delivery_note = f"执行后页面或进度循环 {self.actions.actions}。"
                self.actions.clear()
                return "exhausted"
            # Only an admitted observation advances the clock. Neither a
            # repeated input nor a faster combat stream buys another minute.
            if w.node.startswith(self.agent.route + ".") or (
                self.agent.route == "disc" and w.node == "daily.DONE"
            ):
                self.progress = w.node
        if route == "disc" and loc.node == "disc.result":
            # A partial result is useful for inspecting an already accounted
            # drop. On the first result, however, it cannot prove the debit.
            # Bound this case by independent pairs, not the full stage timer.
            if (
                loc.status == "partial"
                and o.issues == ["power_unreadable"]
                and self.agent.controller.slots is None
            ):
                from .submachines import stable

                previous = self.agent.previous
                if (
                    previous is not None
                    and previous.issues == o.issues
                    and stable(previous, o, "inspect")
                    and (not self.partial_pairs or previous.frame.frame_id > self.partial_pairs[-1])
                ):
                    self.partial_pairs.append(o.frame.frame_id)
                    if len(self.partial_pairs) >= 3:
                        w.watch.attempts = len(self.partial_pairs)
                        self.partial_pairs.clear()
                        return "exhausted"
            elif loc.status != "partial":
                self.partial_pairs.clear()
        startup = self.preflight
        # Unknown sign-in overlays after entering the world should not consume
        # the full loading timeout. The timer requests a review, never a click.
        if (
            startup
            and self.last_scene == "READY"
            and o.scene == "UNKNOWN"
            and o.detail == "L3"
            and self.owner.advisor
            and not w.attempted
            and self.overlays < 3
        ):
            if self.unknown_since is None:
                self.unknown_since = now
            elif now - self.unknown_since >= (3 if self.delivery_note else 6):
                # This is a wall-clock expiry. "unknown" requires three counted retries.
                return "timeout"
        else:
            self.unknown_since = None
        # A persistent actionable prompt is not a network loading animation.
        if startup and good and o.scene in ("ENTRY", "READY"):
            if self.prompt_since is None:
                self.prompt_since = now
            elif self.extended is None and now - self.prompt_since >= 8:
                return "timeout"
        elif o.scene == "LOADING" or not startup:
            self.prompt_since = None
        limit = 120 if startup else 60
        deadline = self.clock.bound(self.progress, now, limit)
        if now >= (self.extended or deadline):
            return "timeout"
        # Fading pages and interleaved combat roles are expected. A return to
        # login during a task, or a stable view of the wrong route, is not.
        strong = o.confidence.scene == "high" and not o.confidence.reasons and not o.issues
        wrong = (
            o.scene in {"ENTRY", "READY", "MONTHLY"}
            and not (
                route == "daily" and o.scene == "MONTHLY" and self.agent.controller.late_monthly()
            )
            and o.scene != self.last_scene
            and (not startup or (o.scene == "ENTRY" and self.last_scene == "READY"))
        ) or (
            good
            and not loc.node.startswith(route + ".")
            and not (route == "disc" and loc.node == "daily.DONE")
        )
        return w.watch.check(
            o.frame,
            o.scene,
            conflict=bool(strong and wrong),
            waiting=not strong or not wrong,
        )

    def agrees(self, o):
        """Review may recognize the second CTA before the server panel fades."""
        if self.window.agrees(o.scene):
            return True
        return (
            self.preflight
            and self.agent.route == "daily"
            and o.scene == "ENTRY"
            and o.detail == "L3"
            and not o.issues
            and not o.confidence.reasons
            and o.confidence.scene == "high"
            and o.facts.get("login_prompt") == "点击进入游戏"
            and self.agent.controller.agent.accepts("ENTRY")
            and self.window.agrees("READY")
        )

    def recover(self, o, loc, trigger, status):
        w = self.window
        expected = destinations(self.agent)
        self.owner.context.update(
            route=self.agent.route,
            last=self.last_scene,
            step=self.confirmed,
            cause=loc.reason,
            login_prompt=o.facts.get("login_prompt"),
            shortcut=TRAVEL.get(self.last_scene),
            navigation_hint=(
                "吼吼先生是免费盲盒柜台。只看传送后的 F 与 HUD，勿据背景判错店。"
                if self.last_scene == "DAILY_200"
                else "区服栏可见为 ENTRY，工具栏就绪为 READY。两者可能同写点击进入游戏。"
                if self.preflight
                else None
            ),
        )
        if not w.ask(
            o.frame,
            trigger,
            scene=o.scene,
            expected=expected,
            targets={"recover": expected},
            pending=pending(status),
            startup=self.preflight and not status.get("rewards", {}).get("actions"),
            level=o.detail,
            issues=o.issues,
            detail=(
                self.delivery_note
                + "额外签到、登录赠礼和耗电活动可打断当前步骤。若为明确免费的奖励或已获得物品，"
                "可用 control 点确认、免费领取或关闭，按新图继续原节点。不要重复原操作、购买或跳过日常。"
                if self.agent.route == "daily" and not pending(status)
                else None
            ),
            attempts=max(loc.attempts, w.watch.attempts),
        ):
            w.unresolved()
            return False
        # Preserve the local workflow, action ledger and evidence floor.
        self.agent.previous = self.agent.offer = None
        self.agent.workflow.locator.resume_observation()
        return True
