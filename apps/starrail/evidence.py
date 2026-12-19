"""Connect daily route decisions to fresh observations without driving the route."""

import json
from datetime import UTC, datetime


class RouteEvidence:
    """Only verified pairs can become the basis of a new decision.

    The phase in the runner is a program counter. It may change before the
    system has even accepted input. Track the observed scene independently.
    """

    def __init__(self, task, journal, save):
        self.task = task
        self.journal = journal
        self.save = save
        self.action = {}
        self.basis = None
        self.frame = self.obs = None
        self.expected = []
        self.first = []
        self.source_phase = task.phase

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if error is not None:
            self.failure(error)

    async def recheck(self, processor, frame):
        """Reconciliation reads run before the normal route loop."""
        self.reading(frame)
        obs = await processor.process(frame)
        self.observe(obs)
        self._emit("RECHECK")
        return obs

    def _ref(self, frame, *, persist=True):
        if frame is None:
            return None
        point = {
            "session_id": frame.session_id,
            "frame_id": frame.frame_id,
            "captured_ns": frame.captured_ns,
        }
        if persist and self.journal:
            sample = self.save(frame)
            point["sample"] = sample.parent.relative_to(self.journal.parent).as_posix()
        return point

    def _emit(self, event, **extra):
        point = dict(
            event=event,
            phase=self.task.phase,
            **self.action,
            expected=self.expected,
            **extra,
        )
        if self.obs is not None:
            point.update(
                observed=self.obs.scene,
                issues=self.obs.issues,
                level=getattr(self.obs, "detail", "v1"),
            )
        point["frame"] = self._ref(self.frame)
        if self.journal:
            point["journal"] = self.journal.name
        self.task.snapshot["trace_point"] = point
        if self.journal:
            path = self.journal.parent / "supervision" / self.journal.name
            path.parent.mkdir(exist_ok=True)
            row = dict(point, at=datetime.now(UTC).isoformat())
            if self.obs is not None:
                row["facts"] = self.obs.facts
            with path.open("a", encoding="utf8") as stream:
                print(json.dumps(row, ensure_ascii=False), file=stream)

    def wait(self, expected):
        self.expected = sorted(expected or ())
        self.first.clear()
        self.frame = self.obs = None

    def reading(self, frame):
        # Only called after checking identity, foreground and receipt order.
        self.frame, self.obs = frame, None

    def observe(self, obs):
        self.frame, self.obs = obs.frame, obs

    def suspect(self, reason, *, attempts=0, detail=None):
        # Retain one example per failure and at most two per action. The
        # terminal sample is always preserved, even when sampling is capped.
        if reason not in self.first and len(self.first) < 2:
            self.first.append(reason)
            self._emit(
                "MISMATCH",
                reason=reason,
                attempts=attempts,
                probe_level="L3" if detail else None,
                probe_scene=detail.scene if detail else None,
            )

    def pair(self, first, obs):
        self.observe(obs)
        self.source_phase = self.task.phase
        # A stable pair means that the scene can be evaluated. It is not
        # proof that a previous claim, debit or other action succeeded.
        if self.action:
            self._emit("OBSERVED_PAIR", result_pair_start=self._ref(first.frame, persist=False))
        self.basis = first.frame

    def decision(self, step):
        cause = self.action.get("action_id")
        self.action = {
            "source_phase": self.source_phase,
            "requested_phase": self.task.phase,
            "intent": step.intent,
            "follows": cause,
            "basis": self._ref(self.frame, persist=False),
            "pair_start": self._ref(self.basis, persist=False),
        }
        self.expected = []
        if step.command is not None:
            self.action["action_id"] = f"{self.frame.session_id}/{self.frame.frame_id}"
        else:
            self._persist_pair()
        self._emit("DECISION", reason=step.reason)
        return self.action.copy()

    def _persist_pair(self):
        if self.basis is not None:
            self.action["pair_start"] = self._ref(self.basis)
            self.basis = None

    def dispatch(self, status, **info):
        # Defer encoding the first frame until the time-sensitive input is over.
        self._persist_pair()
        self.action["dispatch"] = status
        self._emit("DISPATCH", **info)

    def failure(self, exc):
        try:
            context = {}
            if self.basis is not None and self.action.get("basis") != self._ref(
                self.frame, persist=False
            ):
                context["result_pair_start"] = self._ref(self.basis)
            else:
                self._persist_pair()
            self._emit(
                "STOP",
                reason=getattr(exc, "code", type(exc).__name__),
                pending=self.task.snapshot.get("pending_action"),
                **context,
            )
        except Exception as trace_error:  # noqa: BLE001 - never mask the original exception
            # Preserve the original control fault even on a full trace volume.
            self.task.snapshot["trace_error"] = type(trace_error).__name__
