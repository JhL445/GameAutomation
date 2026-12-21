"""The ZZZ agent owns both capture cadence and retries. No input lives here."""

from apps.node_control import DETAIL
from apps.vision_triage import Decision, partial, realtime_retry, upgrade
from visual_processing.stream import VisionRequest

game = "zzz"
limit = 30
COMBAT = VisionRequest("L1", 24)
# The generic locator and the ZZZ node definitions use STANDARD at startup.
STANDARD = DETAIL

FAST = {"YIXUAN", "FUFU", "LUCIA", "DISC_CHARGED"}


def select(obs):
    # Spend the latency budget on detailed menu evidence. Only combat
    # recognition needs the short sampling interval.
    return COMBAT if obs is not None and obs.scene in FAST else DETAIL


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
        if obs.scene in FAST or obs.scene == "UNKNOWN":
            return realtime_retry(obs, problem, COMBAT, DETAIL)
        if obs.detail in ("L1", "L2"):
            return upgrade(obs, problem, DETAIL)
        return Decision("review", problem)
    if obs.scene not in FAST and obs.detail != "L3":
        return upgrade(obs, "read_task_fields", DETAIL)
    return Decision("accept", "local_evidence")
