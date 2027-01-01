"""Menus are event driven. Only active combat and searching need a fast stream."""

from apps.action_nodes import decide as evaluate
from apps.node_control import DETAIL
from apps.node_control import MENU as STANDARD
from apps.vision_triage import Decision, realtime_retry
from visual_processing.stream import VisionRequest
from apps.tracking import motion

game = "genshin"
limit = 30
COMBAT = VisionRequest("L1", 24)
SEEK = motion(game)


def select(o):
    scene = o.scene if o else None
    if scene == "FIGHT":
        return COMBAT
    if scene in ("SEEK", "CLEAR"):
        return SEEK
    return DETAIL


def decide(o):
    decision = evaluate(o, select(o), STANDARD, DETAIL)
    if (
        decision.kind == "accept"
        and o.scene == "SEEK"
        and o.detail != "L3"
        and o.facts.get("tree_x") is None
        and (not o.requested or "tree_x" in o.requested)
    ):
        # At L3 a confirmed clear with no trunk still permits a bounded
        # camera scan. It never supplies a walking target.
        return realtime_retry(o, "tree_unobserved", SEEK, DETAIL)
    if decision.kind == "accept" and not o.requested:
        if o.scene == "DAILY" and type(o.facts.get("commission_rewards")) is not int:
            return Decision("review", "commission_counter_missing")
        if o.scene == "LEVELS" and not o.facts.get("difficulty"):
            return Decision("review", "difficulty_unknown")
    return decision


def ready(o):
    f = o.facts
    if o.scene == "DAILY":
        from apps.field_routine import intent

        return intent(game, dict(f, game=game, scene="daily")) in (
            "claim_commissions",
            "claim_bonus",
            "challenge",
            "finish",
        )
    if o.scene == "RESIN":
        n = f.get("resin_balance")
        return type(n) is int and 40 <= n <= 200
    if o.scene in ("TEAM", "START"):
        return bool(f.get("party"))
    if o.scene == "LEVELS":
        return f.get("difficulty") in ("I", "IV")
    return True


def compatible(a, b):
    if a.scene == "SEEK":
        x, y = (o.facts.get("tree_x") for o in (a, b))
        return (x is None and y is None) or (x is not None and y is not None and abs(x - y) <= 56)
    return a.facts == b.facts


def progress(o):
    return tuple(o.facts.get(k) for k in ("commission_rewards", "bonus_claimed", "resin_progress"))


def timeout(o):
    return 120 if o.scene in ("MAP", "TEAM", "FIGHT") else 60
