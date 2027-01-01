"""NTE victory stops combat even when a moving character occludes the marker."""

from apps.action_nodes import decide as evaluate
from apps.node_control import DETAIL
from apps.node_control import MENU as STANDARD
from apps.vision_triage import Decision, realtime_retry
from visual_processing.stream import VisionRequest
from apps.tracking import motion

game = "nte"
limit = 30
COMBAT = VisionRequest("L1", 20)
SEEK = motion(game)


def select(o):
    scene = o.scene if o else None
    if scene == "FIGHT":
        return COMBAT
    if scene == "VICTORY":
        return SEEK
    return DETAIL


def decide(o):
    if (
        o.scene == "VICTORY"
        and (
            o.issues == ["marker_occluded"]
            or (
                not o.issues
                and not o.facts.get("marker")
                and (not o.requested or "marker" in o.requested)
            )
        )
        and not o.confidence.reasons
    ):
        if o.detail != "L3":
            return realtime_retry(o, "marker_occluded", SEEK, DETAIL)
        return Decision("wait", "marker_occluded")
    return evaluate(o, select(o), STANDARD, DETAIL)


def search_pair(a, b):
    """A stable victory banner permits a camera sweep, even with no direction."""
    return all(
        o.scene == "VICTORY"
        and o.detail == "L3"
        and o.confidence.scene == "high"
        and not o.confidence.reasons
        and o.issues == ["marker_occluded"]
        and not o.facts.get("marker")
        for o in (a, b)
    )


def ready(o):
    f = o.facts
    if o.scene in (
        "COIN",
        "DOVE",
        "CLOCK",
        "GALLERY",
        "DOVE40",
        "DOVE80",
        "SINGLE",
        "DOUBLE",
        "DROPS",
        "GALLERY_REWARD",
    ):
        return type(f.get("energy")) is int and 0 <= f["energy"] <= 360
    if o.scene == "VICTORY":
        return bool(f.get("marker")) or o.evidence.get("search_only") is True
    if o.scene == "DAILY_DONE":
        return f.get("activity") == 100 and f.get("boxes") == 5
    if o.scene == "PASS_DONE":
        return f.get("pass_tasks") == 4
    return True


def compatible(a, b):
    if a.scene == "VICTORY":
        x, y = (o.facts.get("marker") for o in (a, b))
        return bool(
            x and y and len(x) == len(y) == 2 and max(abs(i - j) for i, j in zip(x, y)) <= 56
        )
    if a.scene == "FIGHT":
        # A dim slot can be seen mid-swap. The combat controller independently
        # checks the requested slot on both images before continuing.
        return True
    return a.facts == b.facts


def progress(o):
    return (o.facts.get("activity"), o.facts.get("boxes"), o.facts.get("energy"))


def timeout(o):
    return 120 if o.scene in ("ENTRY", "RECONNECT", "FIGHT", "MAP") else 60
