---
name: zzz
description: 在 GameAutomation 中开发、排查或复盘绝区零（ZZZ）的免费日常、清电量、实战模拟室、驱动盘巡防和丽都城募。
---

# 绝区零 · 免费日常与清电量

先核对[执行器](../../apps/zzz/live_v2.py)调用的是完整任务还是独立实验。对照[主状态机](../../docs/hsm/ZZZ-00.svg)、[节点定义](../../apps/zzz/nodes.py)与[任务调度](../../apps/zzz/campaign.py)。外部请求使用[绝区零上下文](../../apps/zzz/ext_context.json)。

## 两个阶段分别验收

1. **入场与免费日常**　区分 `ENTRY`、`READY`、加载和绳网会员。新的点击提示要重新取得 L3 双帧，同一提示最多补点两次。检查活动签到。F2 落在其他页先切回日常。按缺口处理咖啡、吼吼先生免费盲盒、录像店营业，核实 **400 活跃且四档已领**。
2. **清电量**　即使日常已领完，完整任务仍要读余额。按一个特训目标、已校准推荐关卡和本轮预算选本，能负担整场就继续。每场核实费用、扣电和结算，考虑自然恢复。关卡费用不明或扣费未决时暂停。
3. **收尾**　刷新 F2 特训档案，再核对[丽都城募](../../apps/zzz/fund.py)的免费任务经验和等级奖励。经验增加可以不升级。分开记录日常、清电、签到、城募和待复核盘，不能只凭 A7 判定成功。

## 分支与常见卡点

- **捷径后找不到柜台**　查[日常识别](../../visual_processing/levels/zzz.py)。有传送回执时等待亮屏、HUD 与 F 提示稳定，再交互。咖啡奖励页先核到账，禁止重复点单。
- **素材或驱动盘**　实战模拟室只核材料与资源。区域巡防按[本轮策略](../../apps/zzz/strategy.py)判断新盘，四词条需两组双帧。未操作且信息不足的盘可保留待查，核清列表、槽位和扣电后继续。标记未决时禁止再战。
- **战斗与续接**　用实际三人槽位、关卡和波次匹配[连招库](../../docs/Combat-Routines.md)。战斗中按 HUD 和结束信号决定续招。中断后查[续接逻辑](../../apps/zzz/resume.py)，不得重复开战或重复统计已完成前缀。

[开发记录](../../docs/Development.md#zzz)已有日常、巡防和城募分段实测。下一次验证完整无人值守和签到。用[日常链回归](../../tests/test_zzz_campaign.py)定位阶段分歧，[共享帧测试](../../tests/test_claude_transport.py)以合成帧验证读帧与补帧。

```powershell
python -B -m unittest tests.test_zzz_campaign tests.test_zzz_recovery tests.test_zzz_patrol_resume
```
