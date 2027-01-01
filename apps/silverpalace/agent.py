"""Read-only replay observer. Keep labels and business receipts separate."""

from dataclasses import dataclass

from .nodes import BY_SCENE


@dataclass(frozen=True)
class Finding:
    frame_id: int
    node: str | None
    intent: str
    evidence: tuple[int, ...]
    input_allowed: bool = False


def question(scene, facts):
    if scene == "DAILY":
        progress = facts.get("steps")
        if not progress:
            return "locate_steps"
        if progress["value"] >= progress["limit"]:
            return "inspect_tier_receipts"
        if facts.get("claim_text"):
            return "distinguish_task_and_tier"
        return "inspect_task_list"
    return {
        "LOGIN": "inspect_entry",
        "WORLD": "locate_schedule",
        "MAIL": "inspect_attachments",
        "SIGN_IN": "check_event_period",
        "PROPERTY": "verify_property_income",
        "TRIALS": "inspect_stage_and_cost",
        "FIGHT": "label_party_and_target",
        "SEEK": "locate_interaction",
        "SETTLEMENT": "reconcile_vitality",
        "PASS": "inspect_pass_receipts",
    }.get(scene, "inspect_" + scene.lower())


class Observer:
    """Locate demonstrated scenes, including demonstrations that start mid-route."""

    def __init__(self):
        self.source = None
        self.last = None
        self.node = None

    def observe(self, obs):
        f = obs.frame
        if f.window.game != "silverpalace" or f.origin != "REPLAY" or f.input_ready:
            raise ValueError("Expected archived Silver Palace evidence")
        if self.source is None:
            self.source = f.session_id
        if self.source != f.session_id:
            raise ValueError("Start a new observer per capture session")
        if self.last and (f.frame_id <= self.last[0] or f.captured_ns <= self.last[1]):
            raise ValueError("Duplicate or out-of-order evidence")
        node = BY_SCENE.get(obs.scene)
        stable = (node, obs.facts)
        before = self.last
        self.last = (f.frame_id, f.captured_ns, None)
        if not node or obs.detail != "L3" or obs.issues:
            return Finding(f.frame_id, None, "retain_for_review", (f.frame_id,))
        from copy import deepcopy

        self.last = (f.frame_id, f.captured_ns, deepcopy(stable))
        if not before or before[2] != stable or f.captured_ns - before[1] > 1_500_000_000:
            return Finding(f.frame_id, None, "await_second_frame", (f.frame_id,))
        self.node = node
        return Finding(f.frame_id, node, question(obs.scene, obs.facts), (before[0], f.frame_id))

    def request_label(self, advisor, frame):
        """Optional one-frame annotation. An external answer is not ground truth."""
        if (
            getattr(advisor, "bound_game", None) != "silverpalace"
            or advisor.mode != "replay"
            or frame.window.game != "silverpalace"
            or frame.origin != "REPLAY"
            or frame.input_ready
            or self.source != frame.session_id
            or not self.last
            or self.last != (frame.frame_id, frame.captured_ns, None)
        ):
            raise ValueError("Expected the current unresolved replay frame")
        return advisor.review(
            "silverpalace",
            self.node or "login",
            "unknown",
            1,
            1,
            frame,
            issues=["demo_label"],
            control={
                "allowed": ["observe", "hold"],
                "simulation_only": True,
                "targets": {"observe": list(BY_SCENE), "hold": ["UNKNOWN"]},
            },
        )
