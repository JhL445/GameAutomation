"""Star Rail task outcomes and observable substates. IDs match StarRail-Control-Flow.drawio."""

from dataclasses import replace

from apps.node_control import (
    DETAIL,
    LOAD,
    MENU,
    PERIODIC,
    RETRY,
    STOP,
    VERIFY,
    WAIT,
    WORLD,
    Profile,
    task,
    view,
)

from . import vision_policy as policy
from .supervision import SUPPLY_TIMEOUT

TASKS = {
    "A1": task("同账号当日完成证据", completed="A7", needs_check="A2"),
    "A2": task(
        "并行启动游戏与养成规划",
        WAIT,
        mode=PERIODIC,
        recovery=LOAD,
        ready="B1",
        launch_failed="A8",
    ),
    "A3": task("首次选本时取本轮答复", available="A4", missing="A5", invalid="D6"),
    "A4": task("核实目标、副本和规则", specified="A6", invalid="D6"),
    "A5": task("匹配历史或本地保底", selected="A6", unavailable="D6"),
    "A6": task("冻结本轮方案", frozen="B4"),
    "A7": task("无需启动", skipped="D7"),
    "A8": task("记录启动错误", recovery=STOP, logged="D6"),
    "A9": task("新目标仅供下轮", deferred="D7"),
    "B1": task("实训五档后查勋礼", DETAIL, recovery=VERIFY, checked="B2"),
    "B2": task("核实领奖与实训缺口", all_verified="B3", incomplete="A3", repeat="B4"),
    "B3": task(
        "核实目标、面板和六件装备",
        DETAIL,
        recovery=VERIFY,
        saved="D7",
        target_changed="A9",
        unresolved="D6",
    ),
    "B4": task("周一且确认剩余次数", MENU, monday_available="B5", ordinary="B6"),
    "B5": task("目标周本或已确认无需材料的首行", DETAIL, selected="B7"),
    "B6": task("按策略选普通副本", DETAIL, selected="B7"),
    "B7": task(
        "核对副本、次数、总价及来源",
        DETAIL,
        recovery=VERIFY,
        authorized="C1",
        unsafe="B8",
    ),
    "B8": task("禁止未核实的消耗", recovery=STOP, stopped="D6"),
    "C1": task("核对好友与互换标记", DETAIL, direct_swap="C2", fallback_verified="C3"),
    "C2": task("同名好友互换", DETAIL, recovery=VERIFY, swapped="C4"),
    "C3": task("复核末位空缺及首位好友", DETAIL, recovery=VERIFY, replaced="C4"),
    "C4": task(
        "确认支援和开战，等待自动战斗",
        WAIT,
        mode=PERIODIC,
        recovery=WORLD,
        result_visible="C5",
    ),
    "C5": task(
        "核实扣费与掉落范围",
        DETAIL,
        recovery=VERIFY,
        check_items="C7",
        weekly_again="C4",
        verified="C6",
    ),
    "C6": task("返回并按结算次数扣预算", MENU, recovery=VERIFY, returned="B1"),
    "C7": task("逐件核对标记，未知保留", DETAIL, recovery=VERIFY, item_checked="C5"),
    "D1": task(
        "状态自检与外部复核",
        MENU,
        network_verified="D2",
        restart="D2",
        recovered="D3",
        unresolved="D6",
    ),
    "D2": task(
        "本轮自启实例至多重启三次",
        WAIT,
        mode=PERIODIC,
        recovery=RETRY,
        recovered="D3",
        retry="D2",
        failed="D6",
    ),
    "D3": task("重新核对进度和预算", DETAIL, recovery=VERIFY, reconciled="B1", unresolved="D6"),
    "D4": task("背包满", MENU, recovery=STOP, confirmed="D5"),
    "D5": task("提醒清理并停止消耗", recovery=STOP, stopped="D6"),
    "D6": task("记录异常", recovery=STOP, logged="D8"),
    "D7": task("正常结束", finished="D9"),
    "D8": task("异常退出", recovery=STOP, exited="D9"),
    "D9": task("归档策略和结果", recovery=STOP),
}

