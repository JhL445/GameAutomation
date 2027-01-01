"""Genshin. A resin charge cannot authorize leaving the commission page."""

from apps.action_nodes import recovery_tasks, screens
from apps.node_control import (
    CONTINUOUS,
    DETAIL,
    EVENT,
    FIGHT,
    LOAD,
    MENU,
    PERIODIC,
    READ,
    STOP,
    TRACK,
    VERIFY,
    WORLD,
    Profile,
    task,
)

from . import vision_policy as policy

TASKS = {
    "A1": task("核对版本与实例", ready="world"),
    "world": task("世界与活动检查", MENU, mode=PERIODIC, recovery=WORLD, checked="daily"),
    "daily": task(
        "委托与历练点",
        DETAIL,
        shortfall="plan",
        claimable="reward",
        verified="pass",
        verified_at_guild="expedition",
    ),
    "reward": task("领取委托或额外奖励", DETAIL, recovery=VERIFY, changed="daily"),
    "plan": task("核对目标与预算", DETAIL, authorized="entry"),
    "entry": task("秘境与队伍", MENU, recovery=LOAD, matched="combat", down="revive"),
    "combat": task(
        "连招与通关",
        policy.COMBAT,
        mode=CONTINUOUS,
        recovery=FIGHT,
        cleared="seek",
        down="revive",
        low_hp="revive",
    ),
    "revive": task(
        "退本与神像恢复", DETAIL, recovery=VERIFY, retry="entry", exhausted="D6", unresolved="D4"
    ),
    "seek": task("定位地脉古树", policy.SEEK, mode=CONTINUOUS, recovery=TRACK, prompt="pay"),
    "pay": task(
        "普通树脂与结算",
        DETAIL,
        recovery=VERIFY,
        settled="daily",
        new_items="drops",
        repeat="entry",
        low_hp="revive",
    ),
    "drops": task(
        "本批圣遗物", DETAIL, recovery=VERIFY, checked="daily", repeat="entry", low_hp="revive"
    ),
    "expedition": task("探索派遣与再派", DETAIL, recovery=VERIFY, returned="pass"),
    "pass": task("纪行任务与奖励", DETAIL, checked="done"),
    "done": task("归档每日证据"),
    **recovery_tasks(),
}

VIEWS = screens(
    {
        "world.WORLD": (
            "世界界面",
            MENU,
            "SIGNIN MENU PAIMON BOOK DAILY DOMAINS DOOR INTERACT PASS",
            PERIODIC,
            WORLD,
        ),
        "world.SIGNIN": ("活动签到", MENU, "WORLD MENU", EVENT, READ),
        "world.MENU": ("菜单", MENU, "SIGNIN PASS WORLD DAILY", EVENT, READ),
        "daily.BOOK": ("手册", MENU, "DAILY DOMAINS WORLD", EVENT, READ),
        "daily.DAILY": (
            "委托进度与领取",
            DETAIL,
            "WORLD MENU PASS DOMAINS BOOK EXPEDITION_OPTION",
            EVENT,
            VERIFY,
        ),
        "plan.PAIMON": ("培养入口", MENU, "LIST WORLD", EVENT, READ),
        "plan.LIST": ("培养目标", DETAIL, "TALENT WORLD", EVENT, READ),
        "plan.TALENT": ("天赋建议", MENU, "LEVEL LIST", EVENT, READ),
        "plan.LEVEL": ("材料缺口", DETAIL, "TALENT WORLD", EVENT, READ),
        "entry.DOMAINS": (
            "秘境列表",
            MENU,
            "GUIDE_ACTIVE MAP DAILY WORLD",
            EVENT,
            READ,
        ),
        "entry.GUIDE_ACTIVE": ("指引页", MENU, "DOMAINS DAILY", EVENT, READ),
        "entry.MAP": ("地图定位", MENU, "WORLD DOOR INTERACT", PERIODIC, LOAD),
        "entry.DOOR": (
            "秘境门前",
            MENU,
            "INTERACT WORLD BOOK DAILY DOMAINS",
            PERIODIC,
            TRACK,
        ),
        "entry.INTERACT": ("进门提示", MENU, "LEVELS WORLD DAILY DOMAINS", EVENT, LOAD),
        "entry.LEVELS": ("核对难度", MENU, "TEAM WORLD", EVENT, READ),
        "entry.TEAM": ("核对编队", MENU, "LEY INSIDE LEVELS", EVENT, LOAD),
        "entry.LEY": ("地脉异常提示", MENU, "INSIDE START", EVENT, READ),
        "entry.INSIDE": ("靠近启动机关", MENU, "START EXIT", PERIODIC, TRACK),
        "entry.START": ("开战提示与阵容", MENU, "FIGHT CLEAR", EVENT, READ),
        "combat.FIGHT": ("战斗与槽位", policy.COMBAT, "CLEAR SEEK", CONTINUOUS, FIGHT),
        "combat.CLEAR": ("通关提示", policy.SEEK, "SEEK TREE", PERIODIC, TRACK),
        "seek.SEEK": ("寻找树干", policy.SEEK, "TREE CLEAR", CONTINUOUS, TRACK),
        "seek.TREE": ("古树交互提示", DETAIL, "RESIN", EVENT, VERIFY),
        "pay.RESIN": ("支付页余额", DETAIL, "LOOT", EVENT, VERIFY),
        "pay.LOOT": (
            "掉落页待对账",
            DETAIL,
            "ARTIFACT WORLD DOOR INTERACT",
            EVENT,
            VERIFY,
        ),
        "drops.ARTIFACT": ("圣遗物详情", DETAIL, "LOOT WORLD", EVENT, VERIFY),
        "expedition.EXPEDITION_OPTION": (
            "凯瑟琳派遣选项",
            DETAIL,
            "EXPEDITION_MAP WORLD",
            EVENT,
            READ,
        ),
        "expedition.EXPEDITION_MAP": (
            "派遣页核对可领取",
            DETAIL,
            "EXPEDITION_AGAIN WORLD",
            EVENT,
            VERIFY,
        ),
        "expedition.EXPEDITION_AGAIN": (
            "领取回执与再派",
            DETAIL,
            "EXPEDITION_MAP WORLD",
            EVENT,
            VERIFY,
        ),
        "pass.PASS": ("纪行", DETAIL, "WORLD MENU", EVENT, VERIFY),
        "D4.ABORT": ("挑战中断", MENU, "", EVENT, STOP),
        "D4.EXIT": ("退出确认", MENU, "", EVENT, STOP),
    }
)

BY_SCENE = {key.split(".")[1]: key for key in VIEWS}


def classify(o, facts, prior):
    if o.scene == "FIGHT" and (
        type(facts.get("active_slot")) is not int or not 1 <= facts["active_slot"] <= 4
    ):
        return None
    if o.scene == "TREE" and facts.get("interaction_prompt") is not True:
        return None
    return BY_SCENE.get(o.scene)


PROFILE = Profile(policy, TASKS, VIEWS, classify, lambda *_: None)
