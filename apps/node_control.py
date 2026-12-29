"""Two coordinated views of IA state. Task events never come from scene names.

A chart edge consumes a verified event supplied by the game controller. Visual
localization only schedules a controller evaluation. It cannot send an input,
authorize a purchase or declare a daily task finished.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from importlib import import_module

from apps.vision_triage import Assessment, step
from visual_processing.stream import VisionRequest


class Mode(str, Enum):
    EVENT = "event"
    PERIODIC = "periodic"
    CONTINUOUS = "continuous"


@dataclass(frozen=True)
class Recovery:
    action: str
    limit: int = 3
    interval: float = 1.2
    timeout: float = 14
    grace: float = 2.5


READ = Recovery("重读关键区域")
CHECK = Recovery("复查上游证据")
LOAD = Recovery("等加载和前台稳定", 4, 2.5, 120, 35)
WORLD = Recovery("等世界界面稳定", 4, 2.5, 150, 48)
VERIFY = Recovery("只复核结果，禁止重复提交", 3, 1.2, 22, 4)
TRACK = Recovery("暂停移动并重找目标", 3, 0.35, 5, 0.35)
FIGHT = Recovery("中断连招并重认战斗状态", 3, 0.25, 4, 0.25)
STOP = Recovery("停止并记录", 1, 0, 1, 0)
RETRY = Recovery("核对未决操作后恢复", 3, 2.5, 60, 0)
EVENT = Mode.EVENT
PERIODIC = Mode.PERIODIC
CONTINUOUS = Mode.CONTINUOUS
DETAIL = VisionRequest("L3", 2)
# Menus and passive waits have no reflex deadline.
MENU = WAIT = DETAIL


@dataclass(frozen=True)
class Node:
    title: str
    request: VisionRequest | None
    mode: Mode
    recovery: Recovery
    edges: dict[str, str]


def task(title, request=None, *, mode=EVENT, recovery=None, **edges):
    return Node(title, request, mode, recovery or (READ if request else CHECK), edges)


def view(title, request, targets, *, mode=EVENT, recovery=READ):
    """For screen nodes the destination's evidence is the edge guard."""
    return Node(title, request, mode, recovery, {t: t for t in targets.split()})


@dataclass(frozen=True)
class Profile:
    policy: object
    tasks: dict[str, Node]
    views: dict[str, Node]
    classify: Callable
    watch: Callable

    def __post_init__(self):
        for nodes in (self.tasks, self.views):
            for name, node in nodes.items():
                if set(node.edges.values()) - nodes.keys():
                    raise ValueError(f"unknown destination: {name}")
                if node.request and node.request.fps > self.policy.limit:
                    raise ValueError(f"excessive cadence: {name}")
                if nodes is self.views and (
                    name.split(".")[0] not in self.tasks or not node.request
                ):
                    raise ValueError(f"invalid substate: {name}")


def profile(game):
    if game not in ("starrail", "wuthering", "zzz", "genshin", "nte", "silverpalace"):
        raise ValueError("no node policy")
    return import_module(f"apps.{game}.nodes").PROFILE


