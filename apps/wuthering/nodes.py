"""WuWa nodes. The active team's identity and a training target have separate guards."""

from apps.node_control import (
    CONTINUOUS,
    DETAIL,
    FIGHT,
    LOAD,
    MENU,
    PERIODIC,
    RETRY,
    STOP,
    TRACK,
    VERIFY,
    WORLD,
    Profile,
    task,
    view,
)

from . import vision_policy as policy

TASKS = {
    "A1": task("当日奖励记录", completed="A7", needs_check="A2"),
    "A2": task(
        "并行启动游戏与养成规划",
        MENU,
        mode=PERIODIC,
        recovery=LOAD,
        ready="B1",
        launch_failed="A8",
    ),
    "A3": task("核对目标再取选本答复", available="A4", missing="A5", invalid="D6"),
    "A4": task("核实目标、副本和规则", specified="A6", invalid="D6"),
    "A5": task("匹配历史或本地保底", selected="A6", unavailable="D6"),
    "A6": task("冻结本轮方案", frozen="B4"),
    "A7": task("无需启动", skipped="D7"),
    "A8": task("记录启动错误", recovery=STOP, logged="D6"),
    "A9": task("退出时换目标留给下轮", deferred="D7"),
    "B1": task("活跃五档后查电台", DETAIL, recovery=VERIFY, checked="B2"),
    "B2": task(
        "核实活跃与奖励",
        all_verified="B3",
        incomplete="A3",
        repeat="B4",
        supplement="B1",
    ),
    "B3": task(
        "双帧复核目标与材料",
        DETAIL,
        recovery=VERIFY,
        saved="D7",
        target_changed="A9",
        unresolved="D6",
    ),
    "B4": task("判断声骸或素材缺口", DETAIL, echo_needed="B5", material_needed="B6"),
    "B5": task("无音区与掉落预览", DETAIL, selected="B7"),
    "B6": task("已验证的材料本", MENU, selected="B7"),
    "B7": task("核对关卡、预算和波片", DETAIL, recovery=VERIFY, authorized="team", unsafe="B8"),
    "B8": task("禁止未确认的支出", recovery=STOP, stopped="D6"),
    "team": task("核实实际出战顺序、版本和关卡", MENU, verified="C1"),
    "C1": task("查询已验证连招", matched="C2", missing="C3"),
    "C2": task("加载连招并确认起手", policy.COMBAT, mode=PERIODIC, ready="C4"),
    "C3": task("外部校准并验证", validated="C2", unavailable="C8"),
    "C4": task(
        "战斗、寻路和领取",
        policy.COMBAT,
        mode=CONTINUOUS,
        recovery=FIGHT,
        settled="C5",
        free_exit="C6",
    ),
    "C5": task(
        "核对扣费、奖励和波片",
        DETAIL,
        recovery=VERIFY,
        verified="C6",
        rechallenge="C2",
        game_managed="C7",
    ),
    "C6": task("返回活跃页并复查", MENU, recovery=VERIFY, returned="B1"),
    "C7": task("声骸由游戏管理", recorded="C6"),
    "C8": task("缺少已验证连招，暂停挑战", recovery=STOP, stopped="D6"),
    "D1": task("暂停输入并检查状态", MENU, paused="D2"),
    "D2": task(
        "本地复核与 Terra 裁决",
        DETAIL,
        mode=PERIODIC,
        recovery=RETRY,
        recovered="D3",
        retry="D2",
        failed="D6",
    ),
    "D3": task("核对进度与未决动作", DETAIL, recovery=VERIFY, reconciled="B1", unresolved="D6"),
    "D4": task("背包满或无进展", MENU, recovery=STOP, confirmed="D5"),
    "D5": task("保留证据与反馈", recovery=STOP, stopped="D6"),
    "D6": task("停止并写日志", recovery=STOP, logged="D8"),
    "D7": task("正常结束", finished="D9"),
    "D8": task("异常退出", recovery=STOP, exited="D9"),
    "D9": task("归档目标、奖励和异常", recovery=STOP),
}

