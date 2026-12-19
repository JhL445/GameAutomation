"""Full ZZZ task and bounded child workflows share a visual node vocabulary."""

import itertools

from apps.node_control import (
    CONTINUOUS,
    LOAD,
    PERIODIC,
    READ,
    RETRY,
    STOP,
    VERIFY,
    WORLD,
    Profile,
    Recovery,
    task,
    view,
)
from visual_processing.games.zzz import POINTS
from visual_processing.levels.zzz import ROLES

from . import vision_policy as policy
from .vision_policy import COMBAT, DETAIL, STANDARD

# Names are stable IDs exposed by the existing v1 detector. Only the IA owns edges.
DAILY = {
    "ENTRY": "登录入口",
    "READY": "进入游戏",
    "MONTHLY": "月卡提示",
    "WORLD": "世界与日常入口",
    "DAILY_START": "初始活跃",
    "CAFE_COUNTER": "咖啡店柜台",
    "CAFE_DIALOG": "咖啡店对话",
    "CAFE_CHOICES": "咖啡选项",
    "COFFEE_REWARD": "电量奖励",
    "DAILY_200": "200 活跃",
    "BOX_COUNTER": "盲盒柜台",
    "FREE_BOX": "免费次数",
    "BOX_REVEAL": "开盒",
    "BOX_HALF": "翻卡",
    "BOX_REWARD": "盲盒奖励",
    "CARD": "卡片详情",
    "SOLD": "售罄",
    "DAILY_300": "300 活跃",
    "STORE_COUNTER": "录像店柜台",
    "STORE_DIALOG": "录像店对话",
    "STORE_CHOICES": "营业选项",
    "STORE_YESTERDAY": "昨日经营报告",
    "STORE_EMPTY": "待选宣传员",
    "PROMOTER": "确认宣传员",
    "NEED_TAPES": "待选录像带",
    "TAPES": "推荐录像带",
    "READY_STORE": "准备开店",
    "CONFIRM_STORE": "确认开店",
    "OPENED": "营业结果",
    "DAILY_FULL": "400 活跃待领取",
    "DAILY_REWARD": "领取结果",
    "DONE": "400 且四档已领",
}
ROUTES = (
    "ENTRY READY WORLD",
    "READY MONTHLY WORLD",
    "WORLD DAILY_START CAFE_COUNTER CAFE_DIALOG CAFE_CHOICES COFFEE_REWARD WORLD",
    "WORLD DAILY_200 BOX_COUNTER FREE_BOX BOX_REVEAL BOX_HALF BOX_REWARD CARD SOLD WORLD",
    "WORLD DAILY_300 STORE_COUNTER STORE_DIALOG STORE_CHOICES STORE_YESTERDAY STORE_EMPTY PROMOTER NEED_TAPES TAPES READY_STORE CONFIRM_STORE OPENED WORLD",
    "WORLD DAILY_FULL DAILY_REWARD DONE",
    "WORLD DONE",
)


