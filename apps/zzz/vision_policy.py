"""The ZZZ agent owns both capture cadence and retries. No input lives here."""

from apps.vision_triage import Decision, partial, upgrade
from visual_processing.stream import VisionRequest

game = "zzz"
limit = 30
STANDARD = VisionRequest("L2", 3)
COMBAT = VisionRequest("L1", 24)
DETAIL = VisionRequest("L3", 2)

FAST = {"YIXUAN", "FUFU", "LUCIA", "DISC_CHARGED"}
DEEP = {
    "ENTRY",
    "READY",
    "DONE",
    "DAILY_FULL",
    "MATERIAL_CLEAR",
    "DISC_STAGE",
    "DISC_TEAM",
    "DISC_RESULT",
    "DISC_DETAIL",
    "DISC_CARD",
}


def select(obs):
    if obs is not None:
        if obs.scene in FAST:
            return COMBAT
        if obs.scene in DEEP:
            return DETAIL
    return STANDARD


def decide(obs):
    if obs.scene == "LOADING":
        return Decision("wait", "travel_loading")
    q = obs.confidence
    if (
        obs.detail == "L3"
        and obs.scene == "DISC_DETAIL"
        and set(obs.issues) == {"disc_attributes_unreadable"}
        and (obs.facts.get("disc") or {}).get("mark") == "new"
    ):
        d = partial(obs, "unmarked_identity_only", ("disc",))
        if d:
            return d
    if obs.scene == "DISC_RESULT" and set(obs.issues) == {"power_unreadable"}:
        d = partial(obs, "inspect_verified_drops_only", ("drops",))
        if d:
            return d
    problem = (q.reasons or obs.issues or ["weak_scene"])[0]
    if obs.scene == "UNKNOWN" or q.scene != "high" or q.reasons or obs.issues:
        if obs.detail == "L1":
            return upgrade(obs, problem, STANDARD)
        if obs.detail == "L2":
            return upgrade(obs, problem, DETAIL)
        return Decision("review", problem)
    if obs.detail < select(obs).level:
        return upgrade(obs, "read_task_fields", select(obs))
    return Decision("accept", "local_evidence")
