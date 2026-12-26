"""Bounded failure evidence for a single NTE observation deadline."""

from collections import deque

from visual_processing.demonstration import Trace

from .agent import VERSION


class FailureWindow:
    """Keep only references while observing. Write images on terminal failure only."""

    def __init__(self, session, expected):
        gate = session.gate
        self.expected = list(expected or (sorted(gate.expected) if gate else ()))
        self.prior = gate.locator.current if gate else None
        self.before = session.pair or ()
        self.first = ()
        self.reason = None
        self.tail = deque(maxlen=2)
        self.vp = deque(maxlen=2)
        self.status = None

    def reject(self, reason, *, pair=False):
        if not self.first and self.tail:
            self.first = tuple(self.tail) if pair else (self.tail[-1],)
            self.reason = reason

    def assessed(self, result):
        o = result.observation
        self.vp.append(
            {
                "frame_id": o.frame.frame_id,
                "scene": o.scene,
                "level": o.detail,
                "levels": [step["level"] for step in result.steps],
                "reason": result.decision.reason,
            }
        )

    def save(self, session, error):
        if not session.folder:
            return
        code = getattr(error, "code", type(error).__name__)
        self.reject(code, pair=True)
        trace = session.trace
        if trace is None:
            # Cold-start or passive observation. Never edit a settled action segment.
            name = f"{session.serial:03}-review"
            if (session.folder / name).exists():
                name += f"-{session.observed.frame_id}"
            trace = Trace(
                session.folder / name,
                "nte",
                source="local",
                version=session.state.get("package") or VERSION,
            )
            for frame in self.before:
                trace.record(frame)
        # An active segment already contains the decision frames and the receipt.
        # The first rejected and final exposures can overlap.
        for frame, _ in (*self.first, *self.tail):
            if not trace.previous or frame.captured_ns > trace.previous.captured_ns:
                trace.record(frame)
        last, scene = self.tail[-1] if self.tail else (None, None)
        receipt = session.receipt
        session.state["trace_point"] = {
            "event": "stop",
            "code": code,
            "node": session.state.get("node"),
            "observed": scene,
            "expected": self.expected,
            "trace": trace.directory.name,
            "frame_id": last.frame_id if last else None,
            "session_id": last.session_id if last else None,
            "basis_frame_id": receipt.frame_id if receipt else None,
        }
        trace.append(
            "stop",
            code=code,
            scene=scene,
            expected=self.expected,
            node=session.state.get("node"),
            prior_view=self.prior,
            view=session.gate.locator.current if session.gate else None,
            session_id=trace.previous.session_id if trace.previous else None,
            frame_id=last.frame_id if last else None,
            first_rejection=self.reason,
            first_frames=[[f.frame_id, name] for f, name in self.first],
            final_frames=[[f.frame_id, name] for f, name in self.tail],
            vp=list(self.vp),
            gate=self.status,
            action=session.intent if receipt else session.state.get("action"),
            basis_frame_id=receipt.frame_id if receipt else None,
            input_pending=receipt is not None,
            pending=session.state.get("pending"),
        )