def daily_nodes():
    edges = {k: [] for k in DAILY}
    for route in ROUTES:
        states = route.split()
        for a, b in itertools.pairwise(states):
            edges[a].append("daily." + b)
    # F2 may show a different tab. Preserve all the normal daily destinations.
    nodes = {
        "daily.F2_COMBAT": view("手册作战页转日常", STANDARD, " ".join(edges["WORLD"])),
        "daily.F2_TARGETS": view("手册目标页转日常", STANDARD, " ".join(edges["WORLD"])),
    }
    edges["WORLD"].extend(("daily.F2_COMBAT", "daily.F2_TARGETS", "daily.MONTHLY"))
    # The reward animation may end between observations. DONE still requires
    # two fresh frames with all four checks and 400 points.
    edges["DAILY_FULL"].append("daily.DONE")
    # Shared screen. A route must also be explicitly selected by the planner.
    edges["DONE"].append("disc.training")
    for scene, title in DAILY.items():
        recovery = READ
        if scene in {"ENTRY", "READY"}:
            recovery = LOAD
        elif scene in {"DAILY_START", "DAILY_200", "DAILY_300"}:
            # Travel can spend seconds on a black screen before the loading
            # banner appears. Genuine loading waits, without moving the deadline.
            recovery = Recovery("等待传送和柜台交互提示", 3, 3, 60, 15)
        elif scene in {
            "CAFE_CHOICES",
            "BOX_REVEAL",
            "BOX_HALF",
            "CONFIRM_STORE",
            "DAILY_FULL",
        }:
            # The coffee preparation movie alone can outlast the old 6 s
            # retry window. Do not authorize a skip, click or a second claim.
            recovery = Recovery("等演出结束，只复查后继", 3, 3, 50, 25)
        elif scene == "WORLD":
            recovery = WORLD
        elif scene.endswith("_REWARD") or scene in {
            "MONTHLY",
        }:
            recovery = VERIFY
        nodes["daily." + scene] = view(
            title,
            DETAIL if scene in policy.DEEP else STANDARD,
            " ".join(edges[scene]),
            recovery=recovery,
        )
    return nodes


# Let the finishing animation and a fresh stage load settle. This does not
# permit another command while the screen is unresolved.
SETTLE = Recovery("暂停连招，等待结算动画", 3, 0.7, 10, 5)
REENTER = Recovery("只观察下一场入场或离开关卡", 3, 1.2, 50, 18)
MATERIAL = {
    "material.preset": view(
        "素材本预设与电量条件",
        STANDARD,
        "material.team material.power",
        recovery=VERIFY,
    ),
    "material.team": view(
        "实际三人顺序与出战条件",
        STANDARD,
        "material.fight material.power",
        recovery=LOAD,
    ),
    "material.fight": view(
        "出战位与终结技", COMBAT, "material.result", mode=CONTINUOUS, recovery=SETTLE
    ),
    "material.result": view(
        "结算与材料数量", DETAIL, "material.preset material.power", recovery=VERIFY
    ),
    "material.power": view(
        "电量不足或待核实", STANDARD, "material.preset material.team", recovery=VERIFY
    ),
}
DISC = {
    "disc.training": view("特训页与备用入口", STANDARD, "disc.list disc.transfer disc.stage"),
    "disc.list": view(
        "同一行的目标关卡、单价与前往按钮",
        STANDARD,
        "disc.transfer disc.stage",
        recovery=LOAD,
    ),
    "disc.transfer": view("目标关卡传送确认", STANDARD, "disc.stage", recovery=LOAD),
    "disc.stage": view("关卡与电量", DETAIL, "disc.team", recovery=VERIFY),
    "disc.team": view("巡防编队与电量", DETAIL, "disc.opening", recovery=LOAD),
    "disc.opening": view("三人上场与起手", COMBAT, "disc.result", mode=PERIODIC, recovery=VERIFY),
    "disc.result": view(
        "电量、结算及本场掉落",
        DETAIL,
        "disc.detail disc.opening disc.stage disc.card",
        recovery=REENTER,
    ),
    "disc.detail": view("新盘、词条与标记", DETAIL, "disc.marked disc.result", recovery=VERIFY),
    "disc.marked": view("同一件盘的标记回读", DETAIL, "disc.result", recovery=VERIFY),
    "disc.card": view("已获得心意卡", DETAIL, "disc.stage", recovery=VERIFY),
}

