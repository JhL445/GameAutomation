---
name: genshin
description: 在 GameAutomation 中开发、排查或复盘原神（Genshin Impact）的提升指南、秘境轮换、树脂、历练点、每日委托和纪行。
---

# 原神 · 先区分培养读取与完整每日

先查[启动分流](../../scripts/daily_sweep.py)的 `training_only`。当前[培养读取](../../apps/genshin/growth.py)已校准 7.3.0，[树脂消耗](../../apps/genshin/strategy.py)仍对应 7.2.0。7.3.0 走[只读培养路径](../../scripts/probe_genshin_training.py)，可更新本地 Monitor，禁止由此放行委托领取或树脂消耗。切版本后重新核对两处版本和实测证据。

## 读取目标与选本

1. 从 Monitor 取最近可信目标。按[培养画面识别](../../visual_processing/games/genshin_training.py)核对提升指南中培养计划的**首位与培养中标记**。首位不明就重读，不能拿当前队伍或第二个目标填空。不完整的观察不覆盖可信记录。
2. 按[原神上下文](../../apps/genshin/ext_context.json)依次考虑 **武器炼武秘境 → 天赋精通秘境 → 圣遗物祝圣秘境**。前两项都要确认对应材料有缺口且今天开放。野外掉落不算秘境材料，单见「限时开放」不能判定今天可刷。顺延到推荐圣遗物仍无候选时返回 `defer`。

## 完整每日的验收条件

对照[主状态机](../../docs/hsm/Genshin-00.svg)、[节点定义](../../apps/genshin/nodes.py)与[每日执行器](../../scripts/field_daily.py)，仅在对应版本已校准的范围内验证。

- **入场与委托**　用[VP](../../visual_processing/levels/genshin.py)区分空月祝福、领取回执和活动签到。F1 后仍见世界 HUD 先等新帧，防止再按关页。长效历练点充足只作规划假设。树脂扣费、四份委托奖励和额外奖励分别核实，最后查纪行任务经验与等级奖励。
- **战斗与结算**　用实际队伍、秘境和难度匹配[连招库](../../docs/Combat-Routines.md)。通关后接近地脉古树，只核已校准的普通树脂。余额与奖励未核清禁止补点。仅对本轮新增、未装备未标记的五星 +0 圣遗物提出筛选建议，计入待激活词条，信息不全保留。

[开发记录](../../docs/Development.md#genshin)已有多目标取首位的实测。下次优先验证从其他页切回武器、当天开放证据与新版完整每日。用[节点回归](../../tests/test_field_nodes.py)检查首次分歧。

```powershell
python -B -m unittest tests.test_genshin_training tests.test_field_nodes
```