VIEWS = {
    "A2.entry": view("登录入口", MENU, "A2.supply A2.world", recovery=LOAD),
    "A2.supply": view(
        "检查列车补给", MENU, "A2.gift A2.world", recovery=replace(VERIFY, timeout=SUPPLY_TIMEOUT)
    ),
    "A2.gift": view("登录补给结果", MENU, "A2.world", recovery=VERIFY),
    "A2.world": view(
        "入场后的大世界",
        MENU,
        "A2.supply B1.daily B1.events A6.plan B1.phone B1.guide",
        recovery=WORLD,
    ),
    "A6.plan": view(
        "培养计划",
        DETAIL,
        "A6.character B1.daily B6.cavern B7.stage B5.weekly B1.guide",
    ),
    "A6.character": view("角色面板", DETAIL, "A6.equipped A6.plan B1.daily"),
    "A6.equipped": view("已装备遗器", DETAIL, "A6.character"),
    "B1.guide": view("指南分类", MENU, "B1.daily A6.plan B5.weekly B6.cavern"),
    "B1.events": view("签到与活动", MENU, "A2.world B1.daily B1.phone A6.plan B1.gift"),
    "B1.daily": view(
        "实训与档位",
        DETAIL,
        "B1.world B1.phone B1.gift A6.plan B7.stage B1.guide",
        recovery=VERIFY,
    ),
    "B1.gift": view("领取结果", MENU, "B1.daily B1.honor B1.missions B1.events", recovery=VERIFY),
    "B1.world": view("实训后返回世界", MENU, "B1.phone A6.plan B1.daily"),
    "B1.phone": view("手机菜单", MENU, "B1.honor B1.missions B1.events A6.plan B1.daily A2.world"),
    "B1.honor": view("勋礼奖励页", DETAIL, "B1.missions B1.gift B1.back B1.world", recovery=VERIFY),
    "B1.missions": view("勋礼任务页", DETAIL, "B1.honor B1.gift B1.back B1.world", recovery=VERIFY),
    "B1.back": view("勋礼后返回手机", MENU, "A6.plan B1.daily B1.guide B1.events A2.world"),
    "B5.weekly": view("历战余响列表", DETAIL, "B7.stage A6.plan"),
    "B6.cavern": view("普通本列表", DETAIL, "B7.stage A6.plan"),
    "B7.stage": view("关卡和次数", DETAIL, "C1.team C1.support B7.refill", recovery=VERIFY),
    "B7.refill": view("体力来源核对", DETAIL, "B7.stage", recovery=VERIFY),
    "C1.team": view("尚未替换的完整编队", DETAIL, "C1.support"),
    "C1.support": view("好友列表", DETAIL, "C2.swap C3.vacant"),
    "C2.swap": view("确认同名互换", DETAIL, "C4.team", recovery=VERIFY),
    "C3.vacant": view("空出末位", DETAIL, "C3.replace", recovery=VERIFY),
    "C3.replace": view("核实替补好友", DETAIL, "C4.team", recovery=VERIFY),
    "C4.team": view("支援已就位", DETAIL, "C4.auto C5.result", recovery=VERIFY),
    "C4.auto": view("自动战斗", WAIT, "C5.result", mode=PERIODIC, recovery=WORLD),
    "C5.result": view(
        "结算与掉落数量", DETAIL, "C7.item C5.marked C6.leave C4.auto", recovery=VERIFY
    ),
    "C7.item": view("本次遗器标记复核", DETAIL, "C5.marked", recovery=VERIFY),
    "C5.marked": view("退出遗器详情后的结算页", DETAIL, "C7.item C6.leave", recovery=VERIFY),
    "C6.leave": view("结算后关卡页", MENU, "C6.world B1.daily", recovery=VERIFY),
    "C6.world": view("副本后返回世界", MENU, "A6.plan B1.daily B1.guide B1.phone"),
    "D1.network": view("网络错误", MENU, "A2.entry A2.world", recovery=RETRY),
    "D4.full": view("遗器背包已满", MENU, "", recovery=STOP),
}

