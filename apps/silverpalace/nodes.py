"""Evidence-gated offline daily workflow. No game inputs."""

from apps.action_nodes import recovery_tasks, screens
from apps.node_control import (
    CONTINUOUS,
    DETAIL,
    EVENT,
    FIGHT,
    LOAD,
    READ,
    STOP,
    TRACK,
    VERIFY,
    Profile,
    task,
)

from . import vision_policy as policy

TASKS = {
    "A1": task("归档回放", recorded="login"),
    "login": task("入场与弹窗", DETAIL, recovery=LOAD, hud="world"),
    "world": task("大世界与入口", DETAIL, open="daily", extras="extras"),
    "extras": task("签到与信箱", DETAIL, checked="daily", defer="daily"),
    "daily": task("城中漫游与足迹", DETAIL, gap="plan", available="rewards", verified="pass"),
    "plan": task("核对目标与缺口", DETAIL, property="property", farm="entry", unknown="D4"),
    "property": task("房产证券", DETAIL, checked="daily"),
    "entry": task("历练与精力", DETAIL, verified="combat"),
    "combat": task(
        "队伍、索敌与连招",
        policy.COMBAT,
        mode=CONTINUOUS,
        recovery=FIGHT,
        clear="seek",
        result="settle",
    ),
    "seek": task(
        "定位发光点与领取提示",
        policy.TRACKING,
        mode=CONTINUOUS,
        recovery=TRACK,
        prompt="settle",
        reacquired="settle",
    ),
    "settle": task(
        "结算与资源变化",
        DETAIL,
        recovery=VERIFY,
        receipt="daily",
        repeat_verified="entry",
    ),
    "rewards": task("足迹与逐档领取", DETAIL, recovery=VERIFY, receipt="daily", defer="daily"),
    "pass": task("侦探行令", DETAIL, checked="end"),
    "end": task("行令回执核验", recovery=STOP),
    **recovery_tasks(),
}
VIEWS = screens(
    {
        "login.LOGIN": ("登录与加载", DETAIL, "MONTHLY WORLD", EVENT, LOAD),
        "login.MONTHLY": ("月卡展示", DETAIL, "MONTHLY_REWARD WORLD", EVENT, LOAD),
        "login.MONTHLY_REWARD": ("月卡回执", DETAIL, "WORLD", EVENT, LOAD),
        "extras.EVENTS": ("浏览活动", DETAIL, "SIGN_IN WORLD DAILY", EVENT, READ),
        "property.ASSIST": ("协助报告", DETAIL, "DISPATCHED PROPERTY", EVENT, VERIFY),
        "property.DISPATCHED": ("已派出", DETAIL, "PROPERTY WORLD", EVENT, VERIFY),
        "entry.MAP": ("传送入口", DETAIL, "WORLD ENTRANCE", EVENT, LOAD),
        "entry.ENTRANCE": ("发光入口", policy.TRACKING, "STAGE", CONTINUOUS, TRACK),
        "entry.STAGE": ("难度确认", DETAIL, "FIGHT", EVENT, VERIFY),
        "seek.PICKUP": ("领取奖励提示", policy.TRACKING, "PAY", CONTINUOUS, TRACK),
        "settle.PAY": ("精力倍率确认", DETAIL, "SETTLEMENT", EVENT, VERIFY),
        "pass.PASS_REWARDS": ("行录奖励", DETAIL, "RECEIPT", EVENT, VERIFY),
        "pass.RECEIPT": ("获得回执", DETAIL, "PASS_REWARDS WORLD", EVENT, VERIFY),
        "world.WORLD": ("大世界 HUD", DETAIL, "EVENTS SIGN_IN MAIL DAILY", EVENT, READ),
        "extras.SIGN_IN": ("登录活动", DETAIL, "MAIL WORLD DAILY", EVENT, READ),
        "extras.MAIL": ("信箱", DETAIL, "WORLD DAILY", EVENT, READ),
        "daily.DAILY": ("城中漫游", DETAIL, "PROPERTY TRIALS PASS WORLD", EVENT, READ),
        "property.PROPERTY": ("房产证券", DETAIL, "ASSIST WORLD DAILY", EVENT, READ),
        "entry.TRIALS": ("历练", DETAIL, "MAP STAGE FIGHT WORLD", EVENT, READ),
        "combat.FIGHT": ("战斗", policy.COMBAT, "SEEK SETTLEMENT", CONTINUOUS, FIGHT),
        "seek.SEEK": (
            "场内交互",
            policy.TRACKING,
            "PICKUP PAY SETTLEMENT",
            CONTINUOUS,
            TRACK,
        ),
        "settle.SETTLEMENT": ("战后结算", DETAIL, "WORLD DAILY TRIALS", EVENT, VERIFY),
        "pass.PASS": ("行录纪事", DETAIL, "PASS_REWARDS WORLD", EVENT, READ),
    }
)
BY_SCENE = {name.split(".")[1]: name for name in VIEWS}


def classify(obs, facts, prior):
    return BY_SCENE.get(obs.scene) if not obs.issues else None


def watch(obs, decision, prior):
    # Daily owns the offline edges. Never convert observations into live transitions.
    return None


PROFILE = Profile(policy, TASKS, VIEWS, classify, watch)
