"""Inspect the guide and Nameless Honor without claiming, purchasing or farming."""

from dataclasses import replace

from apps.vision_trial import Move, Plan, profile_plans
from .supervision import WORLD_SECONDS

from . import vision_policy as policy

VIEW_REQUESTS = {
    "detail": "B1.daily",
    "build": "A6.plan",
    "phone": "B1.phone",
    "honor_detail": "B1.honor",
    "exit_honor": "B1.back",
}
PLANS = {
    **{
        phase: replace(plan, stable_world=WORLD_SECONDS)
        for phase, plan in profile_plans(policy).items()
    },
    "supply_result": Plan(policy.STANDARD, grace=6, timeout=24, settle=1.2),
    "after_supply": Plan(policy.STANDARD, grace=6, timeout=25, settle=3),
    "guide": Plan(policy.STANDARD),
    "build": Plan(policy.DETAIL),
    "phone": Plan(policy.STANDARD),
    "honor_tab": Plan(policy.HONOR_TAB),
    "honor_detail": Plan(policy.DETAIL, settle=0.25),
    "missions": Plan(policy.HONOR_PROGRESS),
    "exit_honor": Plan(policy.STANDARD),
}


def decide(phase, obs, decision):
    scene = obs.scene
    if decision.kind not in ("accept", "partial") or obs.detail == "L1":
        return None
    facts = decision.usable_facts(obs)
    if (
        phase == "daily"
        and scene == "DAILY_TRAINING"
        and set(policy.DAILY_PROGRESS.fields) <= facts.keys()
    ):
        return Move("inspect_tasks", "detail")
    if phase == "honor_tab" and scene == "NAMELESS_HONOR" and facts.get("tab") in ("任务", "奖励"):
        return Move("inspect_honor", "honor_detail")
    if decision.kind != "accept":
        return None
    if phase == "entry" and scene == "ENTRY":
        return Move.element(obs, "enter", "world")
    if phase in ("entry", "world") and scene == "TRAIN_SUPPLY" and facts.get("supply_days"):
        return Move.element(obs, "supply_today", "supply_result")
    if phase == "supply_result" and scene == "REWARDS":
        return Move.element(obs, "dismiss", "after_supply")
    if (
        phase in ("entry", "world", "supply_result", "after_supply")
        and scene == "WORLD"
        and (facts.get("area") or facts.get("world_hud") is True)
    ):
        return Move("open_guide", "guide", "f4")
    if phase == "guide":
        if scene == "DAILY_TRAINING":
            return Move("read_progress", "daily")
        if scene in ("BUILD_PLAN", "GUIDE_CATEGORIES", "ECHO_LIST"):
            return Move("inspect_build", "build")
    if phase == "build" and scene in ("BUILD_PLAN", "GUIDE_CATEGORIES", "ECHO_LIST"):
        return Move.element(obs, "daily_tab", "daily")
    if phase == "detail" and scene == "DAILY_TRAINING" and facts.get("tasks"):
        return Move("close_daily", "return", "escape")
    if phase == "return" and scene == "WORLD":
        return Move("open_phone", "phone", "escape")
    if phase in ("phone", "return") and scene == "PHONE":
        return Move.element(obs, "nameless_honor", "honor_tab")
    if phase == "honor_detail" and scene == "NAMELESS_HONOR" and facts.get("tab") == "奖励":
        return Move.element(obs, "missions_tab", "missions")
    if (
        phase in ("honor_detail", "missions")
        and scene == "NAMELESS_HONOR"
        and facts.get("tab") == "任务"
    ):
        return Move("close_honor", "exit_honor", "escape")
    if phase == "exit_honor" and scene in ("PHONE", "WORLD"):
        return Move("verified_exit", "complete")
    return None
