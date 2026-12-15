# 星铁本地任务策略

[本地入口](../apps/starrail/__init__.py)读取 Agent 给出的培养策略和当前任务观测，输出下一步意图。[规则](../apps/starrail/policy.py)只用 Python 标准库。模型识别、控制及操作后的核验由本地执行端负责。[周本识别](../visual_processing/games/starrail_weekly.py)与单场控制已接入每日路线，尚无周本实机样本。没有定时启动。

## 离线试跑

~~~powershell
python -B -X utf8 -m apps.starrail docs/examples/starrail-policy.json --at 2026-12-14T12:00:00+08:00 --dry-run
~~~

[示例](examples/starrail-policy.json)用星神★阿哈的养成方案演示决策。周本名称、次数、余额和支付明细均为模拟值。示例的 `needs_echo=false` 表示已确认目标不缺周本材料，未绑定到实际账号。执行结果为 `RUN_ECHO_ONCE`，预期剩余次数从 3 降到 2。去掉 `--at` 使用当前时间。命令只输出意图，`--dry-run` 还会关闭反馈写入。

## 分工与调用

- 外部 Agent 负责制定养成方案（普通副本、材料缺口、对应周本和各套装各部位的完美胚子条件）以及处理异常。依据 `state/starrail/build.json` 的目标、面板与六件装备维护[正式策略](../strategies/starrail.json)，修订时更新 `revision`。每轮每日刷新培养快照，目标或装备变化可手动刷新。脚本优先读当日外部方案，缺席时按成功历史和本地默认回退，异常通过本地反馈交接，尚未接入自动调用外部模型的服务。
- 本地脚本调用 `apps.starrail.decide({"kind": ..., "strategy": ..., "view": ...})`。三种任务分别为 `weekly`、`power`、`relic`。策略和观测分开传入。`view` 是任务层核实后的跨帧数据。[视觉处理与本地 Agent](Visual-Processing.md) 已接入好友互换和新遗器处理。周本按共享剩余次数核对，每场返回每日页面复查。
- `run_weekly(strategy, exchange)` 可推动一轮周本。每次 `exchange(intent)` 只处理一条指令，返回同一实例的新任务观测。需要输入时必须走 04 的实时保护，06 核验后再推进。每次战斗后在处理新遗器、核对结算并重读剩余次数后返回。普通每日冻结策略，材料需求的变化在下轮更新。运行器不从旧截图发出动作。

## 周一历战余响

国服用 UTC+8，游戏日从 04:00 开始。周一游戏日以外直接跳过。不同周本共享每周 3 次领奖额度，每次领奖消耗 30 点开拓力，见[历战余响资料](https://wiki.biligame.com/sr/历战余响)。先核对画面上的实际剩余次数。例行任务应先打周本，再重读实训和勋礼进度，以免重复计算需要消耗的开拓力。

| 观测与策略 | 本地处理 |
|---|---|
| 周一且没有周本观测 | 请求 `READ_ECHO`。观测须含国服游戏日 `game_day`、来源 `origin=历战余响` 和共享剩余次数 `remaining` |
| 剩余 0 次 | 返回 `ECHO_COMPLETE`，不再挑战 |
| `view.target` 与策略一致，`needs_echo=true` | 根据 `echo_stage` 精确选本。确认列表完整但缺少指定本时记录反馈 |
| `needs_echo=false` | 先核实 `at_top=true`，选 `first_row`。不能将滚动后第一条可见记录当作列表第一行 |
| 需求不明、目标变化或读数冲突 | 暂停该决策，记录反馈，不自行换本 |
| 当前 `stage` 已确认、`available_now=true`、单次费用正确 | 核对体力明细，只安排一次。结算后要求 `remaining` 恰好减少 1。重启后以游戏剩余次数为准 |

## 体力

`view.cost` 是本次消耗，`power.current` 是现有开拓力，`reserve` 是后备余额，`fuel` 是背包中已有的燃料件数。先用当前体力，缺口先取[后备开拓力](https://wiki.biligame.com/sr/后备开拓力)，仍不足时按每件 [燃料 60 点](https://wiki.biligame.com/sr/燃料)向上取整。当前版本支持的补充道具是燃料，其他道具确认名称和换算后再纳入。

没有支付预览时只返回 `CHECK_PAYMENT` 及预期明细。`view.payment` 必须来自独立核过的画面，列出本次全部非零来源。比如 27 点现有加 13 点后备，应读到 `{"开拓力":27,"后备开拓力":13}`。补充与支付分步显示时，先核实补充，再用新余额重算。禁止将预测值自行回填为观测。星琼、额外货币、金额不符和缺失的必要余额都不能通过。确认某笔明细不能授权下一笔。

## 遗器及未覆盖情况

只对 `new_drop=true`、未强化且未标记的新遗器进行决策。来源和套装已核实时才设置 `origin` 与 `set_verified=true`。角色名要与当前培养策略一致。

1. **周本例外优先。** 来源为历战余响且 `target_sets_complete=true`，套装不属于完整、非空的 `target_sets`，直接输出 `MARK_DISCARD`。此时无需读全副词条。清单不明时保留。普通副本的伴生套不走此分支。
2. **先核对主属性。** 目标内周本遗器和普通副本各套装按 `relic_rules[套装][部位][主词条]` 查找。确认本轮五星 +0 新掉落、未标记、已知套装和部位后，合法主属性未列入方案或显式为 `MARK_DISCARD` 时直接标弃，无需等待副属性读全。新类型、主属性与部位冲突或身份不明时交给外部 Agent。
3. **区分预告。** `view.relic` 沿用标注里的 `set / slot / level / stars / mark / main / substats / active_lines`。副词条按画面顺序给四条，`active_lines=3` 表示末条是 +3 预告。只有规则明确允许 `include_preview` 时才纳入胚子判断。面板只使用已生效词条。
4. **只锁完美胚子。** 主属性符合时要求四行属性核验完整。按 `effective` 命中数达到对应 `lock_min` 输出 `MARK_LOCK`，否则输出 `MARK_DISCARD`。旧文件的 `keep_min` 已忽略。主套和伴生套都适用，例如伴生套攻击鞋需要双暴和速度，少一项就标弃。只设标记，不分解或强化。
5. **保留并反馈。** 反馈存入本机 `state/starrail/feedback/`，按事实和策略版本去重，保留第一帧引用。不写截图，不进 Git。后续 Agent 可核对版本、查阅攻略、完善策略，有疑问再问用户。同一决策不得盲重放。已退出的结算批次不在背包追溯标记。

## 验证边界

[专项测试](../tests/test_starrail_policy.py)模拟重置时间、部分已领取、第一行、次数未变、混合支付、周本例外、主属性优先、完美胚子和反馈去重。周本与新筛选规则仍需更多实机验证。
