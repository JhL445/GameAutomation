# 绝区零

[开发状态](../../docs/Development.md#zzz) · [任务控制](../../docs/Local-Control.md) · [画面状态机](../../docs/IA-States.md#绝区零) · [节点配置](nodes.py) · [读图策略](vision_policy.py)

非战斗每日与需要电量的战斗分开调用。模拟器在已校准的预设页开始。

[每日任务](daily.py) · [动作决策](agent.py) · [实战模拟](simulator.py) · [区域巡防](patrol.py) · [养成建议](strategy.py)

新版联测见[独立实验入口](live_v2.py)、[只读菜单采样](menu_probe.py)和[回放及验收范围](../../docs/ZZZ-IA-Replay.md)。日常默认不消耗电量，正式 Launcher 仍使用原有执行器。

![绝区零任务流程](../../docs/ZZZ-Control-Flow.png)

[逐步说明和验收范围](../../docs/ZZZ-Control-Flow.md) · [SVG](../../docs/ZZZ-Control-Flow.svg) · [源图](../../docs/ZZZ-Control-Flow.drawio) · [配队与策略](../../docs/Teams.md#zzz) · [离线体验](../../docs/Examples.md)
