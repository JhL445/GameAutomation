"""NTE victory stops combat even when a moving character occludes the marker."""

from apps.action_nodes import decide as evaluate
from apps.node_control import DETAIL
from apps.node_control import MENU as STANDARD
from apps.vision_triage import Decision
from visual_processing.stream import VisionRequest

game = "nte"
limit = 30
COMBAT = VisionRequest("L1", 20)
SEEK = VisionRequest("L1", 6)


def select(o):
    scene = o.scene if o else None
    if scene == "FIGHT":
        return COMBAT
    if scene in ("VICTORY", "LOOT"):
        return SEEK
    if scene in (
        "TOTAL",
        "RESERVE",
        "VIAL",
        "COIN",
        "DOVE",
        "CLOCK",
        "PAY",
        "SINGLE",
        "DOUBLE",
        "DOVE40",
        "DOVE80",
        "DROPS",
        "DETAIL",
        "DAILY_DONE",
        "PASS_DONE",
    ):
        return DETAIL
    return STANDARD


def decide(o):
    if o.scene == "VICTORY" and o.issues == ["marker_occluded"] and not o.confidence.reasons:
        return Decision("wait", "marker_occluded")
    return evaluate(o, select(o), STANDARD, DETAIL)


def ready(o):
    f = o.facts
    if o.scene in (
        "COIN",
        "DOVE",
        "CLOCK",
        "DOVE40",
        "DOVE80",
        "SINGLE",
        "DOUBLE",
        "DROPS",
    ):
        return type(f.get("energy")) is int and 0 <= f["energy"] <= 360
    if o.scene == "VICTORY":
        return bool(f.get("marker"))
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