SIMPLE = {
    "ENTRY": "A2.entry",
    "TRAIN_SUPPLY": "A2.supply",
    "BUILD_PLAN": "A6.plan",
    "CHARACTER": "A6.character",
    "EQUIPPED_RELIC": "A6.equipped",
    "GUIDE_CATEGORIES": "B1.guide",
    "DAILY_TRAINING": "B1.daily",
    "ECHO_LIST": "B5.weekly",
    "CAVERN_LIST": "B6.cavern",
    "RELIC": "C7.item",
    "BATTLE": "C4.auto",
    "RELIC_BAG_FULL": "D4.full",
    "NETWORK_ERROR": "D1.network",
    "LOGIN_NETWORK_ERROR": "D1.network",
    "TRAVEL_LOG": "B1.events",
}


def classify(obs, f, prior):
    scene = obs.scene
    if scene == "WORLD":
        if prior in {"B1.daily", "B1.world", "B1.honor", "B1.missions"}:
            return "B1.world"
        if prior in {"C6.leave", "C6.world"}:
            return "C6.world"
        return "A2.world"
    if scene == "PHONE":
        return "B1.back" if prior in {"B1.honor", "B1.missions", "B1.back"} else "B1.phone"
    if scene == "REWARDS":
        return "A2.gift" if prior in {"A2.supply", "A2.gift"} else "B1.gift"
    if scene == "NAMELESS_HONOR":
        return {"任务": "B1.missions", "奖励": "B1.honor"}.get(f.get("tab"))
    if scene == "STAGE":
        return "C6.leave" if prior in {"C5.marked", "C5.result", "C6.leave"} else "B7.stage"
    if scene == "BATTLE_RESULT":
        return "C5.marked" if prior in {"C7.item", "C5.marked"} else "C5.result"
    if scene in ("TEAM", "SUPPORT"):
        members = f.get("members") or []
        if len(members) != 4:
            return None
        if (
            scene == "SUPPORT"
            and f.get("empty_slot") == 4
            and members[-1] is None
            and all(members[:3])
            and len(set(members[:3])) == 3
        ):
            return "C3.vacant"
        if not all(members) or len(set(members)) != 4:
            return None
        if f.get("support") is False:
            return "C1.team" if scene == "TEAM" else "C1.support"
        slot = f.get("support_slot")
        if (
            f.get("support") is True
            and type(slot) is int
            and 1 <= slot <= 4
            and f.get("support_name") == members[slot - 1]
        ):
            if scene == "TEAM":
                return "C4.team"
            return "C3.replace" if prior in {"C3.vacant", "C3.replace"} else "C2.swap"
        return None
    return SIMPLE.get(scene)


def watch(obs, d, prior):
    # A HUD hint can schedule a passive poll only. It is not evidence of victory.
    if (
        obs.scene == "UNKNOWN"
        and d.kind == "wait"
        and d.reason == "battle_hud"
        and obs.facts.get("transition_hint") == "battle_hud"
        and set(obs.confidence.reasons) <= {"unrecognized_layout"}
    ):
        return "C4.auto"
    if obs.confidence.scene != "high" or obs.confidence.reasons or d.kind != "wait":
        return None
    if (
        obs.scene == "NAMELESS_HONOR"
        and d.reason == "honor_level_animation"
        and prior in {"B1.honor", "B1.missions"}
    ):
        return prior
    if obs.scene == "DAILY_TRAINING" and d.reason == "milestone_animation" and prior == "B1.daily":
        return prior
    return None


PROFILE = Profile(policy, TASKS, VIEWS, classify, watch)
