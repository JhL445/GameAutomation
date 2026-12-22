---
name: wuthering
description: 在 GameAutomation 中开发、排查或复盘鸣潮（WuWa、Wuthering Waves）的活跃行迹、结晶波片、战斗切人、寻箱和声骸补分。
---

# 鸣潮 · 波片消耗与行迹合并

从[共用每日入口](../../scripts/field_daily.py)选择 `wuthering`，按[主状态机](../../docs/hsm/Wuthering-00.svg)和[节点定义](../../apps/wuthering/nodes.py)定位。用[鸣潮上下文](../../apps/wuthering/ext_context.json)核对本轮许可与术语。

## 先核行迹，再算挑战

- **入场**　[更新与公告](../../apps/wuthering/update.py)区分下载进度、公告图标、展开的公告与停服维护。进度增长时等待，维护时间按公告时区换算。日赠领取与结果分开核实，未点领取时连续 3 秒世界 HUD 可通过。另查活动签到。
- **选本**　[培养目标](../../apps/wuthering/growth.py)来自指南，结合合鸣和可补齐提示判断。每轮只选一种本。无音区已校准且在候选中时优先，只有材料候选就用已验证的材料本。声骸交给游戏内方案管理。
- **次数**　按真实余额、单价、倍数和行迹缺口计算。用[VP](../../visual_processing/levels/wuthering.py)区分结晶波片与材料计数。已有足够证据时接受独立数字或分数显示，分母、字段位置或费用冲突就重读。
- **补分与领奖**　任务积分和宝箱分别核账。未满时滚动核实同一行的声骸任务与剩余进度，再按[背包流程](../../apps/wuthering/echo_box.py)从感叹号下方的特殊分类使用一个随机声骸盒。获得后又出现数量框时先核实库存减一，再取消并返回。达到 **至少 100 活跃且五档已领** 后检查先约电台，休播单列。退出前刷新目标。

## 战斗和结算分开排错

核对实际队伍与起手位，再查[连招库](../../docs/Combat-Routines.md)。[Reflex Agent](../../apps/wuthering/reflex.py) 在战斗 HUD 有效时限次补攻、补切或从当前槽位接招。HUD 消失先分辨变身、动画、失败和通关。失败可在未付款且按钮核实时重新挑战。

通关后停止攻击。按宝箱图标转向，底边提示在身后。方向变化先等新双帧，领取提示优先。核清倍率、波片差额和奖励后回行迹，不能按提示消失推断付款成功。

[开发记录](../../docs/Development.md#wuthering)已有材料本和声骸盒补分实测。[战斗回归](../../tests/test_wuthering_reflex.py)中的新寻箱动作、无音区完整路线与连续耗时仍待实测。

```powershell
python -B -m unittest tests.test_wuthering_reflex tests.test_wuthering_claims tests.test_wuthering_update
```
