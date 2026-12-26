"""Evidence pointers for a single live challenge. No image or input ownership."""

from pathlib import Path

# The route has already checked a matching pair, slot, receipt and/or price.
# Retain that evidence at its source. A second look at LOOT while leaving the
# domain must not be interpreted as a new settlement.
_PAIR = {
    "TEAM": "entry",
    "RECHALLENGE": "entry",
    "START": "matched",
    "TACET_FIGHT": "matched",
    "FIGHT": "combat",
    "PARTY_RESTORED": "restored",
    "CLEAR": "cleared",
    "TRUNK": "seek",
    "SCAN": "seek",
    "CHEST": "seek",
    "IN_RANGE": "prompt",
    "TREE": "interaction",
    "REWARD": "interaction",
    "RESIN": "payment",
    "SINGLE": "payment",
    "DOUBLE": "payment",
    "LOOT": "result",
    "SETTLED": "result",
    "BALANCE": "balance",
}

# Instant clears and rewards already in range do not need a fabricated
# attack or a movement. Never skip the interaction, price or result checks.
_NEXT = {
    None: {"entry"},
    "entry": {"matched"},
    "matched": {"combat", "cleared", "restored"},
    "combat": {"cleared", "restored"},
    "restored": {"entry"},
    "cleared": {"seek", "prompt"},
    "seek": {"prompt"},
    "prompt": {"interaction"},
    "interaction": {"payment"},
    "payment": {"result"},
    "result": {"balance"},
    "balance": {"settled"},
    "settled": set(),
}

# WuWa keeps search and payment in the C4 task until the result is visible.
WUTHERING_NODE = {
    "entry": "team",
    "matched": "C2",
    "combat": "C4",
    "restored": "C4.revive",
    "cleared": "C4",
    "seek": "C4",
    "prompt": "C4",
    "interaction": "C4",
    "payment": "C4",
    "result": "C5",
    "balance": "C5",
    "settled": "C6",
}


class ChallengeProgress:
    """One writer, called on the control thread after the existing frame checks."""

    def __init__(self, root, publish):
        self.root = Path(root)
        self.publish = publish
        self.phase = None
        self.latest = {}
        self.confirmed = None

    def segment(self, trace, expected):
        self.latest = {
            "trace": trace.directory.relative_to(self.root).as_posix(),
            "expected": expected,
        }

    def frame(self, frame):
        # Only keep identifiers, never full images or an unbounded frame log.
        row = self.latest
        if (
            frame.session_id
            and row.get("session_id") == frame.session_id
            and row["captured_ns"] < frame.captured_ns
        ):
            row["previous_frame_id"] = row["frame_id"]
        else:
            row.pop("previous_frame_id", None)
        row.update(
            session_id=frame.session_id,
            frame_id=frame.frame_id,
            captured_ns=frame.captured_ns,
        )

    def pair(self, scene):
        phase = _PAIR.get(scene)
        if not phase or phase == self.phase:
            return
        if (
            phase not in _NEXT[self.phase]
            or "previous_frame_id" not in self.latest
            or self.latest["previous_frame_id"] >= self.latest["frame_id"]
            or (self.confirmed and self.latest["trace"] == self.confirmed["trace"])
        ):
            raise ValueError(f"Invalid challenge evidence: {self.phase} -> {phase}")
        self.phase = phase
        self.confirmed = dict(self.latest, phase=phase, scene=scene)
        self.publish(self.confirmed)

    def reconcile(self):
        """Only the daily ledger may call this after its independent money check."""
        if self.phase != "balance":
            raise ValueError("Incomplete challenge evidence")
        self.phase = "settled"
        self.confirmed = dict(self.confirmed, phase=self.phase)
        self.publish(self.confirmed)

    def failure(self):
        return dict(self.latest, phase=self.phase, last_confirmed=self.confirmed)
