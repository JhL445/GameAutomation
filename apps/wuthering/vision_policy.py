"""WuWa IA cadence. Only battle state and reward navigation need fast updates."""

from apps.vision_triage import Decision, partial, upgrade
from visual_processing.stream import VisionRequest

game = "wuthering"
limit = 30
STANDARD = VisionRequest("L2", 3)
COMBAT = VisionRequest("L1", 24)
SEEK = VisionRequest("L1", 10)
DETAIL = VisionRequest("L3", 2)


DAILY_PROGRESS = VisionRequest("L2", 3, ("activity",))
REWARD_COST = VisionRequest("L2", 3, ("reward_options", "waveplate"))


def _local(obs):
    q = obs.confidence
    problems = set(obs.issues)
    if not problems:
        return None
    if (
        obs.scene == "UNKNOWN"
        and set(q.reasons) <= {"unrecognized_layout"}
        and "guide_body_pending" in problems
        and all(i == "guide_body_pending" or i.startswith("unknown:") for i in problems)
    ):
        return Decision("wait", "guide_body_pending")
    if obs.scene == "TRAINING_TARGET" and problems == {"material_count_unverified"}:
        return partial(obs, "target_identity_only", ("target_name",))
    if obs.scene != "DAILY" or q.scene != "high" or q.reasons:
        return None
    if "daily_body_pending" in problems and all(
        i == "daily_body_pending" or i.startswith("unknown:") for i in problems
    ):
        return Decision("wait", "daily_body_pending")
    if problems <= {"waveplate_progress_unreadable", "defeated_unreadable"}:
        return partial(obs, "daily_activity_only", DAILY_PROGRESS.fields)
    return None


def decide(obs):
    """An irrelevant marker rejected during combat does not stop a confirmed fight."""
    q = obs.confidence
    local = _local(obs)
    if local:
        return local
    weak = [k for k, v in q.fields.items() if v == "low"]
    if q.reasons or q.scene in ("low", "unknown") or obs.issues or weak:
        reason = (q.reasons or obs.issues or weak or ["weak_scene"])[0]
        if obs.detail == "L1":
            return upgrade(obs, reason, STANDARD)
        if obs.detail == "L2":
            return upgrade(obs, reason, DETAIL)
        return Decision("review", reason)
    if obs.detail == "L1" and obs.scene in ("DAILY", "REWARD_CONFIRM"):
        return upgrade(obs, "read_counters", STANDARD)
    if (
        obs.scene == "TRAINING_TARGET"
        and obs.detail != "L3"
        and (not obs.requested or "target" in obs.requested)
    ):
        return upgrade(obs, "read_materials", DETAIL)
    return Decision("accept", "local_evidence")


def select(obs):
    if obs is None:
        return STANDARD
    if obs.scene in ("START", "FIGHT", "ECHO"):
        return COMBAT
    if obs.scene == "CLEAR":
        return SEEK
    if obs.scene in ("DAILY", "REWARD_CONFIRM", "TRAINING_TARGET"):
        return DETAIL
    return STANDARD