class Workflow:
    """Task state machine driven by the owning planner's verified outcomes."""

    def __init__(self, game):
        self.config = profile(game)
        self.current = "A1"
        self.recoveries = 0
        self.plan_frozen = False
        self.failures = 0
        self.locator = Locator(game)

    def failed_check(self):
        """Called once per failed business check, never for frames within it."""
        if not self.node.edges or self.node.recovery == STOP:
            return "stop"
        self.failures += 1
        if self.failures == self.node.recovery.limit:
            return "external_review"
        return "retry" if self.failures < self.node.recovery.limit else "blocked"

    def schedule(self, location=None):
        """Choose a substate cadence only within its active task.

        Tasks without a request consume events from the planner, never a camera.
        """
        if not self.node.request:
            return self.node.mode, None
        if (
            location
            and location.node
            and (
                location.node.split(".")[0] == self.current
                or (self.current == "B3" and location.node.startswith("A6."))
            )
        ):
            return location.mode, location.request
        return self.node.mode, self.node.request

    @property
    def node(self):
        return self.config.tasks[self.current]

    def signal(self, event, *, pending=False):
        if not self.node.edges:
            raise ValueError("terminal state")
        if self.failures >= self.node.recovery.limit and event not in {
            "interrupted",
            "blocked",
            "failed",
            "unresolved",
        }:
            raise ValueError("local checks exhausted")
        # Only a first verified shortfall consumes the startup proposal.
        if self.current == "B2":
            if event == "repeat" and not self.plan_frozen:
                raise ValueError("missing frozen plan")
            if event == "incomplete" and self.plan_frozen:
                event = "repeat"
        if event == "blocked" and not self.current.startswith("D"):
            dest = "D4"
        elif event == "interrupted" and not self.current.startswith("D"):
            dest = "D1"
        elif event in self.node.edges:
            dest = self.node.edges[event]
        else:
            raise ValueError(f"illegal event {event} at {self.current}")
        if pending and dest not in {"D1", "D4", "D5", "D6", "D8", "D9"}:
            raise ValueError("unresolved action")
        if dest == "D2":
            if self.recoveries >= self.config.tasks["D2"].recovery.limit:
                dest = "D6"
            else:
                self.recoveries += 1
        if self.current == "A6" and event == "frozen":
            self.plan_frozen = True
        self.current = dest
        self.failures = 0
        return dest


@dataclass(frozen=True)
class Location:
    prior: str | None
    node: str | None
    status: str
    reason: str
    attempts: int
    request: VisionRequest
    mode: Mode | None

    @property
    def changed(self):
        return self.node is not None and self.prior is not None and self.node != self.prior


