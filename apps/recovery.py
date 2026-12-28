"""One scoped recovery window shared by game-specific control policies.

The request carries admissible destinations, not executable actions. Only the
local IA can accept a fresh observation or advance its transaction ledger.
"""

import time
from dataclasses import dataclass, field

from . import incidents as ledger
from .state_watch import Limits, StateWatch
from .terra import Recheck


def previous_control(incidents, node, frame):
    """Pass the last control receipt only within this node and capture session."""
    if not incidents:
        return None
    row = incidents[-1]
    proof = row.get("delegation") or {}
    trigger = proof.get("trigger_frame") or {}
    decision = proof.get("decision") or {}
    delivery = proof.get("delivery")
    if (
        row.get("phase") != node
        or proof.get("phase") != node
        or row.get("status") not in ("open", "unresolved")
        or decision.get("choice") != "control"
        or delivery not in ("not_sent", "uncertain", "sent_unverified")
        or trigger.get("session_id") != frame.session_id
        or not isinstance(trigger.get("frame_id"), int)
        or trigger["frame_id"] >= frame.frame_id
    ):
        return None
    return dict(
        operation=(decision.get("command") or {}).get("op"),
        scene=decision.get("scene"),
        delivery=delivery,
        frame=trigger["frame_id"],
        next="relocate_on_fresh_view"
        if delivery == "not_sent"
        else "check_result_before_any_new_input",
    )


@dataclass
class Supervisor:
    game: str
    advisor: object = None
    owned: bool = False
    reviews: list = field(default_factory=list)
    recent: list = field(default_factory=list)
    disposition: str | None = None
    restarts: int = 0
    check: object = None
    context: dict = field(default_factory=dict)
    incidents: list = field(default_factory=list)
    on_change: object = None
    adaptations: list = field(default_factory=list, repr=False)

    def changed(self):
        if self.on_change:
            self.on_change()

    def confirm(self, frame, scene, node, *, recovery_node=None, verified_label=None):
        for trial in self.adaptations:
            if frame is not None and scene and trial.pattern.node == (recovery_node or node):
                trial.confirm(frame, (verified_label or scene).upper())
        self.adaptations[:] = [t for t in self.adaptations if not t.closed]
        if self.incidents:
            before = sum(r["status"] == "open" for r in self.incidents)
            ledger.verified(self.incidents, frame, scene, node, restarted=self.restarts > 0)
            if sum(r["status"] == "open" for r in self.incidents) < before:
                self.changed()

    def finish(self):
        self.end_trials("unverified_exit")
        ledger.finish(self.incidents)

    def end_trials(self, reason):
        for trial in self.adaptations:
            trial.stop(reason)
        self.adaptations.clear()

    def record(self, node, scene, intent=None):
        item = {"node": node, "scene": scene, "intent": intent}
        if not self.recent or self.recent[-1] != item:
            self.recent.append(item)
            del self.recent[:-5]

    def window(self, node, *, unknown=8):
        return ReviewWindow(self, node, unknown)

    def resume_branch(
        self, trial, pair, continue_local, *, node, expected, pending, training=False
    ):
        """An authored branch proposes a location. Only a local callback can accept it."""
        if self.game != trial.branch.game or self.preserve or self.advisor is not None:
            raise ValueError("handoff needs an isolated local supervisor")
        result = trial.handoff(
            pair,
            continue_local,
            node=node,
            intent=self.context.get("intent"),
            expected=expected,
            pending=pending,
            training=training,
        )
        if result["resumed"]:
            self.record(node, result["matched"], result["local"].get("next"))
            self.confirm(pair[-1], result["matched"], node)
        return result

    @property
    def preserve(self):
        return self.disposition in ("hold", "escalate")

    def archive(self, report):
        if self.game == "wuthering" and self.context.get("resource_download"):
            report["resource_download"] = self.context["resource_download"].copy()
        if self.game == "wuthering" and self.context.get("maintenance_until"):
            report["maintenance_until"] = self.context["maintenance_until"]
            report["notice_closed"] = self.context.get("notice_closed", False)
        if self.incidents:
            report["incidents"] = list(self.incidents)
        if self.reviews:
            report["external_reviews"] = list(self.reviews)
        if self.disposition:
            report["disposition"] = self.disposition
        if self.restarts:
            report["restarts"] = self.restarts


