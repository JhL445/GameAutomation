---
name: nte
description: 在 GameAutomation 中开发、排查或复盘异环（NTE、Neverness to Everness）的首登重连、养成与补给、战后纪念品、卡带和每日宝箱。
---

# 异环 · 首登重连与战后纪念品

从[每日入口](../../scripts/nte_daily.py)确认本轮范围，对照[主状态机](../../docs/hsm/NTE-00.svg)、[节点定义](../../apps/nte/nodes.py)与[实机执行器](../../apps/nte/live.py)。恢复条件见[异环上下文](../../apps/nte/ext_context.json)。

## 入场与每日

- **首登**　用[VP](../../visual_processing/levels/nte.py)区分启动器更新、正常加载和网络重连。进度增长就等。仅首登连续重连满 60 秒且无未决操作时，才考虑重启本轮自启实例，最多三次。入场后断线留在当前节点等自然恢复，重读现场再续接。
- **签到与活跃**　月卡点击后查回执，签到核对同一活动与格位。通行证任务页也可能是每日入口，满级仍要查活跃。分别核实 **100 活跃、五箱已领**、环期任务和赏令奖励，保留缺口。

## 选本与战后核账

1. **选本**　从探索指南复核培养目标与材料缺口，按[策略](../../apps/nte/strategy.py)选已校准关卡。缺可信目标时先查可复用计划，再考虑硬币记 VI。小心鸽子 VII 看材料缺口，钟表把戏 VI 要匹配目标套装。
2. **入场**　核实关卡、难度和[四人槽位](../../apps/nte/lineup.py)后选择[战斗流程](../../apps/nte/battle.py)。首位变化要重新验证起手。按单价与倍率算费用。[补给](../../apps/nte/refill.py)须有本轮授权，先储备后道具，回读到账，禁用付费货币。
3. **找纪念品**　胜利后转入寻物。按方向图标分段靠近，遮挡时等提示稳定，出现交互就停步。核对倍率、普通体力差额及新掉落。费用或领取未决不能补点、再战或重启。仅筛本轮新增、未标记、规则覆盖的 S 级卡带。

[开发记录](../../docs/Development.md#nte)已有硬币记三场与五箱分段实测。用[养成回归](../../tests/test_nte_growth.py)查选本与补给，下一次验证首位变化和不中断全流程耗时。

```powershell
python -B -m unittest tests.test_nte_growth tests.test_nte_navigation tests.test_nte_evidence
```
