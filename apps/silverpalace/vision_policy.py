"""Replay cadence. No live input authority."""

from apps.node_control import DETAIL
from apps.vision_triage import Decision, upgrade
from visual_processing.stream import VisionRequest

game = "silverpalace"
STANDARD = DETAIL
limit = 24
COMBAT = VisionRequest("L1", 24)
TRACKING = VisionRequest("L1", 18)


def select(obs):
    if obs.scene == "FIGHT":
        return COMBAT
    if obs.scene in {"SEEK", "PICKUP", "ENTRANCE"}:
        return TRACKING
    return DETAIL


def decide(obs):
    if obs.frame.origin == "REPLAY" and not obs.issues and select(obs) != DETAIL:
        return Decision("accept", "replay_hud")
    if obs.detail != "L3":
        return upgrade(obs, "collect_menu_evidence", DETAIL)
    return Decision("wait", "unknown_frame") if obs.issues else Decision("accept", "replay_menu")