TASKS = {
    "A1": task(
        "完整任务入口，或独立调用子状态机",
        full="routine",
        daily="daily",
        materials="material",
        patrol="disc",
    ),
    "routine": task(
        "启动并行规划，日常四档复核", STANDARD, daily_verified="select", recovery=VERIFY
    ),
    "select": task(
        "冻结养成方案，核对电量",
        DETAIL,
        material="hia",
        disc="patrol",
        insufficient="refresh",
        deferred="refresh",
    ),
    "hia": task("实战模拟，核对素材与电量", STANDARD, settled="balance", recovery=VERIFY),
    "patrol": task(
        "区域巡防，核对新盘与电量",
        STANDARD,
        settled="balance",
        deferred="refresh",
        recovery=VERIFY,
    ),
    "balance": task("核算剩余预算", material="hia", finished="refresh"),
    "refresh": task("训练页复查目标与状态", DETAIL, saved="A7", preserved="A7", recovery=VERIFY),
    "daily": task("核对活跃与四档奖励", STANDARD, verified="A7", recovery=VERIFY),
    "material": task("已授权的单场素材本", STANDARD, verified="A7", recovery=VERIFY),
    "disc": task("已授权的区域巡防和新盘复核", STANDARD, verified="A7", recovery=VERIFY),
    "A7": task("当前任务已复核"),
    "D1": task("暂停输入，检查异常", STANDARD, recheck="D2", failed="D6"),
    "D2": task(
        "本地复核与 Terra 裁决",
        DETAIL,
        mode=PERIODIC,
        recovery=RETRY,
        retry="D2",
        failed="D6",
    ),
    "D4": task("保留未决操作及证据", recovery=STOP, logged="D6"),
    "D6": task("停止，等待复核"),
}
MAP = {
    "EXP_4": "material.preset",
    "YIXUAN_TEAM": "material.team",
    "CHECK_POWER": "material.power",
    "MATERIAL_CLEAR": "material.result",
    "DISC_CHARGED": "disc.opening",
    **{
        "DISC_" + name.upper(): "disc." + name
        for name in ("training", "list", "transfer", "stage", "team", "result", "card")
    },
}


def classify(obs, facts, prior):
    scene = obs.scene
    if scene in {"STORE_COUNTER", "CAFE_COUNTER", "BOX_COUNTER"} and prior in {
        None,
        "daily.READY",
        "daily.MONTHLY",
        "daily.WORLD",
    }:
        return "daily.WORLD"
    # The same HUD is visible when leaving a shop. It should only be
    # interpreted as the world after the corresponding receipt.
    if (prior, scene) in {
        ("daily.COFFEE_REWARD", "CAFE_COUNTER"),
        ("daily.SOLD", "BOX_COUNTER"),
        ("daily.OPENED", "STORE_COUNTER"),
    }:
        return "daily.WORLD"
    # A fading cost label also triggers CHECK_POWER. Do not abandon an
    # already confirmed lineup during the transition to battle.
    if scene == "CHECK_POWER" and prior == "material.team":
        return None
    if scene == "F2_COMBAT" and prior in {"daily.WORLD", "daily.F2_COMBAT"}:
        return "daily.F2_COMBAT"
    if scene == "F2_TARGETS" and prior in {"daily.WORLD", "daily.F2_TARGETS"}:
        return "daily.F2_TARGETS"
    if scene in DAILY:
        if scene in POINTS and (
            facts.get("engagement") != POINTS[scene]
            or facts.get("rewards_claimed") is not (scene == "DONE")
        ):
            return None
        return "daily." + scene
    if scene in policy.FAST and scene != "DISC_CHARGED":
        slot = facts.get("active_slot")
        return (
            "material.fight"
            if type(slot) is int and 1 <= slot <= len(ROLES) and ROLES[slot - 1] == scene
            else None
        )
    if scene == "DISC_DETAIL":
        mark = (facts.get("disc") or {}).get("mark")
        if mark in ("discard", "lock"):
            return "disc.marked"
        return "disc.detail" if mark == "new" else None
    return MAP.get(scene)


def watch(obs, decision, recent):
    # Readable page, unreadable values. May retain location but never authorize.
    if obs.confidence.scene != "high" or obs.confidence.reasons:
        return None
    if set(obs.issues) <= {
        "power_unreadable",
        "disc_attributes_unreadable",
        "material_count_unreadable",
    }:
        return classify(obs, obs.facts, recent)
    return None


PROFILE = Profile(policy, TASKS, {**daily_nodes(), **MATERIAL, **DISC}, classify, watch)
