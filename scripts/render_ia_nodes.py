"""Render the maintained node tables from the executable game profiles."""

from pathlib import Path

from apps.node_control import STOP, Mode, profile

DOC = Path(__file__).resolve().parents[1] / "docs/IA-Nodes.md"
NAMES = {Mode.EVENT: "事件", Mode.PERIODIC: "周期", Mode.CONTINUOUS: "连续"}


def table(nodes, *, tasks):
    column = "已核实事件 → 下一节点" if tasks else "允许到达的下一个画面节点"
    yield f"| ID | {'任务' if tasks else '定位依据'} | 模式 | VP / FPS | {column} | 本地预案 |"
    yield "|---|---|---|---|---|---|"
    for name, n in nodes.items():
        rate = f"{n.request.level} / {n.request.fps}" if n.request else "无 / 0"
        edges = (
            "、".join(f"`{evt}` → {dest}" if tasks else dest for evt, dest in n.edges.items())
            or "结束"
        )
        r = n.recovery
        if not n.edges or r == STOP:
            recovery = "停止并归档" if not n.edges else r.action
        elif tasks:
            recovery = f"{r.action}，{r.limit} 次"
        else:
            recovery = f"{r.action}，{r.limit} 次 / {r.timeout} 秒"
        yield f"| {name} | {n.title} | {NAMES[n.mode]} | {rate} | {edges} | {recovery} |"


def render():
    lines = [
        "# IA 节点配置表",
        "",
        "[分层状态机总览](IA-States.md) · [回放结果与接入说明](IA-Replay.md) · [公用状态机](../apps/node_control.py) · [生成脚本](../scripts/render_ia_nodes.py)",
        "",
        "星铁、鸣潮与绝区零启动时并行规划。星铁与鸣潮首次需要挑战才取答复，后续批次复用冻结方案。绝区零先做日常，再按电量分派副本。原神核对委托与树脂，异环分别核对活跃、五档和赏令。白银之城单独核对足迹、精力、战后寻奖和结算。业务节点由上游已核实的事件驱动，画面节点根据新帧、局部特征和历史位置定位。非视觉任务不调用 VP。系统界面直接使用 L3，实时战斗和移动追踪从 L1 开始。漏检时按需升 L2，仍不明确再升 L3。复查不改变节点的常规档位。表中 FPS 是目标采样率。",
        "",
        "所有普通任务还可因阻塞进入 D4，因异常进入 D1。有未核实输入时禁止正常推进和重启。D2 最多恢复三次。子节点可停留原处，只有目标证据成立才允许跨节点切换。等待和升档不增加有效失败次数。即使识别正常，动作后进度不变或反复往返也会触发当前游戏的 Ext Agent 复核。移动追踪按寻路进展单独判断，战斗循环不计为菜单重试。未决操作只核账，不重发。",
        "",
    ]
    for game, title, diagram in (
        ("starrail", "星铁", "StarRail"),
        ("wuthering", "鸣潮", "Wuthering"),
        ("zzz", "绝区零", "ZZZ"),
        ("genshin", "原神", "Genshin"),
        ("nte", "异环", "NTE"),
        ("silverpalace", "白银之城", "SilverPalace"),
    ):
        p = profile(game)
        if game == "zzz":
            lines.extend(
                [
                    "## 绝区零",
                    "",
                    "[新版状态机与回放](ZZZ-IA-Replay.md) · [原日常状态图](ZZZ-IA-States.svg) · [节点定义](../apps/zzz/nodes.py)",
                    "",
                    "完整任务走 `A1 → routine → select`。外部方案与日常并行，清电按余额进入素材或巡防，最后刷新 F2 档案。仅日常和独立实验保留子任务入口。",
                    "",
                    "### 业务节点",
                    "",
                    *table(p.tasks, tasks=True),
                    "",
                ]
            )
            for prefix, heading in (
                ("daily", "免费日常"),
                ("material", "素材本"),
                ("disc", "驱动盘本"),
            ):
                nodes = {k: v for k, v in p.views.items() if k.startswith(prefix + ".")}
                lines.extend([f"### {heading}", "", *table(nodes, tasks=False), ""])
            continue
        lines.extend(
            [
                f"## {title}",
                "",
                f"[主状态机](hsm/{diagram}-00.svg) · [任务流程]({diagram}-Control-Flow.md) · [配置及判定条件](../apps/{game}/nodes.py)",
                "",
                "### 业务节点",
                "",
                *table(p.tasks, tasks=True),
                "",
                "### 画面节点",
                "",
                *table(p.views, tasks=False),
                "",
            ]
        )
    return "\n".join(lines)


if __name__ == "__main__":
    DOC.write_text(render(), encoding="utf8")
