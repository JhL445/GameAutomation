"""Task-aware HSM checks between the ZZZ locator and the local action policy."""

from apps.state_watch import ProgressClock

from .vision_policy import FAST

# These receipts can lead to a read-only reassessment. A claim, a shop
# confirmation, combat submission or a mark always keeps its interlock.
NAVIGATION = {"ENTRY", "READY", "WORLD", "F2_COMBAT"}


def pending(status):
    row = status.get("pending") or {}
    return bool(
        status.get("farm_pending")
        or (status.get("rewards") or {}).get("pending")
        or (row and row.get("scene") not in NAVIGATION and row.get("phase") != "closing")
    )


def destinations(agent):
    ctrl = agent.controller
    if agent.route == "daily":
        return (
            set(ctrl.agent.expected)
            | ({"DONE"} if ctrl.agent.accepts("DONE") else set())
            | ({"MONTHLY"} if ctrl.late_monthly() else set())
            | ({"F2_COMBAT"} if ctrl.awaiting_tab else set())
        )
    if agent.route == "material":
        phase = ctrl.agent.phase
        if phase == "YIXUAN":
            return (FAST - {"DISC_CHARGED"}) | {"MATERIAL_CLEAR"}
        return {"CHECK_POWER", "EXP_4"} if phase == "EXIT" else {phase}
    scene = ctrl.phase
    if scene == "DONE":
        return {"DONE"}
    return {"DISC_" + scene} | ({"DISC_STAGE"} if scene == "TRANSFER" else set())


class RouteWatch:
    """Each accepted step has one deadline and at most one external re-read."""

    def __init__(self, supervisor, agent):
        self.owner, self.agent = supervisor, agent
        self.clock = ProgressClock()
        self.confirmed = 0
        self.progress = None
        self.window = supervisor.window(agent.route)
        self.extended = None
        self.last_scene = None
        self.preflight = agent.route == "daily"
        self.exhausted = False

    def sent(self, scene, intent):
        self.owner.record(self.window.node, scene, intent)
        self.confirmed += 1
        self.last_scene = scene
        self.preflight = self.preflight and scene in ("ENTRY", "READY")
        self.window = self.owner.window(self.window.node)
        self.extended = None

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
            # Only an admitted observation advances the clock. Neither a
            # repeated input nor a faster combat stream buys another minute.
            if w.node.startswith(self.agent.route + ".") or (
                self.agent.route == "disc" and w.node == "daily.DONE"
            ):
                self.progress = w.node
        startup = self.preflight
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

    def recover(self, o, loc, trigger, status):
        w = self.window
        expected = destinations(self.agent)
        self.owner.context.update(
            route=self.agent.route,
            last=self.last_scene,
            step=self.confirmed,
            cause=loc.reason,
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
            attempts=max(loc.attempts, w.watch.attempts),
        ):
            w.unresolved()
            return False
        # Preserve the local workflow, action ledger and evidence floor.
        self.agent.previous = self.agent.offer = None
        self.agent.workflow.locator.resume_observation()
        return True
