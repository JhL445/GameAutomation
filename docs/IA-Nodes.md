# IA 节点配置表

[分层状态机总览](IA-States.md) · [回放结果与接入说明](IA-Replay.md) · [公用状态机](../apps/node_control.py) · [生成脚本](../scripts/render_ia_nodes.py)

星铁、鸣潮与绝区零启动时并行规划。星铁与鸣潮首次需要挑战才取答复，后续批次复用冻结方案。绝区零先做日常，再按电量分派副本。原神核对委托与树脂，异环分别核对活跃、五档和赏令。白银之城单独核对足迹、精力、战后寻奖和结算。业务节点由上游已核实的事件驱动，画面节点根据新帧、局部特征和历史位置定位。非视觉任务不调用 VP。系统界面直接使用 L3，实时战斗和移动追踪从 L1 开始。漏检时按需升 L2，仍不明确再升 L3。复查不改变节点的常规档位。表中 FPS 是目标采样率。

所有普通任务还可因阻塞进入 D4，因异常进入 D1。有未核实输入时禁止正常推进和重启。D2 最多恢复三次。子节点可停留原处，只有目标证据成立才允许跨节点切换。等待和升档不增加有效失败次数。即使识别正常，动作后进度不变或反复往返也会触发当前游戏的 Ext Agent 复核。移动追踪按寻路进展单独判断，战斗循环不计为菜单重试。未决操作只核账，不重发。

## 星铁

