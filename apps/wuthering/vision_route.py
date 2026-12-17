"""Read the daily counters and current training target. No payment or combat."""

from apps.vision_trial import Move, Plan, profile_plans
from visual_processing.stream import VisionRequest

from . import vision_policy as policy

VIEW_REQUESTS = {
    "detail": "B1.daily",
    "training": "A6.target",
    "return": "A2.world",
    "monthly_result": "A2.gift",
    "after_monthly": "A2.world",
}
PLANS = {
    **profile_plans(policy),
    "monthly_result": Plan(policy.STANDARD, grace=6, timeout=22, settle=1.3),
    "after_monthly": Plan(policy.STANDARD, grace=6, timeout=22, settle=3),
    "guide": Plan(VisionRequest("L2", 3, ("scene", "elements")), grace=4, timeout=20),
    "training": Plan(policy.STANDARD, grace=4, timeout=20),
    "exit_training": Plan(VisionRequest("L2", 3, ("scene",))),
}


def decide(phase, obs, decision):
    # A partial read can finish the identity check only. Re-read the scene
    # independently and confirm it twice before navigating away.
    if (
        phase == "training"
        and obs.scene == "TRAINING_TARGET"
        and obs.detail == "L3"
        and decision.kind == "partial"
        and decision.usable_facts(obs).get("target_name")
    ):
        return Move("defer_materials", "exit_training")
    if decision.kind != "accept" or obs.detail == "L1":
        return None
    scene = obs.scene
    if phase == "entry" and scene == "ENTRY":
        return Move.element(obs, "enter", "world")
    if phase in ("entry", "world") and scene == "MONTHLY_CARD":
        return Move.element(obs, "monthly_card", "monthly_result")
    if phase == "monthly_result" and scene == "MONTHLY_RECEIVED":
        return Move.element(obs, "monthly_received", "after_monthly")
    if phase in ("entry", "world", "after_monthly") and scene == "WORLD":
        return Move("open_guide", "guide", "field_guide")
    if phase == "guide":
        if scene == "DAILY":
            return Move("read_progress", "daily")
        if scene in ("GUIDE", "TRAINING_TARGET"):
            return Move.element(obs, "daily_tab", "daily")
    if phase == "daily" and scene == "DAILY" and type(obs.facts.get("activity")) is int:
        return Move("inspect_tasks", "detail")
    if phase == "detail" and scene == "DAILY" and type(obs.facts.get("activity")) is int:
        return Move.element(obs, "training_tab", "training")
    if scene == "TRAINING_TARGET" and (
        phase == "exit_training"
        or (phase == "training" and obs.detail == "L3" and obs.facts.get("target"))
    ):
        return Move("close_training", "return", "escape")
    if phase == "return" and scene == "WORLD":
        return Move("verified_exit", "complete")
    return None
