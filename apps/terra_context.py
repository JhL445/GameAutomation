"""Build a fresh, game-specific brief for each planning or recovery request."""

import json
from pathlib import Path

from apps.node_control import profile

GAMES = ("starrail", "wuthering", "zzz", "genshin", "nte")
# Draft profiles can describe recorded frames without joining the live daily roster.
DRAFT_GAMES = ("silverpalace",)
CONTEXT_GAMES = GAMES + DRAFT_GAMES


def supports_request(game, mode, kind):
    return game in GAMES or (
        game in DRAFT_GAMES and mode in ("live", "replay") and kind == "review"
    )


# CLI responders cannot open repository files. Keep the priority order from
# the handbook in the existing compact limits field, without adding actions.
PRIORITIES = {
    "plan": "收到请求即按本轮预算和候选选本，筛选不超出方案。无需等待每日完成。取舍时优先完成每日并核实领奖。新目标留待下轮。",
    "review": "先核未决，再恢复每日。取舍时优先完成每日并核实领奖。进度在增长就等，维护按服务器时区核时。优先可逆操作，用新帧核实。"
    "非关键疑点留记，不阻塞已核账的流程。无安全选项时保留或上报缺口。",
}
MODULES = {
    "Launcher": "整合启动、版本检查与 Monitor 快照",
    "Window Manager": "核对身份、焦点、显示器和客户区",
    "Ext Intf": "Visual 采集游戏画面，Control 仅执行本地已核验指令",
    "VP": "提供场景、字段、置信度和冲突证据",
    "Local IA": "选择识别等级，执行转移与重试，用新帧核实回执，更新 Monitor",
    "Ext Agent": "按当前目标规划养成，处理本地预案耗尽、冲突和退出裁决",
}
LEVELS = {
    "L1": "快速定位与战斗观察，不能证明到账或允许消耗",
    "L2": "实时战斗和移动追踪的局部复查，仍不确定再升 L3，定位恢复回 L1",
    "L3": "所有系统界面默认使用，核实文字、计数与装备，同帧升档不算新证据",
}


def describe(node):
    return {
        "title": node.title,
        "mode": node.mode.value,
        "level": node.request.level if node.request else None,
        "fps": node.request.fps if node.request else None,
        "edges": dict(node.edges),
        "local": node.recovery.action,
    }


def load_profile(game):
    """The caller cannot choose a path or share mutable state between requests."""
    if game not in CONTEXT_GAMES:
        raise ValueError("unsupported context game")
    path = Path(__file__).parent / game / "ext_context.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    if config["game"] != game:
        raise ValueError("wrong game context")
    return config


def resolve_view(config, graph, phase):
    # Some substeps (e.g. B1.echo.quantity) only exist in the action ledger.
    # Preserve their exact ID, anchoring them to an explicitly mapped view.
    if phase in graph:
        return phase
    aliases = config["aliases"]
    for key in sorted(aliases, key=len, reverse=True):
        if phase == key or phase.startswith(key + "."):
            return aliases[key]
    return None