[主状态机](hsm/StarRail-00.svg) · [任务流程](StarRail-Control-Flow.md) · [配置及判定条件](../apps/starrail/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 同账号当日完成证据 | 事件 | 无 / 0 | `completed` → A7、`needs_check` → A2 | 复查上游证据，3 次 |
| A2 | 并行启动游戏与养成规划 | 周期 | L3 / 2 | `ready` → B1、`launch_failed` → A8 | 等加载和前台稳定，4 次 |
| A3 | 首次选本时取本轮答复 | 事件 | 无 / 0 | `available` → A4、`missing` → A5、`invalid` → D6 | 复查上游证据，3 次 |
| A4 | 核实目标、副本和规则 | 事件 | 无 / 0 | `specified` → A6、`invalid` → D6 | 复查上游证据，3 次 |
| A5 | 匹配历史或本地保底 | 事件 | 无 / 0 | `selected` → A6、`unavailable` → D6 | 复查上游证据，3 次 |
| A6 | 冻结本轮方案 | 事件 | 无 / 0 | `frozen` → B4 | 复查上游证据，3 次 |
| A7 | 无需启动 | 事件 | 无 / 0 | `skipped` → D7 | 复查上游证据，3 次 |
| A8 | 记录启动错误 | 事件 | 无 / 0 | `logged` → D6 | 停止并记录 |
| A9 | 新目标仅供下轮 | 事件 | 无 / 0 | `deferred` → D7 | 复查上游证据，3 次 |
| B1 | 实训五档后查勋礼 | 事件 | L3 / 2 | `checked` → B2 | 只复核结果，禁止重复提交，3 次 |
| B2 | 核实领奖与实训缺口 | 事件 | 无 / 0 | `all_verified` → B3、`incomplete` → A3、`repeat` → B4 | 复查上游证据，3 次 |
| B3 | 核实目标、面板和六件装备 | 事件 | L3 / 2 | `saved` → D7、`target_changed` → A9、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| B4 | 周一且确认剩余次数 | 事件 | L3 / 2 | `monday_available` → B5、`ordinary` → B6 | 重读关键区域，3 次 |
| B5 | 目标周本或已确认无需材料的首行 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B6 | 按策略选普通副本 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B7 | 核对副本、次数、总价及来源 | 事件 | L3 / 2 | `authorized` → C1、`unsafe` → B8 | 只复核结果，禁止重复提交，3 次 |
| B8 | 禁止未核实的消耗 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| C1 | 核对好友与互换标记 | 事件 | L3 / 2 | `direct_swap` → C2、`fallback_verified` → C3 | 重读关键区域，3 次 |
| C2 | 同名好友互换 | 事件 | L3 / 2 | `swapped` → C4 | 只复核结果，禁止重复提交，3 次 |
| C3 | 复核末位空缺及首位好友 | 事件 | L3 / 2 | `replaced` → C4 | 只复核结果，禁止重复提交，3 次 |
| C4 | 确认支援和开战，等待自动战斗 | 周期 | L3 / 2 | `result_visible` → C5 | 等世界界面稳定，4 次 |
| C5 | 核实扣费与掉落范围 | 事件 | L3 / 2 | `check_items` → C7、`weekly_again` → C4、`verified` → C6 | 只复核结果，禁止重复提交，3 次 |
| C6 | 返回并按结算次数扣预算 | 事件 | L3 / 2 | `returned` → B1 | 只复核结果，禁止重复提交，3 次 |
| C7 | 逐件核对标记，未知保留 | 事件 | L3 / 2 | `item_checked` → C5 | 只复核结果，禁止重复提交，3 次 |
| D1 | 状态自检与外部复核 | 事件 | L3 / 2 | `network_verified` → D2、`restart` → D2、`recovered` → D3、`unresolved` → D6 | 重读关键区域，3 次 |
| D2 | 本轮自启实例至多重启三次 | 周期 | L3 / 2 | `recovered` → D3、`retry` → D2、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D3 | 重新核对进度和预算 | 事件 | L3 / 2 | `reconciled` → B1、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| D4 | 背包满 | 事件 | L3 / 2 | `confirmed` → D5 | 停止并记录 |
| D5 | 提醒清理并停止消耗 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| D6 | 记录异常 | 事件 | 无 / 0 | `logged` → D8 | 停止并记录 |
| D7 | 正常结束 | 事件 | 无 / 0 | `finished` → D9 | 复查上游证据，3 次 |
| D8 | 异常退出 | 事件 | 无 / 0 | `exited` → D9 | 停止并记录 |
| D9 | 归档策略和结果 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| A2.entry | 登录入口 | 事件 | L3 / 2 | A2.supply、A2.world | 等加载和前台稳定，4 次 / 120 秒 |
| A2.supply | 检查列车补给 | 事件 | L3 / 2 | A2.gift、A2.world | 只复核结果，禁止重复提交，3 次 / 30 秒 |
| A2.gift | 登录补给结果 | 事件 | L3 / 2 | A2.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| A2.world | 入场后的大世界 | 事件 | L3 / 2 | A2.supply、B1.daily、B1.events、A6.plan、B1.phone、B1.guide | 等世界界面稳定，4 次 / 150 秒 |
| A6.plan | 培养计划 | 事件 | L3 / 2 | A6.character、B1.daily、B6.cavern、B7.stage、B5.weekly、B1.guide | 重读关键区域，3 次 / 14 秒 |
| A6.character | 角色面板 | 事件 | L3 / 2 | A6.equipped、A6.plan、B1.daily | 重读关键区域，3 次 / 14 秒 |
| A6.equipped | 已装备遗器 | 事件 | L3 / 2 | A6.character | 重读关键区域，3 次 / 14 秒 |
| B1.guide | 指南分类 | 事件 | L3 / 2 | B1.daily、A6.plan、B5.weekly、B6.cavern | 重读关键区域，3 次 / 14 秒 |
| B1.events | 签到与活动 | 事件 | L3 / 2 | A2.world、B1.daily、B1.phone、A6.plan、B1.gift | 重读关键区域，3 次 / 14 秒 |
| B1.daily | 实训与档位 | 事件 | L3 / 2 | B1.world、B1.phone、B1.gift、A6.plan、B7.stage、B1.guide | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.gift | 领取结果 | 事件 | L3 / 2 | B1.daily、B1.honor、B1.missions、B1.events | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.world | 实训后返回世界 | 事件 | L3 / 2 | B1.phone、A6.plan、B1.daily | 重读关键区域，3 次 / 14 秒 |
| B1.phone | 手机菜单 | 事件 | L3 / 2 | B1.honor、B1.missions、B1.events、A6.plan、B1.daily、A2.world | 重读关键区域，3 次 / 14 秒 |
| B1.honor | 勋礼奖励页 | 事件 | L3 / 2 | B1.missions、B1.gift、B1.back、B1.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.missions | 勋礼任务页 | 事件 | L3 / 2 | B1.honor、B1.gift、B1.back、B1.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.back | 勋礼后返回手机 | 事件 | L3 / 2 | A6.plan、B1.daily、B1.guide、B1.events、A2.world | 重读关键区域，3 次 / 14 秒 |
| B5.weekly | 历战余响列表 | 事件 | L3 / 2 | B7.stage、A6.plan | 重读关键区域，3 次 / 14 秒 |
| B6.cavern | 普通本列表 | 事件 | L3 / 2 | B7.stage、A6.plan | 重读关键区域，3 次 / 14 秒 |
| B7.stage | 关卡和次数 | 事件 | L3 / 2 | C1.team、C1.support、B7.refill | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B7.refill | 体力来源核对 | 事件 | L3 / 2 | B7.stage | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C1.team | 尚未替换的完整编队 | 事件 | L3 / 2 | C1.support | 重读关键区域，3 次 / 14 秒 |
| C1.support | 好友列表 | 事件 | L3 / 2 | C2.swap、C3.vacant | 重读关键区域，3 次 / 14 秒 |
| C2.swap | 确认同名互换 | 事件 | L3 / 2 | C4.team | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C3.vacant | 空出末位 | 事件 | L3 / 2 | C3.replace | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C3.replace | 核实替补好友 | 事件 | L3 / 2 | C4.team | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C4.team | 支援已就位 | 事件 | L3 / 2 | C4.auto、C5.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C4.auto | 自动战斗 | 周期 | L3 / 2 | C5.result | 等世界界面稳定，4 次 / 150 秒 |
| C5.result | 结算与掉落数量 | 事件 | L3 / 2 | C7.item、C5.marked、C6.leave、C4.auto | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C7.item | 本次遗器标记复核 | 事件 | L3 / 2 | C5.marked | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C5.marked | 退出遗器详情后的结算页 | 事件 | L3 / 2 | C7.item、C6.leave | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.leave | 结算后关卡页 | 事件 | L3 / 2 | C6.world、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.world | 副本后返回世界 | 事件 | L3 / 2 | A6.plan、B1.daily、B1.guide、B1.phone | 重读关键区域，3 次 / 14 秒 |
| D1.network | 网络错误 | 事件 | L3 / 2 | A2.entry、A2.world | 核对未决操作后恢复，3 次 / 60 秒 |
| D4.full | 遗器背包已满 | 事件 | L3 / 2 | 结束 | 停止并归档 |

## 鸣潮

[主状态机](hsm/Wuthering-00.svg) · [任务流程](Wuthering-Control-Flow.md) · [配置及判定条件](../apps/wuthering/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 当日奖励记录 | 事件 | 无 / 0 | `completed` → A7、`needs_check` → A2 | 复查上游证据，3 次 |
| A2 | 并行启动游戏与养成规划 | 周期 | L3 / 2 | `ready` → B1、`launch_failed` → A8 | 等加载和前台稳定，4 次 |
| A3 | 核对目标再取选本答复 | 事件 | 无 / 0 | `available` → A4、`missing` → A5、`invalid` → D6 | 复查上游证据，3 次 |
| A4 | 核实目标、副本和规则 | 事件 | 无 / 0 | `specified` → A6、`invalid` → D6 | 复查上游证据，3 次 |
| A5 | 匹配历史或本地保底 | 事件 | 无 / 0 | `selected` → A6、`unavailable` → D6 | 复查上游证据，3 次 |
| A6 | 冻结本轮方案 | 事件 | 无 / 0 | `frozen` → B4 | 复查上游证据，3 次 |
| A7 | 无需启动 | 事件 | 无 / 0 | `skipped` → D7 | 复查上游证据，3 次 |
| A8 | 记录启动错误 | 事件 | 无 / 0 | `logged` → D6 | 停止并记录 |
| A9 | 退出时换目标留给下轮 | 事件 | 无 / 0 | `deferred` → D7 | 复查上游证据，3 次 |
| B1 | 活跃五档后查电台 | 事件 | L3 / 2 | `checked` → B2 | 只复核结果，禁止重复提交，3 次 |
| B2 | 核实活跃与奖励 | 事件 | 无 / 0 | `all_verified` → B3、`incomplete` → A3、`repeat` → B4、`supplement` → B1 | 复查上游证据，3 次 |
| B3 | 双帧复核目标与材料 | 事件 | L3 / 2 | `saved` → D7、`target_changed` → A9、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| B4 | 判断声骸或素材缺口 | 事件 | L3 / 2 | `echo_needed` → B5、`material_needed` → B6 | 重读关键区域，3 次 |
| B5 | 无音区与掉落预览 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B6 | 已验证的材料本 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B7 | 核对关卡、预算和波片 | 事件 | L3 / 2 | `authorized` → team、`unsafe` → B8 | 只复核结果，禁止重复提交，3 次 |
| B8 | 禁止未确认的支出 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| team | 核实实际出战顺序、版本和关卡 | 事件 | L3 / 2 | `verified` → C1 | 重读关键区域，3 次 |
| C1 | 查询已验证连招 | 事件 | 无 / 0 | `matched` → C2、`missing` → C3 | 复查上游证据，3 次 |
| C2 | 加载连招并确认起手 | 周期 | L1 / 24 | `ready` → C4 | 重读关键区域，3 次 |
| C3 | 外部校准并验证 | 事件 | 无 / 0 | `validated` → C2、`unavailable` → C8 | 复查上游证据，3 次 |
| C4 | 战斗、寻路和领取 | 连续 | L1 / 24 | `settled` → C5、`free_exit` → C6 | 中断连招并重认战斗状态，3 次 |
| C5 | 核对扣费、奖励和波片 | 事件 | L3 / 2 | `verified` → C6、`rechallenge` → C2、`game_managed` → C7 | 只复核结果，禁止重复提交，3 次 |
| C6 | 返回活跃页并复查 | 事件 | L3 / 2 | `returned` → B1 | 只复核结果，禁止重复提交，3 次 |
| C7 | 声骸由游戏管理 | 事件 | 无 / 0 | `recorded` → C6 | 复查上游证据，3 次 |
| C8 | 缺少已验证连招，暂停挑战 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| D1 | 暂停输入并检查状态 | 事件 | L3 / 2 | `paused` → D2 | 重读关键区域，3 次 |
| D2 | 本地复核与 Terra 裁决 | 周期 | L3 / 2 | `recovered` → D3、`retry` → D2、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D3 | 核对进度与未决动作 | 事件 | L3 / 2 | `reconciled` → B1、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| D4 | 背包满或无进展 | 事件 | L3 / 2 | `confirmed` → D5 | 停止并记录 |
| D5 | 保留证据与反馈 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| D6 | 停止并写日志 | 事件 | 无 / 0 | `logged` → D8 | 停止并记录 |
| D7 | 正常结束 | 事件 | 无 / 0 | `finished` → D9 | 复查上游证据，3 次 |
| D8 | 异常退出 | 事件 | 无 / 0 | `exited` → D9 | 停止并记录 |
| D9 | 归档目标、奖励和异常 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| A2.entry | 登录入口 | 事件 | L3 / 2 | A2.monthly、A2.world | 等加载和前台稳定，4 次 / 120 秒 |
| A2.monthly | 检查月相观测卡 | 事件 | L3 / 2 | A2.gift、A2.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| A2.gift | 日赠结果 | 事件 | L3 / 2 | A2.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| A2.world | 入场后大世界 | 事件 | L3 / 2 | A2.monthly、B1.guide、B1.daily、A6.target、B1.events、B1.pass | 等世界界面稳定，4 次 / 150 秒 |
| A6.target | 培养目标和材料 | 事件 | L3 / 2 | B1.daily、B5.tacet、B6.domain、C6.world、B1.guide、A2.world | 重读关键区域，3 次 / 14 秒 |
| B1.guide | 指南分类 | 事件 | L3 / 2 | B1.daily、A6.target、B5.tacet、B6.domain | 重读关键区域，3 次 / 14 秒 |
| B1.daily | 活跃行迹 | 事件 | L3 / 2 | A6.target、B1.guide、B1.pass、B1.events、A2.world、B6.domain | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.pass | 电台任务 | 事件 | L3 / 2 | A2.world、B1.events、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.events | 活动与当期签到复核 | 事件 | L3 / 2 | A2.world、B1.pass、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B5.tacet | 无音区名称与同排入口 | 事件 | L3 / 2 | team.party、B1.guide、B1.daily | 重读关键区域，3 次 / 14 秒 |
| B6.domain | 材料本关卡页 | 事件 | L3 / 2 | team.party、A6.target、B1.daily | 重读关键区域，3 次 / 14 秒 |
| team.party | 出战编队 | 事件 | L3 / 2 | C2.ready、C2.start | 重读关键区域，3 次 / 14 秒 |
| C2.ready | 场内准备和接近起点 | 周期 | L1 / 18 | C2.start、C4.fight | 暂停移动并重找目标，3 次 / 5 秒 |
| C2.start | 挑战提示与起手位血量 | 事件 | L1 / 24 | C4.fight、C4.echo、C4.seek、C4.interact、C4.leave | 暂停移动并重找目标，3 次 / 5 秒 |
| C4.fight | 计时器和出战位有效 | 连续 | L1 / 24 | C4.echo、C4.seek、C4.interact、C4.leave | 中断连招并重认战斗状态，3 次 / 4 秒 |
| C4.leave | 低血或倒下，退出副本 | 事件 | L3 / 2 | C4.revive | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C4.revive | 中枢恢复并逐位验满血 | 事件 | L3 / 2 | B1.guide、A6.target | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C4.echo | 战斗声骸形态 | 连续 | L1 / 24 | C4.fight、C4.seek、C4.interact | 中断连招并重认战斗状态，3 次 / 4 秒 |
| C4.seek | 通关且有宝箱方向 | 连续 | L1 / 18 | C4.interact、C6.free | 暂停移动并重找目标，3 次 / 5 秒 |
| C4.interact | 通关且有领取提示 | 事件 | L3 / 2 | C4.cost、C4.seek、C6.free | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C4.cost | 波片与单倍双倍费用 | 事件 | L3 / 2 | C5.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C5.result | 结算奖励页 | 事件 | L3 / 2 | C2.ready、C2.start、C6.world、B1.guide、B1.daily、A6.target | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.free | 免费挑战离场提示 | 事件 | L3 / 2 | C6.world、B1.guide、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.world | 挑战后返回大世界 | 事件 | L3 / 2 | B1.guide、B1.daily、A6.target、B1.pass | 重读关键区域，3 次 / 14 秒 |

## 绝区零

[新版状态机与回放](ZZZ-IA-Replay.md) · [原日常状态图](ZZZ-IA-States.svg) · [节点定义](../apps/zzz/nodes.py)

完整任务走 `A1 → routine → select`。外部方案与日常并行，清电按余额进入素材或巡防，最后刷新 F2 档案。仅日常和独立实验保留子任务入口。

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 完整任务入口，或独立调用子状态机 | 事件 | 无 / 0 | `full` → routine、`daily` → daily、`materials` → material、`patrol` → disc | 复查上游证据，3 次 |
| routine | 启动并行规划，日常四档复核 | 事件 | L3 / 2 | `daily_verified` → select | 只复核结果，禁止重复提交，3 次 |
| select | 冻结养成方案，核对电量 | 事件 | L3 / 2 | `material` → hia、`disc` → patrol、`insufficient` → refresh、`deferred` → refresh | 重读关键区域，3 次 |
| hia | 实战模拟，核对素材与电量 | 事件 | L3 / 2 | `settled` → balance | 只复核结果，禁止重复提交，3 次 |
| patrol | 区域巡防，核对新盘与电量 | 事件 | L3 / 2 | `settled` → balance、`deferred` → refresh | 只复核结果，禁止重复提交，3 次 |
| balance | 核算剩余预算 | 事件 | 无 / 0 | `material` → hia、`finished` → refresh | 复查上游证据，3 次 |
| refresh | 训练页复查目标与状态 | 事件 | L3 / 2 | `saved` → A7、`preserved` → A7 | 只复核结果，禁止重复提交，3 次 |
| daily | 核对活跃与四档奖励 | 事件 | L3 / 2 | `verified` → A7 | 只复核结果，禁止重复提交，3 次 |
| material | 已授权的单场素材本 | 事件 | L3 / 2 | `verified` → A7 | 只复核结果，禁止重复提交，3 次 |
| disc | 已授权的区域巡防和新盘复核 | 事件 | L3 / 2 | `verified` → A7 | 只复核结果，禁止重复提交，3 次 |
| A7 | 当前任务已复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D1 | 暂停输入，检查异常 | 事件 | L3 / 2 | `recheck` → D2、`failed` → D6 | 重读关键区域，3 次 |
| D2 | 本地复核与 Terra 裁决 | 周期 | L3 / 2 | `retry` → D2、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D4 | 保留未决操作及证据 | 事件 | 无 / 0 | `logged` → D6 | 停止并记录 |
| D6 | 停止，等待复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 免费日常

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| daily.F2_COMBAT | 手册作战页转日常 | 事件 | L3 / 2 | daily.DAILY_START、daily.DAILY_200、daily.DAILY_300、daily.DAILY_FULL、daily.DONE | 重读关键区域，3 次 / 14 秒 |
| daily.F2_TARGETS | 手册目标页转日常 | 事件 | L3 / 2 | daily.DAILY_START、daily.DAILY_200、daily.DAILY_300、daily.DAILY_FULL、daily.DONE | 重读关键区域，3 次 / 14 秒 |
| daily.ENTRY | 登录入口 | 事件 | L3 / 2 | daily.READY | 等加载和前台稳定，4 次 / 120 秒 |
| daily.READY | 进入游戏 | 事件 | L3 / 2 | daily.WORLD、daily.MONTHLY | 等加载和前台稳定，4 次 / 120 秒 |
| daily.MONTHLY | 月卡提示 | 事件 | L3 / 2 | daily.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.WORLD | 世界与日常入口 | 事件 | L3 / 2 | daily.DAILY_START、daily.DAILY_200、daily.DAILY_300、daily.DAILY_FULL、daily.DONE、daily.F2_COMBAT、daily.F2_TARGETS、daily.MONTHLY | 等世界界面稳定，4 次 / 150 秒 |
| daily.DAILY_START | 初始活跃 | 事件 | L3 / 2 | daily.CAFE_COUNTER | 等待传送和柜台交互提示，3 次 / 60 秒 |
| daily.CAFE_COUNTER | 咖啡店柜台 | 事件 | L3 / 2 | daily.CAFE_DIALOG | 重读关键区域，3 次 / 14 秒 |
| daily.CAFE_DIALOG | 咖啡店对话 | 事件 | L3 / 2 | daily.CAFE_CHOICES | 重读关键区域，3 次 / 14 秒 |
| daily.CAFE_CHOICES | 咖啡选项 | 事件 | L3 / 2 | daily.COFFEE_REWARD | 等演出结束，只复查后继，3 次 / 50 秒 |
| daily.COFFEE_REWARD | 电量奖励 | 事件 | L3 / 2 | daily.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DAILY_200 | 200 活跃 | 事件 | L3 / 2 | daily.BOX_COUNTER | 等待传送和柜台交互提示，3 次 / 60 秒 |
| daily.BOX_COUNTER | 盲盒柜台 | 事件 | L3 / 2 | daily.FREE_BOX | 重读关键区域，3 次 / 14 秒 |
| daily.FREE_BOX | 免费次数 | 事件 | L3 / 2 | daily.BOX_REVEAL | 重读关键区域，3 次 / 14 秒 |
| daily.BOX_REVEAL | 开盒 | 事件 | L3 / 2 | daily.BOX_HALF | 等演出结束，只复查后继，3 次 / 50 秒 |
| daily.BOX_HALF | 翻卡 | 事件 | L3 / 2 | daily.BOX_REWARD | 等演出结束，只复查后继，3 次 / 50 秒 |
| daily.BOX_REWARD | 盲盒奖励 | 事件 | L3 / 2 | daily.CARD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.CARD | 卡片详情 | 事件 | L3 / 2 | daily.SOLD | 重读关键区域，3 次 / 14 秒 |
| daily.SOLD | 售罄 | 事件 | L3 / 2 | daily.WORLD | 重读关键区域，3 次 / 14 秒 |
| daily.DAILY_300 | 300 活跃 | 事件 | L3 / 2 | daily.STORE_COUNTER | 等待传送和柜台交互提示，3 次 / 60 秒 |
| daily.STORE_COUNTER | 录像店柜台 | 事件 | L3 / 2 | daily.STORE_DIALOG | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_DIALOG | 录像店对话 | 事件 | L3 / 2 | daily.STORE_CHOICES | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_CHOICES | 营业选项 | 事件 | L3 / 2 | daily.STORE_YESTERDAY | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_YESTERDAY | 昨日经营报告 | 事件 | L3 / 2 | daily.STORE_EMPTY | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_EMPTY | 待选宣传员 | 事件 | L3 / 2 | daily.PROMOTER | 重读关键区域，3 次 / 14 秒 |
| daily.PROMOTER | 确认宣传员 | 事件 | L3 / 2 | daily.NEED_TAPES | 重读关键区域，3 次 / 14 秒 |
| daily.NEED_TAPES | 待选录像带 | 事件 | L3 / 2 | daily.TAPES | 重读关键区域，3 次 / 14 秒 |
| daily.TAPES | 推荐录像带 | 事件 | L3 / 2 | daily.READY_STORE | 重读关键区域，3 次 / 14 秒 |
| daily.READY_STORE | 准备开店 | 事件 | L3 / 2 | daily.CONFIRM_STORE | 重读关键区域，3 次 / 14 秒 |
| daily.CONFIRM_STORE | 确认开店 | 事件 | L3 / 2 | daily.OPENED | 等演出结束，只复查后继，3 次 / 50 秒 |
| daily.OPENED | 营业结果 | 事件 | L3 / 2 | daily.WORLD | 重读关键区域，3 次 / 14 秒 |
| daily.DAILY_FULL | 400 活跃待领取 | 事件 | L3 / 2 | daily.DAILY_REWARD、daily.DONE | 等演出结束，只复查后继，3 次 / 50 秒 |
| daily.DAILY_REWARD | 领取结果 | 事件 | L3 / 2 | daily.DONE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DONE | 400 且四档已领 | 事件 | L3 / 2 | disc.training | 重读关键区域，3 次 / 14 秒 |

### 素材本

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| material.preset | 素材本预设与电量条件 | 事件 | L3 / 2 | material.team、material.power | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| material.team | 实际三人顺序与出战条件 | 事件 | L3 / 2 | material.fight、material.power | 等加载和前台稳定，4 次 / 120 秒 |
| material.fight | 出战位与终结技 | 连续 | L1 / 24 | material.result | 暂停连招，等待结算动画，3 次 / 10 秒 |
| material.result | 结算与材料数量 | 事件 | L3 / 2 | material.preset、material.power | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| material.power | 电量不足或待核实 | 事件 | L3 / 2 | material.preset、material.team | 只复核结果，禁止重复提交，3 次 / 22 秒 |

### 驱动盘本

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| disc.training | 特训页与备用入口 | 事件 | L3 / 2 | disc.list、disc.transfer、disc.stage | 重读关键区域，3 次 / 14 秒 |
| disc.list | 同一行的目标关卡、单价与前往按钮 | 事件 | L3 / 2 | disc.transfer、disc.stage | 等加载和前台稳定，4 次 / 120 秒 |
| disc.transfer | 目标关卡传送确认 | 事件 | L3 / 2 | disc.stage | 等加载和前台稳定，4 次 / 120 秒 |
| disc.stage | 关卡与电量 | 事件 | L3 / 2 | disc.team | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.team | 巡防编队与电量 | 事件 | L3 / 2 | disc.opening | 等加载和前台稳定，4 次 / 120 秒 |
| disc.opening | 三人上场与起手 | 周期 | L1 / 24 | disc.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.result | 电量、结算及本场掉落 | 事件 | L3 / 2 | disc.detail、disc.opening、disc.stage、disc.card | 只观察下一场入场或离开关卡，3 次 / 50 秒 |
| disc.detail | 新盘、词条与标记 | 事件 | L3 / 2 | disc.marked、disc.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.marked | 同一件盘的标记回读 | 事件 | L3 / 2 | disc.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.card | 已获得心意卡 | 事件 | L3 / 2 | disc.stage | 只复核结果，禁止重复提交，3 次 / 22 秒 |

## 原神

[主状态机](hsm/Genshin-00.svg) · [任务流程](Genshin-Control-Flow.md) · [配置及判定条件](../apps/genshin/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 核对版本与实例 | 事件 | 无 / 0 | `ready` → world | 复查上游证据，3 次 |
| world | 世界与活动检查 | 周期 | L3 / 2 | `checked` → daily | 等世界界面稳定，4 次 |
| daily | 委托与历练点 | 事件 | L3 / 2 | `shortfall` → plan、`claimable` → reward、`verified` → pass、`verified_at_guild` → expedition | 重读关键区域，3 次 |
| reward | 领取委托或额外奖励 | 事件 | L3 / 2 | `changed` → daily | 只复核结果，禁止重复提交，3 次 |
| plan | 核对目标与预算 | 事件 | L3 / 2 | `authorized` → entry | 重读关键区域，3 次 |
| entry | 秘境与队伍 | 事件 | L3 / 2 | `matched` → combat、`down` → revive | 等加载和前台稳定，4 次 |
| combat | 连招与通关 | 连续 | L1 / 24 | `cleared` → seek、`down` → revive、`low_hp` → revive | 中断连招并重认战斗状态，3 次 |
| revive | 退本与神像恢复 | 事件 | L3 / 2 | `retry` → entry、`exhausted` → D6、`unresolved` → D4 | 只复核结果，禁止重复提交，3 次 |
| seek | 定位地脉古树 | 连续 | L1 / 18 | `prompt` → pay | 暂停移动并重找目标，3 次 |
| pay | 普通树脂与结算 | 事件 | L3 / 2 | `settled` → daily、`new_items` → drops、`repeat` → entry、`low_hp` → revive | 只复核结果，禁止重复提交，3 次 |
| drops | 本批圣遗物 | 事件 | L3 / 2 | `checked` → daily、`repeat` → entry、`low_hp` → revive | 只复核结果，禁止重复提交，3 次 |
| expedition | 探索派遣与再派 | 事件 | L3 / 2 | `returned` → pass | 只复核结果，禁止重复提交，3 次 |
| pass | 纪行任务与奖励 | 事件 | L3 / 2 | `checked` → done | 重读关键区域，3 次 |
| done | 归档每日证据 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D1 | 仅重读当前步骤 | 周期 | L3 / 2 | `unresolved` → D4、`unsafe` → D6 | 只复核结果，禁止重复提交，3 次 |
| D4 | 冻结现场待复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D6 | 停止并记录 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| world.WORLD | 世界界面 | 周期 | L3 / 2 | world.SIGNIN、world.MENU、plan.PAIMON、daily.BOOK、daily.DAILY、entry.DOMAINS、entry.DOOR、entry.INTERACT、pass.PASS | 等世界界面稳定，4 次 / 150 秒 |
| world.SIGNIN | 活动签到 | 事件 | L3 / 2 | world.WORLD、world.MENU | 重读关键区域，3 次 / 14 秒 |
| world.MENU | 菜单 | 事件 | L3 / 2 | world.SIGNIN、pass.PASS、world.WORLD、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| daily.BOOK | 手册 | 事件 | L3 / 2 | daily.DAILY、entry.DOMAINS、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| daily.DAILY | 委托进度与领取 | 事件 | L3 / 2 | world.WORLD、world.MENU、pass.PASS、entry.DOMAINS、daily.BOOK、expedition.EXPEDITION_OPTION | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| plan.PAIMON | 培养入口 | 事件 | L3 / 2 | plan.LIST、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| plan.LIST | 培养目标 | 事件 | L3 / 2 | plan.TALENT、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| plan.TALENT | 天赋建议 | 事件 | L3 / 2 | plan.LEVEL、plan.LIST | 重读关键区域，3 次 / 14 秒 |
| plan.LEVEL | 材料缺口 | 事件 | L3 / 2 | plan.TALENT、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| entry.DOMAINS | 秘境列表 | 事件 | L3 / 2 | entry.GUIDE_ACTIVE、entry.MAP、daily.DAILY、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| entry.GUIDE_ACTIVE | 指引页 | 事件 | L3 / 2 | entry.DOMAINS、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| entry.MAP | 地图定位 | 周期 | L3 / 2 | world.WORLD、entry.DOOR、entry.INTERACT | 等加载和前台稳定，4 次 / 120 秒 |
| entry.DOOR | 秘境门前 | 周期 | L3 / 2 | entry.INTERACT、world.WORLD、daily.BOOK、daily.DAILY、entry.DOMAINS | 暂停移动并重找目标，3 次 / 5 秒 |
| entry.INTERACT | 进门提示 | 事件 | L3 / 2 | entry.LEVELS、world.WORLD、daily.DAILY、entry.DOMAINS | 等加载和前台稳定，4 次 / 120 秒 |
| entry.LEVELS | 核对难度 | 事件 | L3 / 2 | entry.TEAM、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| entry.TEAM | 核对编队 | 事件 | L3 / 2 | entry.LEY、entry.INSIDE、entry.LEVELS | 等加载和前台稳定，4 次 / 120 秒 |
| entry.LEY | 地脉异常提示 | 事件 | L3 / 2 | entry.INSIDE、entry.START | 重读关键区域，3 次 / 14 秒 |
| entry.INSIDE | 靠近启动机关 | 周期 | L3 / 2 | entry.START、D4.EXIT | 暂停移动并重找目标，3 次 / 5 秒 |
| entry.START | 开战提示与阵容 | 事件 | L3 / 2 | combat.FIGHT、combat.CLEAR | 重读关键区域，3 次 / 14 秒 |
| combat.FIGHT | 战斗与槽位 | 连续 | L1 / 24 | combat.CLEAR、seek.SEEK | 中断连招并重认战斗状态，3 次 / 4 秒 |
| combat.CLEAR | 通关提示 | 周期 | L1 / 18 | seek.SEEK、seek.TREE | 暂停移动并重找目标，3 次 / 5 秒 |
| seek.SEEK | 寻找树干 | 连续 | L1 / 18 | seek.TREE、combat.CLEAR | 暂停移动并重找目标，3 次 / 5 秒 |
| seek.TREE | 古树交互提示 | 事件 | L3 / 2 | pay.RESIN | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.RESIN | 支付页余额 | 事件 | L3 / 2 | pay.LOOT | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.LOOT | 掉落页待对账 | 事件 | L3 / 2 | drops.ARTIFACT、world.WORLD、entry.DOOR、entry.INTERACT | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| drops.ARTIFACT | 圣遗物详情 | 事件 | L3 / 2 | pay.LOOT、world.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| expedition.EXPEDITION_OPTION | 凯瑟琳派遣选项 | 事件 | L3 / 2 | expedition.EXPEDITION_MAP、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| expedition.EXPEDITION_MAP | 派遣页核对可领取 | 事件 | L3 / 2 | expedition.EXPEDITION_AGAIN、world.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| expedition.EXPEDITION_AGAIN | 领取回执与再派 | 事件 | L3 / 2 | expedition.EXPEDITION_MAP、world.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.PASS | 纪行 | 事件 | L3 / 2 | world.WORLD、world.MENU | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| D4.ABORT | 挑战中断 | 事件 | L3 / 2 | 结束 | 停止并归档 |
| D4.EXIT | 退出确认 | 事件 | L3 / 2 | 结束 | 停止并归档 |

## 异环

[主状态机](hsm/NTE-00.svg) · [任务流程](NTE-Control-Flow.md) · [配置及判定条件](../apps/nte/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 核对版本与实例 | 事件 | 无 / 0 | `ready` → login | 复查上游证据，3 次 |
| login | 入场与月卡 | 周期 | L3 / 2 | `stable` → world、`reconnect` → D1 | 等加载和前台稳定，4 次 |
| world | 世界与活动检查 | 事件 | L3 / 2 | `checked` → daily | 重读关键区域，3 次 |
| daily | 每日进度与领取 | 事件 | L3 / 2 | `shortfall` → plan、`claimable` → boxes、`verified` → pass | 重读关键区域，3 次 |
| plan | 目标与关卡 | 事件 | L3 / 2 | `selected` → entry | 重读关键区域，3 次 |
| entry | 关卡与普通体力 | 事件 | L3 / 2 | `shortfall` → supply、`authorized` → combat | 重读关键区域，3 次 |
| supply | 备用或道具 | 事件 | L3 / 2 | `reconciled` → entry | 只复核结果，禁止重复提交，3 次 |
| combat | 战斗与重锁 | 连续 | L1 / 20 | `cleared` → seek、`returned_to_book` → entry | 中断连招并重认战斗状态，3 次 |
| seek | 纪念品定位 | 连续 | L1 / 20 | `prompt` → pay | 停走等遮挡消失，再核对方向，3 次 |
| pay | 倍率与实际扣费 | 事件 | L3 / 2 | `new_items` → drops、`settled` → daily、`next_batch` → entry | 只复核结果，禁止重复提交，3 次 |
| drops | 复核本批新卡带 | 事件 | L3 / 2 | `checked` → daily、`next_batch` → entry、`low_health` → heal | 只复核结果，禁止重复提交，3 次 |
| heal | 电话亭恢复全队 | 事件 | L3 / 2 | `restored` → entry、`daily_only` → daily | 等加载和前台稳定，4 次 |
| boxes | 积分与五档 | 事件 | L3 / 2 | `changed` → daily | 只复核结果，禁止重复提交，3 次 |
| pass | 赏令任务核验 | 事件 | L3 / 2 | `checked` → done | 重读关键区域，3 次 |
| done | 归档每日证据 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D1 | 仅重读当前步骤 | 周期 | L3 / 2 | `unresolved` → D4、`unsafe` → D6、`network_verified` → D2 | 只复核结果，禁止重复提交，3 次 |
| D2 | 受控重登 | 事件 | L3 / 2 | `ready` → login、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D4 | 冻结现场待复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D6 | 停止并记录 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| login.ENTRY | 登录界面 | 周期 | L3 / 2 | login.MONTHLY、world.WORLD、entry.DOOR | 等加载和前台稳定，4 次 / 120 秒 |
| login.MONTHLY | 月卡 | 事件 | L3 / 2 | login.MONTHLY_RECEIPT、world.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| login.MONTHLY_RECEIPT | 月卡到账 | 事件 | L3 / 2 | world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| world.WORLD | 世界界面 | 周期 | L3 / 2 | world.PHONE、plan.INDEX、daily.PASS、pass.LEVEL_REWARDS、daily.CITY_POINTS、boxes.BOXES、boxes.TASKS_EARNED、daily.LOGIN_TASK、daily.DAILY20、daily.DAILY_DONE、entry.DOOR | 等世界界面稳定，4 次 / 150 秒 |
| world.PHONE | 手机 | 事件 | L3 / 2 | world.GIFTS_DONE、world.EVENT_UNKNOWN、world.WORLD、entry.DOOR、world.TYCOON、world.BOND | 重读关键区域，3 次 / 14 秒 |
| world.TYCOON | 都市大亨 | 事件 | L3 / 2 | world.PHONE、world.CAFE | 重读关键区域，3 次 / 14 秒 |
| world.CAFE | 一咖舍 | 事件 | L3 / 2 | world.TYCOON、world.CAFE、world.GIFT_RECEIPT、world.INCOME、world.PHONE | 重读关键区域，3 次 / 14 秒 |
| world.INCOME | 营收报告 | 事件 | L3 / 2 | world.INCOME_PAID | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| world.INCOME_PAID | 方斯到账 | 事件 | L3 / 2 | world.CAFE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| world.ROSTER | 羁遇角色 | 事件 | L3 / 2 | world.BOND、world.ROSTER、world.PHONE、world.PRESENTS | 重读关键区域，3 次 / 14 秒 |
| world.PRESENTS | 偏好礼物 | 事件 | L3 / 2 | world.PRESENTS、world.BOND、world.PHONE、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| world.BOND | 羁遇 | 事件 | L3 / 2 | world.PHONE、world.ROSTER、world.PRESENTS、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| world.GIFTS_DONE | 签到已领 | 事件 | L3 / 2 | world.PHONE | 重读关键区域，3 次 / 14 秒 |
| world.EVENT_UNKNOWN | 活动待确认 | 事件 | L3 / 2 | world.PHONE、world.GIFT_RECEIPT、world.GIFTS_DONE | 重读关键区域，3 次 / 14 秒 |
| world.GIFT_RECEIPT | 签到领取回执 | 事件 | L3 / 2 | world.EVENT_UNKNOWN、world.GIFTS_DONE、world.CAFE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.PASS | 赏令入口 | 事件 | L3 / 2 | daily.TASKS_READY、daily.TASKS_OPEN、daily.TASKS_RETURN、pass.TASKS_FINAL、pass.PASS_DONE | 重读关键区域，3 次 / 14 秒 |
| daily.TASKS_READY | 初始任务可领取 | 事件 | L3 / 2 | daily.TASKS_OPEN | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.TASKS_OPEN | 每日任务入口 | 事件 | L3 / 2 | daily.LOGIN_TASK、daily.DAILY20、boxes.TASKS_EARNED | 重读关键区域，3 次 / 14 秒 |
| daily.LOGIN_TASK | 登录积分 | 事件 | L3 / 2 | daily.DAILY20、plan.TARGET、plan.TOTAL、plan.UNKNOWN_TARGET | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DAILY20 | 活跃缺口 | 事件 | L3 / 2 | plan.MATERIALS、plan.TARGET、plan.TOTAL、plan.UNKNOWN_TARGET | 重读关键区域，3 次 / 14 秒 |
| daily.TASKS_RETURN | 返回检查任务 | 事件 | L3 / 2 | boxes.TASKS_EARNED、boxes.BOXES、daily.DAILY_DONE | 重读关键区域，3 次 / 14 秒 |
| boxes.TASKS_EARNED | 领取任务积分 | 事件 | L3 / 2 | boxes.BOXES、plan.TARGET、plan.TOTAL、plan.UNKNOWN_TARGET | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| boxes.BOXES | 五档可领取 | 事件 | L3 / 2 | boxes.PRIZES、daily.DAILY_DONE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| boxes.PRIZES | 奖励动画 | 周期 | L3 / 2 | daily.DAILY_DONE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DAILY_DONE | 满活跃与五档已领 | 事件 | L3 / 2 | pass.TASKS_FINAL、pass.PASS_DONE、plan.TARGET、plan.TOTAL、plan.UNKNOWN_TARGET、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.PASS_RECEIPT | 赏令回执 | 事件 | L3 / 2 | pass.PASS_DONE、daily.PASS | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.TASKS_FINAL | 领取赏令任务 | 事件 | L3 / 2 | pass.PASS_DONE、pass.PASS_RECEIPT | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.LEVEL_REWARDS | 免费等级奖励 | 事件 | L3 / 2 | pass.PASS_RECEIPT、daily.PASS、pass.TASKS_FINAL、pass.PASS_DONE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.PASS_DONE | 赏令已核实 | 事件 | L3 / 2 | world.WORLD、entry.DOOR、daily.PASS、pass.LEVEL_REWARDS | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.CITY_POINTS | 城市任务积分 | 事件 | L3 / 2 | boxes.BOXES、daily.DAILY_DONE、daily.CITY_POINTS、daily.DAILY20、daily.LOGIN_TASK、plan.UNKNOWN_TARGET、plan.TARGET、plan.TOTAL | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| plan.INDEX | 指南首页 | 事件 | L3 / 2 | plan.TARGET、plan.TOTAL、plan.UNKNOWN_TARGET、daily.DAILY_DONE | 重读关键区域，3 次 / 14 秒 |
| plan.TARGET | 培养目标 | 事件 | L3 / 2 | plan.TOTAL | 重读关键区域，3 次 / 14 秒 |
| plan.TOTAL | 材料需求 | 事件 | L3 / 2 | plan.OLIVE、plan.TAPE、world.WORLD、entry.DOOR | 重读关键区域，3 次 / 14 秒 |
| plan.UNKNOWN_TARGET | 目标待核 | 事件 | L3 / 2 | world.WORLD、entry.DOOR、plan.TAPE、plan.RECOMMENDED | 重读关键区域，3 次 / 14 秒 |
| plan.OLIVE | 材料来源 | 事件 | L3 / 2 | entry.DOVE | 等加载和前台稳定，4 次 / 120 秒 |
| plan.RECOMMENDED | 目标空幕 | 事件 | L3 / 2 | plan.UNKNOWN_TARGET、entry.GALLERY、entry.MAP | 重读关键区域，3 次 / 14 秒 |
| plan.TAPE | 卡带来源 | 事件 | L3 / 2 | entry.CLOCK | 等加载和前台稳定，4 次 / 120 秒 |
| plan.MATERIALS | 资源列表 | 事件 | L3 / 2 | entry.MAP | 重读关键区域，3 次 / 14 秒 |
| entry.GALLERY | 雕塑展馆 | 事件 | L3 / 2 | combat.FIGHT、supply.VIAL、supply.RESERVE、entry.FREE_ENTRY | 等加载和前台稳定，4 次 / 120 秒 |
| entry.FREE_ENTRY | 练习免领奖进入 | 事件 | L3 / 2 | combat.FIGHT | 等加载和前台稳定，4 次 / 120 秒 |
| entry.MAP | 传送 | 周期 | L3 / 2 | entry.ARRIVED、entry.DOOR | 等加载和前台稳定，4 次 / 120 秒 |
| entry.ARRIVED | 靠近入口 | 周期 | L3 / 2 | entry.DOOR | 暂停移动并重找目标，3 次 / 5 秒 |
| entry.DOOR | 交互入口 | 事件 | L3 / 2 | entry.BOOK、entry.COIN、daily.PASS、pass.LEVEL_REWARDS、world.PHONE、plan.INDEX、boxes.BOXES、daily.CITY_POINTS、daily.LOGIN_TASK、daily.DAILY20、daily.DAILY_DONE、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| entry.BOOK | 副本列表 | 事件 | L3 / 2 | entry.COIN | 重读关键区域，3 次 / 14 秒 |
| entry.COIN | 资源关卡 | 事件 | L3 / 2 | supply.RESERVE、supply.VIAL、combat.FIGHT | 等加载和前台稳定，4 次 / 120 秒 |
| entry.DOVE | 材料关卡 | 事件 | L3 / 2 | supply.RESERVE、supply.VIAL、combat.FIGHT | 等加载和前台稳定，4 次 / 120 秒 |
| entry.CLOCK | 卡带关卡 | 事件 | L3 / 2 | supply.RESERVE、supply.VIAL、combat.FIGHT | 等加载和前台稳定，4 次 / 120 秒 |
| supply.RESERVE | 备用体力 | 事件 | L3 / 2 | supply.VIAL、supply.RESTORED、entry.COIN、entry.DOVE、entry.CLOCK、entry.GALLERY | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| supply.VIAL | 体力道具 | 事件 | L3 / 2 | supply.RESERVE、supply.RESTORED、entry.COIN、entry.DOVE、entry.CLOCK、entry.GALLERY | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| supply.RESTORED | 补充待对账 | 事件 | L3 / 2 | entry.COIN、entry.DOVE、entry.CLOCK、entry.GALLERY | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| combat.FIGHT | 切人、索敌与战斗 | 连续 | L1 / 20 | seek.VICTORY、seek.LOOT | 中断连招并重认战斗状态，3 次 / 4 秒 |
| seek.VICTORY | 通关与方向标 | 连续 | L1 / 20 | seek.LOOT | 停走等遮挡消失，再核对方向，3 次 / 8 秒 |
| seek.LOOT | 纪念品交互 | 事件 | L3 / 2 | pay.PAY | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| seek.FREE_EXIT | 练习确认退出 | 事件 | L3 / 2 | world.WORLD、entry.DOOR | 等加载和前台稳定，4 次 / 120 秒 |
| pay.PAY | 核对领取倍率 | 事件 | L3 / 2 | pay.SINGLE、pay.DOUBLE、pay.DOVE40、pay.DOVE80、pay.DROPS、pay.GALLERY_REWARD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.SINGLE | 资源单倍 | 事件 | L3 / 2 | combat.FIGHT、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.DOUBLE | 资源双倍 | 事件 | L3 / 2 | combat.FIGHT、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.DOVE40 | 材料单倍 | 事件 | L3 / 2 | combat.FIGHT、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.DOVE80 | 材料双倍 | 事件 | L3 / 2 | combat.FIGHT、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.GALLERY_REWARD | 展馆道具到账 | 事件 | L3 / 2 | drops.DETAIL、combat.FIGHT、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pay.DROPS | 卡带结算 | 事件 | L3 / 2 | drops.DETAIL、combat.FIGHT、world.WORLD、entry.DOOR | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| drops.DETAIL | 卡带与标记 | 事件 | L3 / 2 | pay.DROPS、pay.GALLERY_REWARD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| D1.RECONNECT | 网络重连 | 周期 | L3 / 2 | login.ENTRY、login.MONTHLY、world.WORLD、entry.DOOR | 登录中连续重连满 60 秒才评估重启，3 次 / 120 秒 |
| D4.FULL | 背包已满 | 事件 | L3 / 2 | 结束 | 停止并归档 |

## 白银之城

[主状态机](hsm/SilverPalace-00.svg) · [任务流程](SilverPalace-Control-Flow.md) · [配置及判定条件](../apps/silverpalace/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 归档回放 | 事件 | 无 / 0 | `recorded` → login | 复查上游证据，3 次 |
| login | 入场与弹窗 | 事件 | L3 / 2 | `hud` → world | 等加载和前台稳定，4 次 |
| world | 大世界与入口 | 事件 | L3 / 2 | `open` → daily、`extras` → extras | 重读关键区域，3 次 |
| extras | 签到与信箱 | 事件 | L3 / 2 | `checked` → daily、`defer` → daily | 重读关键区域，3 次 |
| daily | 城中漫游与足迹 | 事件 | L3 / 2 | `gap` → plan、`available` → rewards、`verified` → pass | 重读关键区域，3 次 |
| plan | 核对目标与缺口 | 事件 | L3 / 2 | `property` → property、`farm` → entry、`unknown` → D4 | 重读关键区域，3 次 |
| property | 房产证券 | 事件 | L3 / 2 | `checked` → daily | 重读关键区域，3 次 |
| entry | 历练与精力 | 事件 | L3 / 2 | `verified` → combat | 重读关键区域，3 次 |
| combat | 队伍、索敌与连招 | 连续 | L1 / 24 | `clear` → seek、`result` → settle | 中断连招并重认战斗状态，3 次 |
| seek | 定位发光点与领取提示 | 连续 | L1 / 18 | `prompt` → settle、`reacquired` → settle | 暂停移动并重找目标，3 次 |
| settle | 结算与资源变化 | 事件 | L3 / 2 | `receipt` → daily、`repeat_verified` → entry | 只复核结果，禁止重复提交，3 次 |
| rewards | 足迹与逐档领取 | 事件 | L3 / 2 | `receipt` → daily、`defer` → daily | 只复核结果，禁止重复提交，3 次 |
| pass | 侦探行令 | 事件 | L3 / 2 | `checked` → end | 重读关键区域，3 次 |
| end | 行令回执核验 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D1 | 仅重读当前步骤 | 周期 | L3 / 2 | `unresolved` → D4、`unsafe` → D6 | 只复核结果，禁止重复提交，3 次 |
| D4 | 冻结现场待复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D6 | 停止并记录 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| login.LOGIN | 登录与加载 | 事件 | L3 / 2 | login.MONTHLY、world.WORLD | 等加载和前台稳定，4 次 / 120 秒 |
| login.MONTHLY | 月卡展示 | 事件 | L3 / 2 | login.MONTHLY_REWARD、world.WORLD | 等加载和前台稳定，4 次 / 120 秒 |
| login.MONTHLY_REWARD | 月卡回执 | 事件 | L3 / 2 | world.WORLD | 等加载和前台稳定，4 次 / 120 秒 |
| extras.EVENTS | 浏览活动 | 事件 | L3 / 2 | extras.SIGN_IN、world.WORLD、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| property.ASSIST | 协助报告 | 事件 | L3 / 2 | property.DISPATCHED、property.PROPERTY | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| property.DISPATCHED | 已派出 | 事件 | L3 / 2 | property.PROPERTY、world.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| entry.MAP | 传送入口 | 事件 | L3 / 2 | world.WORLD、entry.ENTRANCE | 等加载和前台稳定，4 次 / 120 秒 |
| entry.ENTRANCE | 发光入口 | 连续 | L1 / 18 | entry.STAGE | 暂停移动并重找目标，3 次 / 5 秒 |
| entry.STAGE | 难度确认 | 事件 | L3 / 2 | combat.FIGHT | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| seek.PICKUP | 领取奖励提示 | 连续 | L1 / 18 | settle.PAY | 暂停移动并重找目标，3 次 / 5 秒 |
| settle.PAY | 精力倍率确认 | 事件 | L3 / 2 | settle.SETTLEMENT | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.PASS_REWARDS | 行录奖励 | 事件 | L3 / 2 | pass.RECEIPT | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.RECEIPT | 获得回执 | 事件 | L3 / 2 | pass.PASS_REWARDS、world.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| world.WORLD | 大世界 HUD | 事件 | L3 / 2 | extras.EVENTS、extras.SIGN_IN、extras.MAIL、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| extras.SIGN_IN | 登录活动 | 事件 | L3 / 2 | extras.MAIL、world.WORLD、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| extras.MAIL | 信箱 | 事件 | L3 / 2 | world.WORLD、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| daily.DAILY | 城中漫游 | 事件 | L3 / 2 | property.PROPERTY、entry.TRIALS、pass.PASS、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| property.PROPERTY | 房产证券 | 事件 | L3 / 2 | property.ASSIST、world.WORLD、daily.DAILY | 重读关键区域，3 次 / 14 秒 |
| entry.TRIALS | 历练 | 事件 | L3 / 2 | entry.MAP、entry.STAGE、combat.FIGHT、world.WORLD | 重读关键区域，3 次 / 14 秒 |
| combat.FIGHT | 战斗 | 连续 | L1 / 24 | seek.SEEK、settle.SETTLEMENT | 中断连招并重认战斗状态，3 次 / 4 秒 |
| seek.SEEK | 场内交互 | 连续 | L1 / 18 | seek.PICKUP、settle.PAY、settle.SETTLEMENT | 暂停移动并重找目标，3 次 / 5 秒 |
| settle.SETTLEMENT | 战后结算 | 事件 | L3 / 2 | world.WORLD、daily.DAILY、entry.TRIALS | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| pass.PASS | 行录纪事 | 事件 | L3 / 2 | pass.PASS_REWARDS、world.WORLD | 重读关键区域，3 次 / 14 秒 |
