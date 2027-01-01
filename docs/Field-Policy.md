# 原神与鸣潮 · 养成策略和每日模拟

[原神流程图](Genshin-Control-Flow.md) · [鸣潮流程图](Wuthering-Control-Flow.md) · [策略交接](../apps/field_policy.py) · [每日状态机](../apps/field_daily.py) · [模拟入口](../scripts/simulate_field.py) · [回归测试](../tests/test_field_policy.py)

## 合成示例

在项目根目录执行。使用合成输入，不启动游戏，不发送输入，不写入正式 Monitor。

```powershell
python -B -m scripts.simulate_field genshin
python -B -m scripts.simulate_field wuthering --scenario history
python -B -m scripts.simulate_field genshin --scenario external --example
```

`--example` 输出完整 JSON，允许以 `--input <文件>` 读回并修改场景。可模拟 local、external、history、expired、unknown、complete、pending、bag_full、no_progress，另有鸣潮 material、bad_settlement 和原神 no_points、bad_mark。每个游戏 11 种。模拟报告的 spent 只计通过核实的结算，异常时不能拿它代替账户余额。

## 交接约定

- `ctx` 提供 game、version、account、day、budget、target 和 available。day 是调用方提供的游戏日，available 是已确认开放的关卡与本场实际普通体力费用映射。目标为空或不可靠时允许每日保底，所有装备交复核。模拟里的价格不能用于实机付款。
- `external` 是当天的方案。调用 `handoff(selection)` 得到 game、version、account、day、target、stage、cost 和 rules。规则版本为 `field-v1`。外部方案只能引用已审核的关卡和规则，冲突立即停止。扩展套装规则时改游戏对应策略并更新版本号。
- 没有外部方案时，从 `history` 选今天或前七个游戏日里同游戏、账号、版本、规则和目标的最近正式成功方案。要求 mode 为 production、settled 为 true、pending 为 false，价格仍匹配。实验记录和模拟输出不写入正式历史。未接入自动历史读写，当前由调用方传入。
- 历史不适用则按游戏内目标与当前证据选本，再回退到已验证的每日路线。任何路线都必须出现在 available 中。首场前冻结选择。真实执行器只支持[已实测的单场入口](Ext-Intf.md#field-trials)，新关卡不会因模拟成功而自动启用。
- `observations` 首项是每日初始状态。后续每步必须有同账号、同游戏日、无未决动作的新状态和相应 ack。每次副本结算核对 stage、clear、settled、currency、余额变化和唯一 batch。遇背包满、网络错误、预算不足、两场无进度或动作未核实即停。没有补充体力或重发未决输入。
- `drops` 按批次给出唯一 id、game、batch、verified、new、mark、equipped、stars、level、set 等字段。仅原神需要此列表，另给 slot、main、subs、preview。原神仅提出 lock，须核实 observed_mark 才能继续。其他圣遗物不标弃，预告不计入副词条。review 表示保留并反馈该物品，skip 表示素材场次或交由游戏内方案处理。鸣潮声骸结算记录 game_managed_echo，不要求 drops 或物品标记回执。
- 原神的实际 `plan` 从派蒙菜单进入培养计划，鸣潮从 F2 进入素材获取。两者返回 target 与 recommendation。后者包含建议关卡、预估费用和规则版本，availability_verified 为 false。使用 `python -B -m scripts.run_field` 时需使用采集环境，命令与前台约束见[接口文档](Ext-Intf.md#field-trials)。
