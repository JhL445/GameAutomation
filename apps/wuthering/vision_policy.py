"""WuWa IA cadence. Only battle state and reward navigation need fast updates."""

from apps.node_control import DETAIL
from apps.vision_triage import Decision, partial, realtime_retry, upgrade
from visual_processing.stream import VisionRequest
from apps.tracking import motion

game = "wuthering"
limit = 30
STANDARD = DETAIL
COMBAT = VisionRequest("L1", 24)
SEEK = motion(game)


DAILY_PROGRESS = VisionRequest("L3", 2, ("activity",))
REWARD_COST = VisionRequest("L3", 2, ("reward_options", "waveplate"))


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
    fast = select(obs)
    if (
        obs.scene == "CLEAR"
        and fast == SEEK
        and not obs.objects
        and not (q.reasons or obs.issues)
        and (not obs.requested or "objects" in obs.requested)
    ):
        return realtime_retry(obs, "marker_unobserved", SEEK, DETAIL)
    if q.reasons or q.scene in ("low", "unknown") or obs.issues or weak:
        reason = (q.reasons or obs.issues or weak or ["weak_scene"])[0]
        if fast.level == "L1" or obs.scene == "UNKNOWN":
            return realtime_retry(obs, reason, fast if fast.level == "L1" else SEEK, DETAIL)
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
    if obs.detail < fast.level:
        return upgrade(obs, "verify_page", DETAIL)
    return Decision("accept", "local_evidence")


def select(obs):
    if obs is None:
        return STANDARD
    if obs.scene in ("START", "FIGHT", "ECHO"):
        return COMBAT
    if obs.scene == "READY" or (
        obs.scene == "CLEAR" and obs.facts.get("interaction_prompt") is False
    ):
        return SEEK
    if obs.scene in ("DAILY", "REWARD_CONFIRM", "TRAINING_TARGET"):
        return DETAIL
    return STANDARD
