"""NTE. Check login, rewards, paid batches and pass tasks independently."""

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
    Recovery,
    task,
)

from . import vision_policy as policy

NETWORK = Recovery("登录中连续重连满 60 秒才评估重启", 3, 2, 120, 60)
MARKER = Recovery("停走等遮挡消失，再核对方向", 3, 0.6, 8, 3)
TASKS = {
    "A1": task("核对版本与实例", ready="login"),
    "login": task("入场与月卡", MENU, mode=PERIODIC, recovery=LOAD, stable="world", reconnect="D1"),
    "world": task("世界与活动检查", MENU, checked="daily"),
    "daily": task("每日进度与领取", MENU, shortfall="plan", claimable="boxes", verified="pass"),
    "plan": task("目标与关卡", DETAIL, selected="entry"),
    "entry": task("关卡与普通体力", DETAIL, shortfall="supply", authorized="combat"),
    "supply": task("备用或道具", DETAIL, recovery=VERIFY, reconciled="entry"),
    "combat": task(
        "战斗与重锁",
        policy.COMBAT,
        mode=CONTINUOUS,
        recovery=FIGHT,
        cleared="seek",
        returned_to_book="entry",
    ),
    "seek": task("纪念品定位", policy.SEEK, mode=CONTINUOUS, recovery=MARKER, prompt="pay"),
    "pay": task(
        "倍率与实际扣费",
        DETAIL,
        recovery=VERIFY,
        new_items="drops",
        settled="daily",
        next_batch="entry",
    ),
    "drops": task(
        "复核本批新卡带",
        DETAIL,
        recovery=VERIFY,
        checked="daily",
        next_batch="entry",
        low_health="heal",
    ),
    "heal": task("电话亭恢复全队", DETAIL, recovery=LOAD, restored="entry", daily_only="daily"),
    "boxes": task("积分与五档", MENU, recovery=VERIFY, changed="daily"),
    "pass": task("赏令任务核验", DETAIL, checked="done"),
    "done": task("归档每日证据"),
    **recovery_tasks(restart=True),
}
VIEWS = screens(
    {
        "login.ENTRY": ("登录界面", MENU, "MONTHLY WORLD DOOR", PERIODIC, LOAD),
        "login.MONTHLY": ("月卡", MENU, "MONTHLY_RECEIPT WORLD", EVENT, VERIFY),
        "login.MONTHLY_RECEIPT": ("月卡到账", MENU, "WORLD DOOR", EVENT, VERIFY),
        "world.WORLD": (
            "世界界面",
            MENU,
            "PHONE INDEX PASS LEVEL_REWARDS CITY_POINTS BOXES TASKS_EARNED LOGIN_TASK DAILY20 DAILY_DONE DOOR",
            PERIODIC,
            WORLD,
        ),
        "world.PHONE": (
            "手机",
            MENU,
            "GIFTS_DONE EVENT_UNKNOWN WORLD DOOR TYCOON BOND",
            EVENT,
            READ,
        ),
        "world.TYCOON": ("都市大亨", DETAIL, "PHONE CAFE", EVENT, READ),
        "world.CAFE": ("一咖舍", DETAIL, "TYCOON CAFE GIFT_RECEIPT INCOME PHONE", EVENT, READ),
        "world.INCOME": ("营收报告", DETAIL, "INCOME_PAID", EVENT, VERIFY),
        "world.INCOME_PAID": ("方斯到账", DETAIL, "CAFE", EVENT, VERIFY),
        "world.ROSTER": ("羁遇角色", DETAIL, "BOND ROSTER PHONE PRESENTS", EVENT, READ),
        "world.PRESENTS": ("偏好礼物", DETAIL, "PRESENTS BOND PHONE WORLD", EVENT, READ),
        "world.BOND": ("羁遇", DETAIL, "PHONE ROSTER PRESENTS WORLD", EVENT, READ),
        "world.GIFTS_DONE": ("签到已领", MENU, "PHONE", EVENT, READ),
        "world.EVENT_UNKNOWN": ("活动待确认", MENU, "PHONE GIFT_RECEIPT GIFTS_DONE", EVENT, READ),
        "world.GIFT_RECEIPT": (
            "签到领取回执",
            MENU,
            "EVENT_UNKNOWN GIFTS_DONE CAFE",
            EVENT,
            VERIFY,
        ),
        "daily.PASS": (
            "赏令入口",
            MENU,
            "TASKS_READY TASKS_OPEN TASKS_RETURN TASKS_FINAL PASS_DONE",
            EVENT,
            READ,
        ),
        "daily.TASKS_READY": ("初始任务可领取", MENU, "TASKS_OPEN", EVENT, VERIFY),
        "daily.TASKS_OPEN": (
            "每日任务入口",
            MENU,
            "LOGIN_TASK DAILY20 TASKS_EARNED",
            EVENT,
            READ,
        ),
        "daily.LOGIN_TASK": (
            "登录积分",
            MENU,
            "DAILY20 TARGET TOTAL UNKNOWN_TARGET",
            EVENT,
            VERIFY,
        ),
        "daily.DAILY20": (
            "活跃缺口",
            MENU,
            "MATERIALS TARGET TOTAL UNKNOWN_TARGET",
            EVENT,
            READ,
        ),
        "daily.TASKS_RETURN": (
            "返回检查任务",
            MENU,
            "TASKS_EARNED BOXES DAILY_DONE",
            EVENT,
            READ,
        ),
        "boxes.TASKS_EARNED": (
            "领取任务积分",
            MENU,
            "BOXES TARGET TOTAL UNKNOWN_TARGET",
            EVENT,
            VERIFY,
        ),
        "boxes.BOXES": ("五档可领取", MENU, "PRIZES DAILY_DONE", EVENT, VERIFY),
        "boxes.PRIZES": ("奖励动画", MENU, "DAILY_DONE", PERIODIC, VERIFY),
        "daily.DAILY_DONE": (
            "满活跃与五档已领",
            DETAIL,
            "TASKS_FINAL PASS_DONE TARGET TOTAL UNKNOWN_TARGET WORLD DOOR",
            EVENT,
            VERIFY,
        ),
        "pass.PASS_RECEIPT": ("赏令回执", DETAIL, "PASS_DONE PASS", EVENT, VERIFY),
        "pass.TASKS_FINAL": ("领取赏令任务", MENU, "PASS_DONE PASS_RECEIPT", EVENT, VERIFY),
        "pass.LEVEL_REWARDS": (
            "免费等级奖励",
            DETAIL,
            "PASS_RECEIPT PASS TASKS_FINAL PASS_DONE",
            EVENT,
            VERIFY,
        ),
        "pass.PASS_DONE": ("赏令已核实", DETAIL, "WORLD DOOR PASS LEVEL_REWARDS", EVENT, VERIFY),
        "daily.CITY_POINTS": (
            "城市任务积分",
            DETAIL,
            "BOXES DAILY_DONE CITY_POINTS DAILY20 LOGIN_TASK UNKNOWN_TARGET TARGET TOTAL",
            EVENT,
            VERIFY,
        ),
        "plan.INDEX": (
            "指南首页",
            MENU,
            "TARGET TOTAL UNKNOWN_TARGET DAILY_DONE",
            EVENT,
            READ,
        ),
        "plan.TARGET": ("培养目标", MENU, "TOTAL", EVENT, READ),
        "plan.TOTAL": ("材料需求", DETAIL, "OLIVE TAPE WORLD DOOR", EVENT, READ),
        "plan.UNKNOWN_TARGET": ("目标待核", MENU, "WORLD DOOR TAPE RECOMMENDED", EVENT, READ),
        "plan.OLIVE": ("材料来源", MENU, "DOVE", EVENT, LOAD),
        "plan.RECOMMENDED": ("目标空幕", DETAIL, "UNKNOWN_TARGET GALLERY MAP", EVENT, READ),
        "plan.TAPE": ("卡带来源", MENU, "CLOCK", EVENT, LOAD),
        "plan.MATERIALS": ("资源列表", MENU, "MAP", EVENT, READ),
        "entry.GALLERY": ("雕塑展馆", DETAIL, "FIGHT VIAL RESERVE FREE_ENTRY", EVENT, LOAD),
        "entry.FREE_ENTRY": ("练习免领奖进入", DETAIL, "FIGHT", EVENT, LOAD),
        "entry.MAP": ("传送", MENU, "ARRIVED DOOR", PERIODIC, LOAD),
        "entry.ARRIVED": ("靠近入口", MENU, "DOOR", PERIODIC, TRACK),
        "entry.DOOR": (
            "交互入口",
            MENU,
            "BOOK COIN PASS LEVEL_REWARDS PHONE INDEX BOXES CITY_POINTS LOGIN_TASK DAILY20 DAILY_DONE WORLD",
            EVENT,
            READ,
        ),
        "entry.BOOK": ("副本列表", MENU, "COIN", EVENT, READ),
        **{
            "entry." + scene: (title, DETAIL, "RESERVE VIAL FIGHT", EVENT, LOAD)
            for scene, title in [
                ("COIN", "资源关卡"),
                ("DOVE", "材料关卡"),
                ("CLOCK", "卡带关卡"),
            ]
        },
        "supply.RESERVE": (
            "备用体力",
            DETAIL,
            "VIAL RESTORED COIN DOVE CLOCK GALLERY",
            EVENT,
            VERIFY,
        ),
        "supply.VIAL": (
            "体力道具",
            DETAIL,
            "RESERVE RESTORED COIN DOVE CLOCK GALLERY",
            EVENT,
            VERIFY,
        ),
        "supply.RESTORED": ("补充待对账", MENU, "COIN DOVE CLOCK GALLERY", EVENT, VERIFY),
        "combat.FIGHT": (
            "切人、索敌与战斗",
            policy.COMBAT,
            "VICTORY LOOT",
            CONTINUOUS,
            FIGHT,
        ),
        "seek.VICTORY": ("通关与方向标", policy.SEEK, "LOOT", CONTINUOUS, MARKER),
        "seek.LOOT": ("纪念品交互", DETAIL, "PAY", EVENT, VERIFY),
        "seek.FREE_EXIT": ("练习确认退出", DETAIL, "WORLD DOOR", EVENT, LOAD),
        "pay.PAY": (
            "核对领取倍率",
            DETAIL,
            "SINGLE DOUBLE DOVE40 DOVE80 DROPS GALLERY_REWARD",
            EVENT,
            VERIFY,
        ),
        **{
            "pay." + scene: (title, DETAIL, "FIGHT WORLD DOOR", EVENT, VERIFY)
            for scene, title in [
                ("SINGLE", "资源单倍"),
                ("DOUBLE", "资源双倍"),
                ("DOVE40", "材料单倍"),
                ("DOVE80", "材料双倍"),
            ]
        },
        "pay.GALLERY_REWARD": ("展馆道具到账", DETAIL, "DETAIL FIGHT WORLD DOOR", EVENT, VERIFY),
        "pay.DROPS": ("卡带结算", DETAIL, "DETAIL FIGHT WORLD DOOR", EVENT, VERIFY),
        "drops.DETAIL": ("卡带与标记", DETAIL, "DROPS GALLERY_REWARD", EVENT, VERIFY),
        "D1.RECONNECT": (
            "网络重连",
            MENU,
            "ENTRY MONTHLY WORLD DOOR",
            PERIODIC,
            NETWORK,
        ),
        "D4.FULL": ("背包已满", MENU, "", EVENT, STOP),
    }
)
BY_SCENE = {key.split(".")[1]: key for key in VIEWS}


def classify(o, facts, prior):
    if o.scene == "LOOT" and facts.get("interaction_prompt") is not True:
        return None
    return BY_SCENE.get(o.scene)


def watch(o, d, prior):
    if (
        o.scene == "VICTORY"
        and d.reason == "marker_occluded"
        and o.confidence.scene == "high"
        and not o.confidence.reasons
    ):
        return "seek.VICTORY"


PROFILE = Profile(policy, TASKS, VIEWS, classify, watch)