class ReviewWindow:
    def __init__(self, owner, node, unknown):
        self.owner = owner
        self.node = node
        self.gate = Recheck(owner.advisor)
        self.watch = StateWatch(Limits(unknown_s=unknown))
        self.start = time.monotonic()
        self.attempted = False
        self.trigger = None
        self.duration = 0
        self.interruption = ledger.Interruption(self)

    def propose_branch(self, frame, cfg, *, expected, pending, folder):
        """Escalate one offline incident. No fallback to live, CLI or the old candidate list."""
        from apps.claude_authoring import request

        if (
            self.attempted
            or self.owner.preserve
            or pending is not False
            or not expected
            or frame.origin != "REPLAY"
            or frame.input_ready
            or self.owner.game != frame.window.game
        ):
            raise ValueError("ineligible authoring window")
        self.attempted = True
        self.trigger = frame.frame_id
        return request(
            cfg, self.owner.game, self.node, self.owner.context["intent"], expected, frame, folder
        )

    def context(self, frame, scene, expected, targets, pending, startup, level):
        allowed = ["hold", "escalate"]
        if not pending:
            allowed.extend(("wait", "observe"))
            allowed.extend(sorted(k for k, v in targets.items() if v))
            if self.owner.owned:
                allowed.append("abort")
                if startup and self.owner.restarts < 3:
                    allowed.append("restart")
        return {
            "episode": f"{frame.session_id}:{frame.frame_id}",
            "state": self.node,
            "observed": scene,
            "expected": sorted(expected),
            "allowed": allowed,
            "targets": {} if pending else {k: sorted(v) for k, v in targets.items() if v},
            "owned": self.owner.owned,
            "restarts": self.owner.restarts,
            "elapsed_s": round(time.monotonic() - self.start, 3),
            "level": level,
            "recent": self.owner.recent.copy(),
            "task": self.owner.context.copy(),
        }

    def ask(
        self,
        frame,
        trigger,
        *,
        scene,
        expected=(),
        targets=None,
        pending=False,
        startup=False,
        issues=(),
        level="local",
        attempts=None,
        trace=None,
        incident=None,
        detail=None,
        replay_rules=None,
    ):
        if (
            self.attempted
            or frame is None
            or frame.window.game != self.owner.game
            or (
                replay_rules is None
                and (
                    frame.origin != "WGC" or not frame.input_ready or not frame.window.is_foreground
                )
            )
            or (
                replay_rules is not None
                and (frame.origin != "REPLAY" or frame.input_ready or replay_rules.mode != "replay")
            )
        ):
            return False
        self.owner.end_trials("new_incident")
        self.attempted = True
        self.trigger = trigger
        ctx = self.context(frame, scene, expected, targets or {}, pending, startup, level)
        previous = previous_control(self.owner.incidents, self.node, frame)
        if previous:
            ctx["previous_control"] = previous
        if detail:
            # Per-incident instruction, never inherited by the next game or node.
            ctx["detail"] = detail
        if replay_rules is not None:
            ctx["simulation_only"] = True
        if self.gate.delegation:
            ctx["last_intent"] = self.owner.context.get("intent") or (
                self.owner.recent[-1].get("intent") if self.owner.recent else None
            )
        if scene == "UPDATE_REQUIRED":
            ctx["allowed"] = ["hold", "escalate"]
        if self.owner.check:
            self.owner.check()
        count = self.watch.attempts if attempts is None else attempts
        if incident is None:
            kind = "loading" if startup and trigger in ("timeout", "unknown") else trigger
            incident = ledger.begin(
                self.owner.incidents,
                self.node,
                frame,
                scene,
                kind,
                trigger,
                startup=startup,
                pending=pending,
                attempts=count,
            )
        ctx.update(
            incident=incident["kind"],
            startup=startup,
            fault_frame=incident.get("frame"),
            observed_s=incident.get("observed_s"),
        )
        self.owner.changed()
        called = time.monotonic()
        ok = self.gate.ask(
            frame,
            self.node,
            trigger,
            count,
            pending=pending,
            issues=issues,
            control=ctx,
            **({"replay_rules": replay_rules} if replay_rules is not None else {}),
        )
        trial = self.gate.adaptation
        local = bool(trial and trial.hit)
        if trial:
            self.owner.adaptations.append(trial)
            incident["rule_id"] = trial.pattern.key
            incident["rule_source"] = trial.audit["source"]
        if self.gate.delegation and self.gate.delegation.audit:
            incident["delegation"] = self.gate.delegation.audit
        if self.owner.check:
            self.owner.check()
        result = self.gate.result or {
            "choice": "hold",
            "scene": "UNKNOWN",
            "reason": "no live reviewer",
        }
        audit = dict(
            result,
            phase=self.node,
            trigger=trigger,
            attempts=count,
            observed=scene,
            pending=pending,
            frame_id=frame.frame_id,
            session_id=frame.session_id,
            captured_ns=frame.captured_ns,
        )
        if trial:
            audit.update(
                rule_id=trial.pattern.key, choice=trial.pattern.operation, scene=trial.pattern.scene
            )
        if self.owner.advisor and not local:
            incident.update(
                external=audit["choice"],
                reply_valid=self.gate.accepted,
                reason=result.get("reason", ""),
                elapsed_s=round(time.monotonic() - called, 3),
                review_frame=ledger.reference(frame, scene),
            )
            self.owner.changed()
        if trace:
            trace.append(
                "local_rule" if local else "external_review" if self.gate.result else "self_check",
                result=audit,
            )
        if self.gate.result and not local:
            self.owner.reviews.append(audit)
        if not ok:
            if self.owner.advisor:
                self.owner.disposition = result["choice"]
            return False
        self.duration = 30 if result["choice"] == "wait" else 12
        self.watch.reset()
        return True

    def enable(self, controller=None, *, trace=None):
        self.gate.enable(controller, self.owner.check, trace=trace)

    def admit(self, frame):
        admitted = self.gate.admit(frame)
        if not admitted and self.gate.delegation and self.gate.delegation.used:
            self.owner.changed()
        return admitted

    def fresh(self, frame):
        return self.gate.fresh(frame)

    def network_after_wait(self):
        """A confirmed new network overlay may interrupt one previous loading wait."""
        if (
            self.attempted
            and self.trigger != "network"
            and (self.gate.result or {}).get("choice") == "wait"
        ):
            self.gate = Recheck(self.owner.advisor)
            self.attempted = False

    def agrees(self, scene):
        return self.gate.agrees(scene)

    def unresolved(self):
        if self.gate.adaptation:
            self.gate.adaptation.stop("unverified_exit")
        if self.owner.advisor and self.owner.disposition is None:
            self.owner.disposition = "hold"
