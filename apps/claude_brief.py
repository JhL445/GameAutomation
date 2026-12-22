"""Project local IA evidence into one self-contained decision, never conversation history."""

from apps.terra import TARGETS

ACTIONS = {
    "observe": "重读已知场景",
    "wait": "等待进度或动画",
    "hold": "保留现场",
    "escalate": "上报",
    "retry": "安全重试",
    "recover": "返回",
    "relocate": "重新定位",
    "advance": "确认候选出口",
    "reconnect": "仅已核实断线重连",
    "scroll_guide": "下滚指南",
    "use_cavern": "改普通本",
    "restart": "仅重启自启实例",
    "abort": "仅关闭自启实例",
}


def _plan(data):
    """The executor owns equipment rules. The model chooses a calibrated stage."""
    candidate = data.get("candidate") or {}
    snapshot = data.get("snapshot") or {}
    if "strategy" in candidate and isinstance(candidate["strategy"], dict):
        strategy = candidate["strategy"]
        rules = strategy.pop("relic_rules", None)
        if isinstance(rules, dict):
            strategy["frozen_sets"] = list(rules)
        # Keep stats and slot quality, omit GUI geometry and redundant item IDs.
        build = snapshot.get("build")
        if isinstance(build, dict):
            build.pop("categories", None)
        for slot in snapshot.get("equipped") or ():
            if isinstance(slot, dict):
                slot.pop("position", None)
    if data.get("game_id") == "zzz":
        attributes = snapshot.get("attributes")
        if isinstance(attributes, dict) and isinstance(attributes.get("gear"), list):
            # The target and recommended stage are already known. Retain set
            # composition and main stats. Per-item grading runs after combat.
            gear = attributes["gear"]
            if all(isinstance(row, list) and len(row) == 4 for row in gear):
                attributes["gear"] = [row[:3] for row in gear]
    return "scene=null。按预算选一项，缺证 defer，冲突 stop。价格和装备规则已冻结。"


def _review(data):
    ctrl = data["control"]
    allowed = data["allowed"]
    targets = {k: v for k, v in (ctrl.get("targets") or {}).items() if k in allowed}
    if data["game_id"] == "starrail":
        targets.update({k: list(TARGETS[k]) for k in allowed if k in TARGETS})
    if targets:
        ctrl["targets"] = targets
    else:
        ctrl.pop("targets", None)
    if ctrl.get("state") == data["phase"]:
        ctrl.pop("state")
    if data.get("anchor") == data["phase"]:
        data.pop("anchor")
    if data.get("node"):
        data["node"] = {k: data["node"][k] for k in ("title", "local") if k in data["node"]}
    if not data["issues"]:
        data.pop("issues")
    if not ctrl.get("recent"):
        ctrl.pop("recent", None)
    data["actions"] = {k: ACTIONS[k] for k in allowed if k in ACTIONS}
    return "scene 按可见证据填英文大写场景名，给一条依据。" + (
        "若动作有 targets，场景必须匹配。" if targets else ""
    )


def project(state, game, kind):
    """Mutate only the detached, redacted copy returned by _public."""
    state.pop("objective", None)
    terms = state.pop("terms", {})
    if kind == "plan" and terms.get("体力") and "budget" in state:
        state["budget_unit"] = "挑战次数上限" if game == "starrail" else terms["体力"]
    if kind == "training":
        return "scene=TRAINING_PLAN。选组合键或 defer，不承诺次数。"
    state["game_id"] = game
    if kind == "plan":
        state.pop("anchor", None)
        return _plan(state)
    return _review(state)


def channel_rules(kind, has_image):
    if kind == "review":
        return "先且仅调用一次 current_frame(ref)，只看本次图。"
    if has_image:
        return "先读数据，仅证据不足时可调一次 current_frame(ref)。"
    return "纯数据养成，无图，禁止调用任何工具，直接作答。"