class Locator:
    """One per run. Remembers the last reliable node while the next view is uncertain."""

    def __init__(self, game, *, phase_budget=False, advisor=None):
        self.advisor = advisor
        self.advice = None
        self.config = profile(game)
        self.phase_budget = phase_budget
        self.current = None
        self.request = self.config.policy.STANDARD
        self.session = None
        self.at = -1
        self.after = -1
        self.frame_id = -1
        self.tick_ns = -1
        self.active = None
        self.last_verified = -1
        self.blocked = False
        self._resolved()

    def _resolved(self):
        self.since = None
        self.attempts = 0
        self.retry_ns = 0

    def resume_observation(self):
        """Re-open the reader without clearing the source or receipt boundary."""
        self.blocked = False
        self.request = DETAIL
        self._resolved()

    def after_input(self, receipt):
        """Enforce source time. A sent receipt never proves a state transition."""
        end = receipt.get("completed_ns")
        if (
            not self.session
            or receipt.get("state") != "SENT"
            or receipt.get("session_id") != self.session[1]
            or receipt.get("frame_id") != self.frame_id
            or type(end) is not int
            or end <= self.at
            or self.after >= self.at
        ):
            raise ValueError("stale or mismatched receipt")
        self.after = end

    def _locate(self, obs, d):
        if (
            d.kind not in ("accept", "partial")
            or obs.confidence.reasons
            or obs.confidence.scene != "high"
        ):
            return None
        return self.config.classify(obs, d.usable_facts(obs), self.current)

    async def read(self, processor, frame, *, request=None):
        """Re-evaluate the same replay pixels at higher depth before counting a failure."""
        if frame.origin != "REPLAY" or frame.window.game != self.config.policy.game:
            raise ValueError("requires matching replay frame")
        req = request or self.request
        history = []
        while True:
            obs = await processor.process(frame, level=req.level, requested=req.fields)
            d = self.config.policy.decide(obs)
            history.append(step(obs, d))
            if req.level == "L3" or d.kind == "wait":
                break
            candidate = self._locate(obs, d)
            needed = self.config.views[candidate].request.level if candidate else "L3"
            if d.kind != "upgrade" and req.level >= needed:
                break
            # Follow the same game-owned ladder as live streams and PairGate.
            # A same-frame reread is still a single observation to the locator.
            next_req = d.request or VisionRequest(DETAIL.level, DETAIL.fps, req.fields)
            if next_req.level <= req.level or set(next_req.fields) != set(req.fields):
                raise ValueError("upgrade must increase depth and preserve requested fields")
            req = next_req
        return Assessment(obs, tuple(history), d)

    def observe(self, obs, decision, *, continuation=False):
        """Return a scheduling event, never a GUI command. Unknown views cannot tick."""
        f = obs.frame
        prior = self.current
        now = f.captured_ns
        if f.window.game != self.config.policy.game:
            raise ValueError("wrong game")

        def result(status, reason, node=None):
            if status == "external_review" and self.advisor is not None:
                rule = self.config.views[self.current].recovery if self.current else LOAD
                trigger = "exhausted" if self.attempts >= rule.limit else "timeout"
                # Advisory result only. This locator remains blocked until the owner
                # can independently reacquire the page. Never clear pending actions.
                self.advice = self.advisor.review(
                    f.window.game,
                    self.current or "acquire",
                    trigger,
                    self.attempts,
                    rule.limit,
                    f if getattr(self.advisor, "provider_name", None) == "Claude" else f.pixels,
                    pending=self.after > self.last_verified,
                    issues=obs.issues,
                )
            mode = self.config.views[node].mode if node else None
            return Location(prior, node, status, reason, self.attempts, self.request, mode)

        if self.blocked:
            return result("blocked", "already_escalated")
        key = (f.origin, f.session_id)
        if (
            self.session is not None
            and self.session != key
            and not (continuation and self.session[0] == f.origin == "REPLAY")
        ):
            raise ValueError("unexpected source change")
        if (
            min(now, f.received_ns) <= self.after
            or now <= self.at
            or (key == self.session and f.frame_id <= self.frame_id)
        ):
            return result("stale", "old_frame")
        self.session, self.at, self.frame_id = key, now, f.frame_id
        candidate = self._locate(obs, decision)
        observing = False
        if not candidate and decision.kind in {"wait", "review"}:
            recent = prior if 0 <= now - self.last_verified <= 4_000_000_000 else None
            candidate = self.config.watch(obs, decision, recent)
            observing = candidate is not None
        if candidate:
            if (
                prior
                and candidate != prior
                and candidate not in self.config.views[prior].edges
                and not candidate.startswith("D")
            ):
                return self._miss(result, now, "unexpected_transition")
            node = self.config.views[candidate]
            self.current = candidate
            self.request = node.request
            if prior != candidate:
                self._resolved()
                self.active = None
            if observing:
                # The page is identifiable, but its fields are not ready. Never
                # reset the wait deadline on successive animation frames.
                pending = self._miss(result, now, decision.reason, waiting=decision.kind == "wait")
                if pending.status == "external_review":
                    return pending
                return result("watch", decision.reason, candidate)
            self._resolved()
            self.last_verified = now
            if decision.kind == "partial":
                return result("partial", decision.reason, candidate)
            if self.active != candidate:
                self.active = candidate
                self.tick_ns = now
                return result("enter", "new_node", candidate)
            if node.mode != EVENT and (now - self.tick_ns) * node.request.fps >= 1_000_000_000:
                self.tick_ns = now
                return result("tick", node.mode.value, candidate)
            return result("hold", "same_node", candidate)
        if decision.kind == "upgrade":
            self.request = decision.request
        return self._miss(
            result,
            now,
            decision.reason if decision.kind != "accept" else "missing_evidence",
            waiting=decision.kind in ("wait", "upgrade"),
        )

    def _miss(self, result, now, reason, *, waiting=False):
        # The menu probe counts failures with its own phase deadline.
        if self.phase_budget:
            return result("wait", reason)
        rule = self.config.views[self.current].recovery if self.current else LOAD
        if self.since is None:
            self.since = now
        elapsed = (now - self.since) / 1e9
        status = "wait"
        if not waiting and elapsed >= rule.grace and now >= self.retry_ns:
            self.attempts += 1
            self.retry_ns = now + round(rule.interval * 1e9)
            self.request = DETAIL
            status = "retry"
        if elapsed >= rule.timeout or self.attempts >= rule.limit:
            self.blocked = True
            return result("external_review", reason)
        return result(status, reason)
