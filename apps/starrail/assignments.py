"""Optional phone excursion after Daily Training. No assignment editing or payment."""

from dataclasses import dataclass
from time import monotonic

from apps.daily_extras import Visit
from apps.growth import atomic
from apps.menu_rewards import rewards
from ext_intf.control import Command
from visual_processing.games.starrail_assignments import icons, read, same_work

from .route import complete

# Read-only reconciliation can start soon after dismissing the item overlay.
SETTLE_NS = {
    "open": 850_000_000,
    "collect": 850_000_000,
    "ack": 300_000_000,
    "back": 300_000_000,
}
POINTS = {
    "open": (1702, 336, 1780, 410),
    "collect": (1408, 904, 1584, 952),
    "ack": (886, 778, 1035, 803),
}


def eligible(task, obs):
    """Only the daily owner invokes this on its ordinary post-training phone pair."""
    report = task.snapshot.get("rewards") or {}
    return (
        task.phase in ("to_phone", "phone")
        and not task.trial
        and not task.refresh_only
        and obs.scene == "PHONE"
        and obs.status == "ok"
        and not task.pending
        and complete(task.snapshot.get("daily") or {})
        and not task.snapshot.get("pending_battle")
        and not report.get("pending")
        and "assignments" not in report
        and sum(e.get("id") == "assignments" and e.get("label") == "委托" for e in obs.elements)
        == 1
    )


@dataclass
class Cycle:
    phase: str = "entry"
    status: str = "unverified"
    pending: bool = False
    receipt_seen: bool = False
    slots: int | None = None
    original: tuple | None = None
    hours_after: int | None = None

    def leave_if_board(self, left, right):
        """At timeout, only back out of the known board. Never handle an unknown overlay."""
        if self.phase not in ("board", "receipt", "check"):
            return False
        a, b = read(left), read(right)
        if a != b or b.scene not in ("ready", "running", "board"):
            return False
        self.phase = "return"
        return True

    def advance(self, left, right):
        """Consume a fresh frame pair. Only one proposal can leave each state."""
        a, b = read(left), read(right)
        if a != b or b.scene == "unknown":
            return None
        if self.phase == "entry" and b.scene == "phone":
            self.phase = "board"
            return "open"
        if self.phase == "board" and b.scene == "ready":
            previous, current = icons(left), icons(right)
            if b.slots is None or not b.slots or not same_work(previous, current):
                return None
            self.original = current
            self.slots = b.slots
            self.pending = True
            self.status = "submitted_unverified"
            self.phase = "receipt"
            return "collect"
        if self.phase == "receipt" and b.scene == "items":
            self.receipt_seen = True
            self.phase = "check"
            return "ack"
        if self.phase in ("board", "receipt", "check") and b.scene == "running":
            previous, current = icons(left), icons(right)
            if not same_work(previous, current):
                return None
            self.hours_after = b.hours
            if self.phase == "board":
                self.slots = b.slots
                self.status = "already_running"
            elif (
                self.receipt_seen
                and self.slots == b.slots
                and same_work(self.original, previous)
                and same_work(self.original, current)
            ):
                self.status = "claimed_running"
                self.pending = False
            else:
                self.status = "running_unverified"
            self.phase = "return"
            return "back"
        if self.phase == "return" and b.scene == "phone":
            self.phase = "finished"
            return "done"
        return None

    def report(self):
        return {
            "phase": self.phase,
            "status": self.status,
            "slots": self.slots,
            "pending": self.pending,
            "receipt_seen": self.receipt_seen,
            "hours_after": self.hours_after,
        }


class AssignmentVisit(Visit):
    """Reuse the daily owner's capture, stop checks, receipt binding and trace format."""

    def persist(self):
        self.log.update(self.cycle.report())
        if self.cycle.pending and self.cycle.phase in ("return", "finished"):
            self.log["review"] = "assignment_unverified"
        self.report["assignments"] = self.log
        atomic(self.folder / "summary.json", self.log)
        self.save()

    def run(self):
        self.task = "assignments"
        self.submitted = False
        self.cycle = Cycle()
        self.persist()
        last = pair = None
        until = monotonic() + 6
        # Do not mix stale frames or resend a claim while a popup is animating.
        while monotonic() < until:
            self.guard()
            frame = self.read()
            self.validate(frame)
            if not frame.input_ready or frame.captured_ns <= self.after:
                last = pair = None
                continue
            if (
                last is None
                or last.frame_id >= frame.frame_id
                or not 0 < frame.captured_ns - last.captured_ns < 3_500_000_000
            ):
                last = frame
                pair = None
                continue
            pair = (last, frame)
            last = frame
            action = self.cycle.advance(pair[0].pixels, pair[1].pixels)
            if not action:
                if monotonic() < until - 1.5 or not self.cycle.leave_if_board(
                    pair[0].pixels, pair[1].pixels
                ):
                    continue
                self.log["review"] = "assignment_unverified"
                action = "back"
            if action == "done":
                self.trace(pair, "returned")
                self.persist()
                return
            if action == "back":
                command = Command.for_frame(frame, "escape")
            else:
                command = Command.for_frame(frame, "click_element", POINTS[action])
            self.send(pair, "assignment_" + action, command, settle_ns=SETTLE_NS[action])
            last = pair = None
            until = monotonic() + 8
        # Let the parent SM take fresh observations and escalate any
        # blocking overlay normally. Never blindly close an unknown modal.
        self.log["review"] = "assignment_unverified"
        if pair is not None:
            self.trace(pair, "assignment_unverified")
        if last is not None:
            self.log["last_frame"] = last.frame_id
        self.persist()


def visit_phone(task, camera, ctrl, guard, note, anchor):
    report = rewards(task.snapshot)

    def checkpoint():
        note(
            "ASSIGNMENT_STATE",
            None,
            assignment=visit.cycle.report(),
            trace=visit.folder.name,
        )

    visit = AssignmentVisit(
        "starrail",
        lambda: camera.capture(timeout=3),
        ctrl,
        None,
        guard or (lambda: None),
        report,
        checkpoint,
        anchor,
    )
    visit.run()