def context(game, kind, payload):
    if kind not in ("plan", "review"):
        raise ValueError("invalid context kind")
    config = load_profile(game)
    hsm = profile(game)
    graph = {**hsm.tasks, **hsm.views}
    control = payload.get("control") or {}
    for scope in (payload, payload.get("identity") or {}, control):
        if scope.get("game", game) != game:
            raise ValueError("mixed games in external request")
    phase = payload.get("phase") or control.get("state") or ""
    if not isinstance(phase, str):
        raise ValueError("invalid context phase")
    if kind == "plan":
        view = None
        keys = config["planning_nodes"]
        guidance = config["plan"]
    else:
        view = resolve_view(config, graph, phase)
        if game == "starrail" and (phase == "echo_list" or control.get("weekly_search")):
            view = "B5.weekly"
        if game == "starrail" and control.get("checking_supply"):
            view = "A2.supply"
        if game == "starrail" and control.get("observed") in (
            "NETWORK_ERROR",
            "LOGIN_NETWORK_ERROR",
        ):
            view = "D1.network"
        keys = ["D1", "D2", "D4", "D6"]
        if view:
            keys = [view.split(".")[0], view, *graph[view].edges.values(), *keys]
        # Use the most specific matching rule (e.g. inventory vs daily).
        rules = config["recovery"]
        key = max(
            (k for k in rules if any(n == k or n.startswith(k + ".") for n in (phase, view or ""))),
            key=len,
            default=None,
        )
        guidance = rules.get(key, "按当前画面和本次许可判断。节点不明确时保留现场，禁止猜测成功。")
        if payload.get("local") == "network" and game != "starrail":
            guidance = config["network"] + " " + guidance
    return {
        "schema": "ext-context/v1",
        "game_id": game,
        "game": config["name"],
        "kind": kind,
        "phase": phase,
        "anchor": view,
        "objective": config["objective"],
        "terms": config["terms"],
        "guidance": guidance,
        "modules": MODULES.copy(),
        "levels": LEVELS.copy(),
        "nodes": {k: describe(graph[k]) for k in dict.fromkeys(keys) if k in graph},
        "references": [
            f"skills/{game}/SKILL.md",
            f"apps/{game}/ext_context.json",
            f"apps/{game}/nodes.py",
            f"docs/hsm/{config['diagram']}-00.svg",
            *config["references"],
            "AGENTS.md",
            "docs/Ext-Agent-Handbook.md",
            "docs/IA-Nodes.md",
            "docs/IA-States.md",
            "docs/Visual-Levels.md",
            "docs/IA-Recovery.md",
            "docs/Terra.md",
        ],
        "tools": {
            "project": "阅读本游戏状态机、模块代码与文档",
            "web": "仅查询公开游戏机制，优先官方与当前版本，注明依据",
            "execution": "只提交本请求允许的选项，执行与核验归本地。回放永不输入。",
        },
        "limits": (
            "仅复核白银每日异常并选择恢复分支，LA 重验后执行，禁止直接付款或凭空认定到账。"
            if game in DRAFT_GAMES and control.get("scope") == "sp_daily_review_v1"
            else "仅本次零消耗练习。只能选择给定分支。禁止交互领奖。"
            if game in DRAFT_GAMES and control.get("scope") == "sp_practice_v1"
            else "仅离线示范标注。不能操作、消费或确认到账。"
            if game in DRAFT_GAMES
            else "游戏现场只认本请求证据。账号、画面与私有信息不得外发。禁止购买、分解或强化。"
            "未决领取、标记、扣费或道具使用不得重发。节点图不授予操作权限。"
            + PRIORITIES[kind]
            + (
                "异环首要目标是流畅完成每日，核实五箱和赏令后由执行器退出游戏。"
                if game == "nte"
                else ""
            )
        ),
    }


def preflight(game):
    """Validate one game's live vocabulary, graph and evidence references before launch."""
    config = load_profile(game)
    plan = context(game, "plan", {})
    phase = "entry" if game == "starrail" else "login"
    entry = context(game, "review", {"phase": phase})
    hsm = profile(game)
    graph = set(hsm.tasks) | set(hsm.views)
    if (
        not plan["objective"]
        or not plan["guidance"]
        or not plan["terms"].get("体力")
        or not config["planning_nodes"]
        or set(config["planning_nodes"]) - plan["nodes"].keys()
        or not entry["anchor"]
        or set(config["aliases"].values()) - graph
        or not config["recovery"]
        or not all(
            (Path(__file__).resolve().parents[1] / name).is_file() for name in plan["references"]
        )
    ):
        raise ValueError(f"{game} 的独立上下文不完整，请检查术语、节点及关联文件")
    return dict(game=game, entry=entry["anchor"], terms=plan["terms"], objective=plan["objective"])


def main():
    """Preview a brief without a profile, live mailbox, game or external model."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", choices=CONTEXT_GAMES)
    parser.add_argument("--phase", help="review one phase, omit for the planning brief")
    args = parser.parse_args()
    brief = context(args.game, "review" if args.phase else "plan", {"phase": args.phase})
    print(json.dumps(brief, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
