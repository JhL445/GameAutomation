"""Star Rail IA cadence for the continuous VP adapter."""

import re

from apps.vision_triage import Decision, partial, upgrade
from visual_processing.stream import VisionRequest

game = "starrail"
limit = 4
STANDARD = VisionRequest("L2", 3)
DETAIL = VisionRequest("L3", 2)
WAIT = VisionRequest("L1", 2)
RECHECK = VisionRequest("L2", 4)


# Narrow requests are read-only. Claim checks still use the corresponding detail view.
DAILY_PROGRESS = VisionRequest("L2", 3, ("activity", "milestones_claimable", "milestones_claimed"))
HONOR_TAB = VisionRequest("L2", 3, ("tab",))
HONOR_PROGRESS = VisionRequest("L3", 2, ("level", "tab", "weekly_xp", "xp"))
_CARD_TEXT = re.compile(
    r"tasks[.]\d+[.](?:title_truncated|(?:title|progress|reward_activity|status_text)_unreadable)"
)


def _local(obs):
    """A stalled overlay requires a new frame. A missing caption limits the result."""
    problems = set(obs.issues)
    if not problems or obs.confidence.reasons or obs.confidence.scene != "high":
        return None
    if (
        obs.scene == "LOADING"
        and problems & {"loading_overlay", "cards_not_visible"}
        and all(
            i in {"loading_overlay", "cards_not_visible"} or i.startswith("unknown:")
            for i in problems
        )
    ):
        return Decision("wait", "loading_overlay")
    if obs.scene == "NAMELESS_HONOR":
        if "honor_level_animation" in problems and all(
            i in {"honor_level_animation", "incomplete_honor"} or i.startswith("unknown:")
            for i in problems
        ):
            return Decision("wait", "honor_level_animation")
        if problems == {"incomplete_honor"}:
            return partial(obs, "honor_tab_only", HONOR_TAB.fields)
    if obs.scene == "DAILY_TRAINING":
        if problems == {"uncertain_milestone"} and obs.confidence.scores.get("milestone_flash"):
            return Decision("wait", "milestone_animation")
        if all(i == "refresh_unreadable" or _CARD_TEXT.fullmatch(i) for i in problems):
            return partial(obs, "daily_progress_only", DAILY_PROGRESS.fields)
    if obs.scene == "WORLD" and problems == {"latency_unreadable"}:
        if obs.facts.get("world_hud") is True and "area" not in obs.requested:
            return partial(obs, "world_hud_only", ("world_hud",))
        return partial(obs, "world_area_only", ("area",))
    return None


def decide(obs):
    """No equipment action follows from a fast classification."""
    q = obs.confidence
    hint = obs.facts.get("transition_hint") or q.candidates.get("transition_hint")
    if (
        obs.scene == "UNKNOWN"
        and obs.detail == "L3"
        and set(q.reasons) <= {"unrecognized_layout"}
        and all(i == "insufficient_anchors" or i.startswith("unknown:") for i in obs.issues)
        and hint
    ):
        return Decision("wait", hint)
    local = _local(obs)
    if local:
        return local
    uncertain = q.reasons or q.scene in ("low", "unknown")
    if uncertain or obs.issues:
        reason = (q.reasons or obs.issues or ["weak_scene"])[0]
        if obs.detail == "L1":
            return upgrade(obs, reason, RECHECK)
        if obs.detail == "L2":
            return upgrade(obs, reason, DETAIL)
        return Decision("review", reason)
    if obs.scene == "LOADING":
        return Decision("wait", "transition")
    if obs.scene in ("RELIC", "EQUIPPED_RELIC") and obs.detail != "L3":
        return upgrade(obs, "verify_item_context", DETAIL)
    if obs.detail == "L1" and (q.scene == "medium" or obs.scene in ("BUILD_PLAN", "CONFIRM")):
        return upgrade(obs, "verify_page", STANDARD)
    return Decision("accept", "local_evidence")


def select(obs):
    if obs is None:
        return STANDARD
    if obs.scene in (
        "RELIC",
        "CHARACTER",
        "EQUIPPED_RELIC",
        "DAILY_TRAINING",
        "BUILD_PLAN",
    ):
        return DETAIL
    if obs.scene in ("LOADING", "BATTLE"):
        return WAIT
    if obs.scene == "UNKNOWN":
        return RECHECK
    return STANDARD