VIEWS = {
    "A2.entry": view("登录入口", MENU, "A2.monthly A2.world", recovery=LOAD),
    "A2.monthly": view("检查月相观测卡", MENU, "A2.gift A2.world", recovery=VERIFY),
    "A2.gift": view("日赠结果", MENU, "A2.world", recovery=VERIFY),
    "A2.world": view(
        "入场后大世界",
        MENU,
        "A2.monthly B1.guide B1.daily A6.target B1.events B1.pass",
        recovery=WORLD,
    ),
    "A6.target": view(
        "培养目标和材料", DETAIL, "B1.daily B5.tacet B6.domain C6.world B1.guide A2.world"
    ),
    "B1.guide": view("指南分类", MENU, "B1.daily A6.target B5.tacet B6.domain"),
    "B1.daily": view(
        "活跃行迹",
        DETAIL,
        "A6.target B1.guide B1.pass B1.events A2.world B6.domain",
        recovery=VERIFY,
    ),
    "B1.pass": view("电台任务", MENU, "A2.world B1.events B1.daily", recovery=VERIFY),
    "B1.events": view("活动与当期签到复核", DETAIL, "A2.world B1.pass B1.daily", recovery=VERIFY),
    "B5.tacet": view("无音区名称与同排入口", DETAIL, "team.party B1.guide B1.daily"),
    "B6.domain": view("材料本关卡页", MENU, "team.party A6.target B1.daily"),
    "team.party": view("出战编队", MENU, "C2.ready C2.start"),
    "C2.ready": view(
        "场内准备和接近起点",
        policy.SEEK,
        "C2.start C4.fight",
        mode=PERIODIC,
        recovery=TRACK,
    ),
    "C2.start": view(
        "挑战提示与起手位血量",
        policy.COMBAT,
        "C4.fight C4.echo C4.seek C4.interact C4.leave",
        recovery=TRACK,
    ),
    "C4.fight": view(
        "计时器和出战位有效",
        policy.COMBAT,
        "C4.echo C4.seek C4.interact C4.leave",
        mode=CONTINUOUS,
        recovery=FIGHT,
    ),
    "C4.leave": view("低血或倒下，退出副本", DETAIL, "C4.revive", recovery=VERIFY),
    "C4.revive": view("中枢恢复并逐位验满血", DETAIL, "B1.guide A6.target", recovery=VERIFY),
    "C4.echo": view(
        "战斗声骸形态",
        policy.COMBAT,
        "C4.fight C4.seek C4.interact",
        mode=CONTINUOUS,
        recovery=FIGHT,
    ),
    "C4.seek": view(
        "通关且有宝箱方向",
        policy.SEEK,
        "C4.interact C6.free",
        mode=CONTINUOUS,
        recovery=TRACK,
    ),
    "C4.interact": view("通关且有领取提示", MENU, "C4.cost C4.seek C6.free", recovery=VERIFY),
    "C4.cost": view("波片与单倍双倍费用", DETAIL, "C5.result", recovery=VERIFY),
    "C5.result": view(
        "结算奖励页",
        DETAIL,
        "C2.ready C2.start C6.world B1.guide B1.daily A6.target",
        recovery=VERIFY,
    ),
    "C6.free": view("免费挑战离场提示", MENU, "C6.world B1.guide B1.daily", recovery=VERIFY),
    "C6.world": view("挑战后返回大世界", MENU, "B1.guide B1.daily A6.target B1.pass"),
}

SIMPLE = {
    "ENTRY": "A2.entry",
    "MONTHLY_CARD": "A2.monthly",
    "MONTHLY_RECEIVED": "A2.gift",
    "TRAINING_TARGET": "A6.target",
    "DAILY": "B1.daily",
    "GUIDE": "B1.guide",
    "PASS": "B1.pass",
    "EVENTS": "B1.events",
    "DOMAIN": "B6.domain",
    "READY": "C2.ready",
    "START": "C2.start",
    "ECHO": "C4.echo",
    "REVIVE_PROMPT": "C4.leave",
    "SETTLED": "C5.result",
    "LEAVE_FREE": "C6.free",
}


def valid_marker(xy):
    return (
        isinstance(xy, (list, tuple))
        and len(xy) == 2
        and all(
            type(value) in (int, float) and 0 <= value < bound
            for value, bound in zip(xy, (1920, 1080))
        )
    )


def classify(obs, f, prior):
    scene = obs.scene
    if scene == "WORLD":
        if prior in ("C4.leave", "C4.revive"):
            return "C4.revive"
        return "C6.world" if prior in {"C5.result", "C6.free", "C6.world"} else "A2.world"
    if scene == "TEAM":
        party = f.get("party")
        if party and len(party) == 3 and len(set(party)) == 3 and all(party):
            return "team.party"
    if scene == "FIGHT" and type(f.get("active_slot")) is int and f["active_slot"] in (1, 2, 3):
        return "C4.fight"
    if scene == "CLEAR":
        if f.get("interaction_prompt") is True:
            return "C4.interact"
        markers = [o for o in obs.objects if o.get("type") == "reward_chest_marker"]
        if (
            f.get("interaction_prompt") is False
            and len(markers) == 1
            and valid_marker(markers[0].get("center_client"))
        ):
            return "C4.seek"
    if scene == "REWARD_CONFIRM":
        balance = f.get("waveplate") or {}
        options = f.get("reward_options") or []
        if (
            type(balance.get("current")) is int
            and balance.get("maximum") == 240
            and 0 <= balance["current"] <= 240
            and isinstance(options, (list, tuple))
            and len(options) == 2
            and all(
                isinstance(o, dict)
                and type(o.get("multiplier")) is int
                and type(o.get("cost")) is int
                for o in options
            )
            and {(o.get("multiplier"), o.get("cost")) for o in options}
            in ({(1, 40), (2, 80)}, {(1, 60), (2, 120)})
        ):
            return "C4.cost"
    return SIMPLE.get(scene)


def watch(obs, d, prior):
    if (
        prior == "C2.start"
        and obs.scene == "UNKNOWN"
        and d.kind == "review"
        and obs.confidence.candidates.get("transition_hint") == "combat_clock"
        and obs.confidence.reasons == ["unrecognized_layout"]
        and obs.issues == ["scene_unresolved"]
    ):
        return "C4.fight"
    if (
        obs.scene == "DAILY"
        and obs.confidence.scene == "high"
        and not obs.confidence.reasons
        and d.reason in {"daily_body_pending", "activity_unreadable"}
        and set(obs.issues) <= {"daily_body_pending", "activity_unreadable", "unknown:activity"}
    ):
        return "B1.daily"
    return None


PROFILE = Profile(policy, TASKS, VIEWS, classify, watch)
