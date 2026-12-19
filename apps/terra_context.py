"""Private, game-scoped context for external planners and recovery supervisors."""

from apps.node_control import profile

MODULES = {
    "Launcher": "整合 Launch Manager 和 State Monitor，Version Manager 检查版本",
    "Window Manager": "核对窗口身份、显示器、焦点、客户区和缩放",
    "Ext Intf": "Visual 采集原帧，Control 只执行已核验的本地指令",
    "VP": "输出场景、证据、置信度、未知与冲突，不发命令",
    "Local IA": "选择识别档位，执行状态转移与自检，核实回执并更新 Monitor",
    "Terra": "按目标规划养成，处理本地预案耗尽、状态冲突与退出决策",
}
LEVELS = {
    "L1": "快速定位与动态观察，不能证明到账或允许消耗",
    "L2": "标准界面、控件及常用计数",
    "L3": "详细文字、装备属性及疑点核实，同帧升档不算新证据",
}
GAMES = {
    "genshin": (
        "原神",
        "Genshin",
        "检查登录、月卡、世界、委托和历练点。跨版本先校准，未标定禁止消耗树脂或领取。"
        "区分领取委托与额外奖励。未核实不要重发。",
        ["docs/Field-Daily.md", "docs/L3-Menu-Three.md"],
    ),
    "nte": (
        "异环",
        "NTE",
        "首次登录网络错误可有限重试。核实签到、养成目标、材料本或纪念品本、战后方向与结算。"
        "只允许已标定的关卡。奖励和体力扣款未决不得重发。核实每日与通行证。",
        ["docs/NTE-Control-Flow.md", "docs/L3-Menu-Three.md"],
    ),
    "starrail": (
        "崩坏：星穹铁道",
        "StarRail",
        (
            "入场检查列车补给，稳定世界 5 秒可通过，地图名和延迟可缺。"
            "核实签到、实训与档位。500 且五档全领后才进勋礼，满级跳过。按实训缺口选本和助战。"
            "只标记本轮确认的五星 +0 新遗器，完美锁定，策略内其余标弃，未知暂留。"
        ),
        ["docs/StarRail-Daily.md", "docs/StarRail-Policy.md"],
    ),
    "zzz": (
        "绝区零",
        "ZZZ",
        (
            "免费日常需 400 活跃并核实四档已领，未满只做免费活动，不能用刷本补分。"
            "每日完成独立保存。只有完整任务核实电量后，按冻结的方案决定素材本或区域巡防。"
            "区分登录、月卡、街区。手册打开后若 F2_COMBAT 只切换日常页。"
            "素材需核实预设、配队、材料和电量。驱动盘只核对本轮新盘与标记。"
            "战斗中暂停输入再复核，禁止重发连招。未决扣电或标记不得再战。最后核实城募、刷新 F2 目标。"
        ),
        ["docs/ZZZ-Campaign.md", "docs/ZZZ-IA-Replay.md"],
    ),
    "wuthering": (
        "鸣潮",
        "Wuthering",
        (
            "登录等待月相观测卡。领取后只认日赠结果，未领取且连续三秒世界 HUD 才可直接进入。"
            "签到未知可记录返回。波片任务和日常重合，分开核验扣费、任务领取和五档。活跃满且五档领完后才进电台，满级跳过。"
            "声骸由游戏管理，不套用星铁遗器规则。"
        ),
        ["docs/Field-Daily.md", "docs/Wuthering-Control-Flow.md"],
    ),
}

# Map only the phases for which there is a corresponding HSM node. Unmapped
# phases retain their original names instead of silently guessing a destination.
RAIL = {
    "entry": "A2.entry",
    "world": "A2.world",
    "supply_result": "A2.supply",
    "after_supply": "A2.gift",
    "daily": "B1.daily",
    "daily_tab": "B1.daily",
    "phone": "B1.phone",
    "to_phone": "B1.world",
    "honor": "B1.honor",
    "missions": "B1.missions",
    "rewards": "B1.honor",
    "battle": "C4.auto",
    "drops": "C7.item",
    "build": "A6.plan",
    "panel": "A6.character",
    "team": "C1.team",
    "select_stage": "B6.cavern",
}


def describe(node):
    return {
        "title": node.title,
        "mode": node.mode.value,
        "level": node.request.level if node.request else None,
        "fps": node.request.fps if node.request else None,
        "edges": node.edges,
        "local": node.recovery.action,
    }


def context(game, kind, payload):
    name, prefix, goal, readings = GAMES[game]
    hsm = profile(game)
    stage = payload.get("phase", "")
    control = payload.get("control") or {}
    if kind == "plan" and game == "zzz":
        keys = ["A1", "routine", "select", "hia", "patrol", "balance", "refresh"]
    elif kind == "plan" and game in ("genshin", "nte"):
        keys = [
            "A1",
            "login",
            "world",
            "daily",
            "plan",
            "entry",
            "combat",
            "seek",
            "pay",
            "drops",
            "pass",
        ]
    elif kind == "plan":
        keys = ["A2", "A3", "A4", "A5", "A6", "B4", "B5", "B6", "B7"]
    else:
        view = RAIL.get(stage, stage) if game == "starrail" else stage
        if game == "wuthering":
            view = {
                "daily": "B1.daily",
                "pass": "B1.pass",
                "world": "A2.world",
                "login": "A2.entry",
                "signin": "B1.events",
            }.get(stage, stage)
        if game == "starrail" and control.get("checking_supply"):
            view = "A2.supply"
        keys = [view.split(".")[0], view, "D1", "D2", "D6"]
        if game == "zzz":
            keys.extend(
                ["routine", "select", "refresh"]
                if view.startswith("daily")
                else ["select", "balance", "D4"]
            )
        if view in hsm.views:
            keys.extend(hsm.views[view].edges.values())
    graph = {**hsm.tasks, **hsm.views}
    return {
        "game": name,
        "objective": goal,
        "modules": MODULES,
        "levels": LEVELS,
        "nodes": {key: describe(graph[key]) for key in keys if key in graph},
        "references": [
            "AGENTS.md",
            "docs/IA-Nodes.md",
            "docs/IA-States.md",
            f"docs/hsm/{prefix}-00.svg",
            "docs/Visual-Levels.md",
            "docs/VP-IA-Retry-OCR.md",
            "docs/Terra.md",
            f"apps/{game}/nodes.py",
            *readings,
        ],
        "tools": {
            "project": "阅读本游戏状态机、模块代码与文档",
            "web": "允许用公开游戏信息检索官方说明和社区攻略，冲突时优先官方与当前版本",
            "execution": "通过当前请求所列合法选项交本地核验执行，回放永不输入",
        },
        "limits": "不发送账号、私有日志、画面或设备信息给网页。不购买、不分解、不强化，"
        "不以攻略推断当前账号进度或授权重复提交。未知情况保留证据。",
    }
