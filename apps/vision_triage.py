"""Shared plumbing for game-owned perception decisions. Never emits game controls."""

from dataclasses import dataclass

from visual_processing.observation import Observation
from visual_processing.stream import VisionRequest


@dataclass(frozen=True)
class Decision:
    kind: str
    reason: str
    request: VisionRequest | None = None
    usable_fields: tuple[str, ...] = ()
    deferred_issues: tuple[str, ...] = ()

    def __post_init__(self):
        if self.kind not in {"accept", "partial", "wait", "upgrade", "review"}:
            raise ValueError("unknown vision decision")
        if (self.kind == "upgrade") != (self.request is not None):
            raise ValueError("only an upgrade carries a new vision request")

        if self.kind == "partial":
            if not self.usable_fields or not self.deferred_issues:
                raise ValueError("partial evidence requires a scope and deferred issues")
        elif self.usable_fields or self.deferred_issues:
            raise ValueError("only partial evidence has restricted scope")

    def usable_facts(self, obs):
        """Never promote the entire observation when only a subtask is safe."""
        if self.kind == "accept":
            return dict(obs.facts)
        if self.kind == "partial":
            return {key: obs.facts[key] for key in self.usable_fields}
        return {}

    def metadata(self):
        return {
            "kind": self.kind,
            "reason": self.reason,
            "next_level": self.request.level if self.request else None,
            **(
                {
                    "usable_fields": list(self.usable_fields),
                    "deferred_issues": list(self.deferred_issues),
                }
                if self.kind == "partial"
                else {}
            ),
        }


@dataclass(frozen=True)
class Assessment:
    observation: Observation
    steps: tuple
    decision: Decision


def partial(obs, reason, fields):
    """Only the game policy knows which independently checked facts still apply."""
    q = obs.confidence
    if (
        not obs.issues
        or q.scene != "high"
        or q.reasons
        or set(obs.requested) - {"scene", *fields}
        or any(obs.facts.get(k) is None or q.fields.get(k) != "high" for k in fields)
    ):
        return None
    return Decision(
        "partial",
        reason,
        usable_fields=tuple(fields),
        deferred_issues=tuple(obs.issues),
    )


def upgrade(obs, reason, request):
    """Changing depth must not silently drop a field required by the caller."""
    return Decision("upgrade", reason, VisionRequest(request.level, request.fps, obs.requested))


def realtime_retry(obs, reason, fast, detail):
    """Only the game's IA may opt a fast scene into this intermediate pass.

    Keep the field scope and a short cadence while reacquiring motion. Once
    the game identifies a menu, its own policy always asks for full detail.
    """
    if obs.detail == "L1":
        return upgrade(obs, reason, VisionRequest("L2", min(fast.fps, 10)))
    if obs.detail == "L2":
        return upgrade(obs, reason, detail)
    return Decision("review", reason)


def step(obs, decision):
    return {
        "level": obs.detail,
        "requested": list(obs.requested),
        "scene": obs.scene,
        "issues": list(obs.issues),
        **obs.confidence.metadata(),
        "elapsed_ms": obs.elapsed_ms,
        "decision": decision.metadata(),
    }


async def assess_frame(processor, policy, frame, *, start=None):
    """Assess an immutable source frame. No retries on another frame, IO or actions."""
    if frame.window.game != policy.game:
        raise ValueError("game policy mismatch")
    request = start or policy.select(None)
    history = []
    while True:
        obs = await processor.process(frame, level=request.level, requested=request.fields)
        decision = policy.decide(obs)
        history.append(step(obs, decision))
        if decision.kind != "upgrade":
            return Assessment(obs, tuple(history), decision)
        if decision.request.level <= request.level:
            raise ValueError("vision policy must strictly increase the level")
        if set(decision.request.fields) != set(request.fields):
            raise ValueError("vision policy must preserve requested fields")
        request = decision.request
