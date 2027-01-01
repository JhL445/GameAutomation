# 原神

[凯瑟琳与探索派遣](../../docs/Genshin-Control-Flow.md#expedition) · [战斗索敌](../../docs/Target-Tracking.md) · [古树接近](../../docs/Genshin-Tree-Steps.md) · [本批圣遗物](../../docs/Equipment-Screening.md)

[本地每日与回放入口](../../docs/Field-Daily.md) · [决策循环](../field_routine.py)

7.3.0 可单独刷新[培养档案](../../docs/Growth-Monitor.md#原神培养计划)。默认核实培养计划首位，按 **武器 > 天赋 > 圣遗物** 选本。前两项均要求对应秘境材料不足且当日确认开放，条件不满足便顺延。只读探针只记录建议，不消耗树脂或标记每日完成。

[受监督每日](live_daily.py)已在冬隙 IV 分段实测三次通关、三次普通树脂双倍领取、凯瑟琳合领和纪行。LA 按阵容和槽序选连招，秘境入口和结算单独核对。委托发奖对白需要额外推进时按[已提交委托恢复](commission.py)核对旧回执。尚未验证无中断通跑，活动签到未确认，圣遗物筛选只给建议。

[路线与战斗](agent.py) · [策略](strategy.py) · [秘境识别](../../visual_processing/games/genshin.py) · [培养页](../../visual_processing/games/training.py)

![原神任务流程](../../docs/Genshin-Control-Flow.png)

[逐步说明和验收范围](../../docs/Genshin-Control-Flow.md) · [SVG](../../docs/Genshin-Control-Flow.svg) · [源图](../../docs/Genshin-Control-Flow.drawio) · [配队与策略](../../docs/Teams.md#genshin) · [离线示例](../../docs/Examples.md#日常与连招) · [开发记录与下一步](../../docs/Development.md#genshin)
