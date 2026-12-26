"""Bounded, read-only recovery at the end of an observation window."""

from dataclasses import dataclass


@dataclass
class PairTail:
    """Finish a started pair once. Never resets a node budget or authorizes input."""

    gap_ns: int
    used: bool = False

    def allow(self, frame, scene, expected, *, now_ns, receipt, trace=None):
        if self.used or not receipt or not scene or scene not in (expected or ()):
            return False
        if scene.upper() in {"UNKNOWN", "FULL", "EXIT", "ABORT", "RECONNECT"}:
            return False
        if not 0 <= now_ns - frame.captured_ns < self.gap_ns:
            return False
        if (
            receipt.state != "SENT"
            or frame.captured_ns <= receipt.completed_ns
            or receipt.session_id != frame.session_id
            or frame.frame_id <= receipt.frame_id
        ):
            return False
        self.used = True
        if trace:
            trace.append(
                "local_pair_tail",
                scene=scene,
                frame_id=frame.frame_id,
                session_id=frame.session_id,
                age_ms=(now_ns - frame.captured_ns) // 1_000_000,
            )
        return True
