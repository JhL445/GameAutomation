# IA 节点配置表

[分层状态机总览](IA-States.md) · [回放结果与接入说明](IA-Replay.md) · [公用状态机](../apps/node_control.py) · [生成脚本](../scripts/render_ia_nodes.py)

三款游戏启动时并行规划。星铁与鸣潮先复核日常，首次需要挑战才取答复。后续批次复用冻结方案。B3 是退出前刷新，A6.* 保留原培养画面的编号。绝区零先做日常，再按电量分派副本。业务节点由上游已核实的事件驱动，画面节点根据新帧、局部特征和历史位置定位。非视觉任务不调用 VP。表中 FPS 是目标采样率。

所有普通任务还可因阻塞进入 D4，因异常进入 D1。有未核实输入时禁止正常推进和重启。D2 最多恢复三次。子节点可停留原处，只有目标证据成立才允许跨节点切换。等待和升档不增加有效失败次数，画面预案达到次数或时限即停下复核。

## 星铁

[画面状态机](StarRail-IA-States.svg) · [任务流程](StarRail-Control-Flow.md) · [配置及判定条件](../apps/starrail/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 同账号当日完成证据 | 事件 | 无 / 0 | `completed` → A7、`needs_check` → A2 | 复查上游证据，3 次 |
| A2 | 并行启动游戏与养成规划 | 周期 | L1 / 2 | `ready` → B1、`launch_failed` → A8 | 等加载和前台稳定，4 次 |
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
| B4 | 周一且确认剩余次数 | 事件 | L2 / 3 | `monday_available` → B5、`ordinary` → B6 | 重读关键区域，3 次 |
| B5 | 目标周本或已确认无需材料的首行 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B6 | 按策略选普通副本 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B7 | 核对副本、次数、总价及来源 | 事件 | L3 / 2 | `authorized` → C1、`unsafe` → B8 | 只复核结果，禁止重复提交，3 次 |
| B8 | 禁止未核实的消耗 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| C1 | 核对好友与互换标记 | 事件 | L3 / 2 | `direct_swap` → C2、`fallback_verified` → C3 | 重读关键区域，3 次 |
| C2 | 同名好友互换 | 事件 | L3 / 2 | `swapped` → C4 | 只复核结果，禁止重复提交，3 次 |
| C3 | 复核末位空缺及首位好友 | 事件 | L3 / 2 | `replaced` → C4 | 只复核结果，禁止重复提交，3 次 |
| C4 | 确认支援和开战，等待自动战斗 | 周期 | L1 / 2 | `result_visible` → C5 | 等世界界面稳定，4 次 |
| C5 | 核实扣费与掉落范围 | 事件 | L3 / 2 | `check_items` → C7、`verified` → C6 | 只复核结果，禁止重复提交，3 次 |
| C6 | 返回并按结算次数扣预算 | 事件 | L2 / 3 | `returned` → B1 | 只复核结果，禁止重复提交，3 次 |
| C7 | 逐件核对标记，未知保留 | 事件 | L3 / 2 | `item_checked` → C5 | 只复核结果，禁止重复提交，3 次 |
| D1 | 状态自检与外部复核 | 事件 | L2 / 3 | `network_verified` → D2、`restart` → D2、`recovered` → D3、`unresolved` → D6 | 重读关键区域，3 次 |
| D2 | 本轮自启实例至多重启三次 | 周期 | L1 / 2 | `recovered` → D3、`retry` → D2、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D3 | 重新核对进度和预算 | 事件 | L3 / 2 | `reconciled` → B1、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| D4 | 背包满 | 事件 | L2 / 3 | `confirmed` → D5 | 停止并记录 |
| D5 | 提醒清理并停止消耗 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| D6 | 记录异常 | 事件 | 无 / 0 | `logged` → D8 | 停止并记录 |
| D7 | 正常结束 | 事件 | 无 / 0 | `finished` → D9 | 复查上游证据，3 次 |
| D8 | 异常退出 | 事件 | 无 / 0 | `exited` → D9 | 停止并记录 |
| D9 | 归档策略和结果 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| A2.entry | 登录入口 | 事件 | L2 / 3 | A2.supply、A2.world | 等加载和前台稳定，4 次 / 120 秒 |
| A2.supply | 检查列车补给 | 事件 | L2 / 3 | A2.gift、A2.world | 只复核结果，禁止重复提交，3 次 / 30 秒 |
| A2.gift | 登录补给结果 | 事件 | L2 / 3 | A2.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| A2.world | 入场后的大世界 | 事件 | L2 / 3 | A2.supply、B1.daily、B1.events、A6.plan、B1.phone、B1.guide | 等世界界面稳定，4 次 / 150 秒 |
| A6.plan | 培养计划 | 事件 | L3 / 2 | A6.character、B1.daily、B6.cavern、B7.stage、B5.weekly、B1.guide | 重读关键区域，3 次 / 14 秒 |
| A6.character | 角色面板 | 事件 | L3 / 2 | A6.equipped、A6.plan、B1.daily | 重读关键区域，3 次 / 14 秒 |
| A6.equipped | 已装备遗器 | 事件 | L3 / 2 | A6.character | 重读关键区域，3 次 / 14 秒 |
| B1.guide | 指南分类 | 事件 | L2 / 3 | B1.daily、A6.plan、B5.weekly、B6.cavern | 重读关键区域，3 次 / 14 秒 |
| B1.events | 签到与活动 | 事件 | L2 / 3 | A2.world、B1.daily | 重读关键区域，3 次 / 14 秒 |
| B1.daily | 实训与档位 | 事件 | L3 / 2 | B1.world、B1.phone、B1.gift、A6.plan、B7.stage、B1.guide | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.gift | 领取结果 | 事件 | L2 / 3 | B1.daily、B1.honor、B1.missions | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.world | 实训后返回世界 | 事件 | L2 / 3 | B1.phone、A6.plan、B1.daily | 重读关键区域，3 次 / 14 秒 |
| B1.phone | 手机菜单 | 事件 | L2 / 3 | B1.honor、B1.missions、A6.plan、B1.daily、A2.world | 重读关键区域，3 次 / 14 秒 |
| B1.honor | 勋礼奖励页 | 事件 | L3 / 2 | B1.missions、B1.gift、B1.back、B1.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.missions | 勋礼任务页 | 事件 | L3 / 2 | B1.honor、B1.gift、B1.back、B1.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.back | 勋礼后返回手机 | 事件 | L2 / 3 | A6.plan、B1.daily、B1.guide、A2.world | 重读关键区域，3 次 / 14 秒 |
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
| C4.auto | 自动战斗 | 周期 | L1 / 2 | C5.result | 等世界界面稳定，4 次 / 150 秒 |
| C5.result | 结算与掉落数量 | 事件 | L3 / 2 | C7.item、C5.marked、C6.leave | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C7.item | 本次遗器标记复核 | 事件 | L3 / 2 | C5.marked | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C5.marked | 退出遗器详情后的结算页 | 事件 | L3 / 2 | C7.item、C6.leave | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.leave | 结算后关卡页 | 事件 | L2 / 3 | C6.world、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.world | 副本后返回世界 | 事件 | L2 / 3 | A6.plan、B1.daily、B1.guide、B1.phone | 重读关键区域，3 次 / 14 秒 |
| D1.network | 网络错误 | 事件 | L2 / 3 | A2.entry、A2.world | 核对未决操作后恢复，3 次 / 60 秒 |
| D4.full | 遗器背包已满 | 事件 | L2 / 3 | 结束 | 停止并归档 |

## 鸣潮

[画面状态机](Wuthering-IA-States.svg) · [任务流程](Wuthering-Control-Flow.md) · [配置及判定条件](../apps/wuthering/nodes.py)

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 当日奖励记录 | 事件 | 无 / 0 | `completed` → A7、`needs_check` → A2 | 复查上游证据，3 次 |
| A2 | 并行启动游戏与养成规划 | 周期 | L2 / 3 | `ready` → B1、`launch_failed` → A8 | 等加载和前台稳定，4 次 |
| A3 | 首次选本时取本轮答复 | 事件 | 无 / 0 | `available` → A4、`missing` → A5、`invalid` → D6 | 复查上游证据，3 次 |
| A4 | 核实目标、副本和规则 | 事件 | 无 / 0 | `specified` → A6、`invalid` → D6 | 复查上游证据，3 次 |
| A5 | 匹配历史或本地保底 | 事件 | 无 / 0 | `selected` → A6、`unavailable` → D6 | 复查上游证据，3 次 |
| A6 | 冻结本轮方案 | 事件 | 无 / 0 | `frozen` → B4 | 复查上游证据，3 次 |
| A7 | 无需启动 | 事件 | 无 / 0 | `skipped` → D7 | 复查上游证据，3 次 |
| A8 | 记录启动错误 | 事件 | 无 / 0 | `logged` → D6 | 停止并记录 |
| A9 | 新目标仅供下轮 | 事件 | 无 / 0 | `deferred` → D7 | 复查上游证据，3 次 |
| B1 | 活跃五档后查电台 | 事件 | L3 / 2 | `checked` → B2 | 只复核结果，禁止重复提交，3 次 |
| B2 | 核实活跃与奖励 | 事件 | 无 / 0 | `all_verified` → B3、`incomplete` → A3、`repeat` → B4、`supplement` → B1 | 复查上游证据，3 次 |
| B3 | 双帧复核目标与材料 | 事件 | L3 / 2 | `saved` → D7、`target_changed` → A9、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| B4 | 判断声骸或素材缺口 | 事件 | L3 / 2 | `echo_needed` → B5、`material_needed` → B6 | 重读关键区域，3 次 |
| B5 | 无音区与掉落预览 | 事件 | L3 / 2 | `selected` → B7 | 重读关键区域，3 次 |
| B6 | 已验证的材料本 | 事件 | L2 / 3 | `selected` → B7 | 重读关键区域，3 次 |
| B7 | 核对关卡、预算和波片 | 事件 | L3 / 2 | `authorized` → team、`unsafe` → B8 | 只复核结果，禁止重复提交，3 次 |
| B8 | 禁止未确认的支出 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| team | 核实实际出战顺序、版本和关卡 | 事件 | L2 / 3 | `verified` → C1 | 重读关键区域，3 次 |
| C1 | 查询已验证连招 | 事件 | 无 / 0 | `matched` → C2、`missing` → C3 | 复查上游证据，3 次 |
| C2 | 加载连招并确认起手 | 周期 | L1 / 24 | `ready` → C4 | 重读关键区域，3 次 |
| C3 | 外部校准并验证 | 事件 | 无 / 0 | `validated` → C2、`unavailable` → C8 | 复查上游证据，3 次 |
| C4 | 战斗、寻路和领取 | 连续 | L1 / 24 | `settled` → C5、`free_exit` → C6 | 中断连招并重认战斗状态，3 次 |
| C5 | 核对扣费、奖励和波片 | 事件 | L3 / 2 | `verified` → C6、`game_managed` → C7 | 只复核结果，禁止重复提交，3 次 |
| C6 | 返回活跃页并复查 | 事件 | L2 / 3 | `returned` → B1 | 只复核结果，禁止重复提交，3 次 |
| C7 | 声骸由游戏管理 | 事件 | 无 / 0 | `recorded` → C6 | 复查上游证据，3 次 |
| C8 | 缺少已验证连招，暂停挑战 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| D1 | 暂停输入并检查状态 | 事件 | L2 / 3 | `paused` → D2 | 重读关键区域，3 次 |
| D2 | 本地复核与 Terra 裁决 | 周期 | L3 / 2 | `recovered` → D3、`retry` → D2、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D3 | 核对进度与未决动作 | 事件 | L3 / 2 | `reconciled` → B1、`unresolved` → D6 | 只复核结果，禁止重复提交，3 次 |
| D4 | 背包满或无进展 | 事件 | L2 / 3 | `confirmed` → D5 | 停止并记录 |
| D5 | 保留证据与反馈 | 事件 | 无 / 0 | `stopped` → D6 | 停止并记录 |
| D6 | 停止并写日志 | 事件 | 无 / 0 | `logged` → D8 | 停止并记录 |
| D7 | 正常结束 | 事件 | 无 / 0 | `finished` → D9 | 复查上游证据，3 次 |
| D8 | 异常退出 | 事件 | 无 / 0 | `exited` → D9 | 停止并记录 |
| D9 | 归档目标、奖励和异常 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 画面节点

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| A2.entry | 登录入口 | 事件 | L2 / 3 | A2.monthly、A2.world | 等加载和前台稳定，4 次 / 120 秒 |
| A2.monthly | 检查月相观测卡 | 事件 | L2 / 3 | A2.gift、A2.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| A2.gift | 日赠结果 | 事件 | L2 / 3 | A2.world | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| A2.world | 入场后大世界 | 事件 | L2 / 3 | A2.monthly、B1.guide、B1.daily、A6.target、B1.events、B1.pass | 等世界界面稳定，4 次 / 150 秒 |
| A6.target | 培养目标和材料 | 事件 | L3 / 2 | B1.daily、B6.domain、C6.world、B1.guide、A2.world | 重读关键区域，3 次 / 14 秒 |
| B1.guide | 指南分类 | 事件 | L2 / 3 | B1.daily、A6.target、B6.domain | 重读关键区域，3 次 / 14 秒 |
| B1.daily | 活跃行迹 | 事件 | L3 / 2 | A6.target、B1.guide、B1.pass、B1.events、A2.world、B6.domain | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.pass | 电台任务 | 事件 | L2 / 3 | A2.world、B1.events、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B1.events | 活动与签到 | 事件 | L2 / 3 | A2.world、B1.pass、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| B6.domain | 材料本关卡页 | 事件 | L2 / 3 | team.party、A6.target、B1.daily | 重读关键区域，3 次 / 14 秒 |
| team.party | 出战编队 | 事件 | L2 / 3 | C2.ready、C2.start | 重读关键区域，3 次 / 14 秒 |
| C2.ready | 场内准备和接近起点 | 周期 | L1 / 10 | C2.start、C4.fight | 暂停移动并重找目标，3 次 / 5 秒 |
| C2.start | 挑战交互提示 | 事件 | L1 / 24 | C4.fight、C4.echo、C4.seek、C4.interact | 暂停移动并重找目标，3 次 / 5 秒 |
| C4.fight | 计时器和出战位有效 | 连续 | L1 / 24 | C4.echo、C4.seek、C4.interact | 中断连招并重认战斗状态，3 次 / 4 秒 |
| C4.echo | 战斗声骸形态 | 连续 | L1 / 24 | C4.fight、C4.seek、C4.interact | 中断连招并重认战斗状态，3 次 / 4 秒 |
| C4.seek | 通关且有宝箱方向 | 连续 | L1 / 10 | C4.interact、C6.free | 暂停移动并重找目标，3 次 / 5 秒 |
| C4.interact | 通关且有领取提示 | 事件 | L2 / 3 | C4.cost、C4.seek、C6.free | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C4.cost | 波片与单倍双倍费用 | 事件 | L3 / 2 | C5.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C5.result | 结算奖励页 | 事件 | L3 / 2 | C6.world、B1.guide、B1.daily、A6.target | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.free | 免费挑战离场提示 | 事件 | L2 / 3 | C6.world、B1.guide、B1.daily | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| C6.world | 挑战后返回大世界 | 事件 | L2 / 3 | B1.guide、B1.daily、A6.target、B1.pass | 重读关键区域，3 次 / 14 秒 |

## 绝区零

[新版状态机与回放](ZZZ-IA-Replay.md) · [原日常状态图](ZZZ-IA-States.svg) · [节点定义](../apps/zzz/nodes.py)

完整任务走 `A1 → routine → select`。外部方案与日常并行，清电按余额进入素材或巡防，最后刷新 F2 档案。仅日常和独立实验保留子任务入口。

### 业务节点

| ID | 任务 | 模式 | VP / FPS | 已核实事件 → 下一节点 | 本地预案 |
|---|---|---|---|---|---|
| A1 | 完整任务入口，或独立调用子状态机 | 事件 | 无 / 0 | `full` → routine、`daily` → daily、`materials` → material、`patrol` → disc | 复查上游证据，3 次 |
| routine | 启动并行规划，日常四档复核 | 事件 | L2 / 3 | `daily_verified` → select | 只复核结果，禁止重复提交，3 次 |
| select | 冻结养成方案，核对电量 | 事件 | L3 / 2 | `material` → hia、`disc` → patrol、`insufficient` → refresh、`deferred` → refresh | 重读关键区域，3 次 |
| hia | 实战模拟，核对素材与电量 | 事件 | L2 / 3 | `settled` → balance | 只复核结果，禁止重复提交，3 次 |
| patrol | 区域巡防，核对新盘与电量 | 事件 | L2 / 3 | `settled` → balance、`deferred` → refresh | 只复核结果，禁止重复提交，3 次 |
| balance | 核算剩余预算 | 事件 | 无 / 0 | `material` → hia、`finished` → refresh | 复查上游证据，3 次 |
| refresh | 训练页复查目标与状态 | 事件 | L3 / 2 | `saved` → A7、`preserved` → A7 | 只复核结果，禁止重复提交，3 次 |
| daily | 核对活跃与四档奖励 | 事件 | L2 / 3 | `verified` → A7 | 只复核结果，禁止重复提交，3 次 |
| material | 已授权的单场素材本 | 事件 | L2 / 3 | `verified` → A7 | 只复核结果，禁止重复提交，3 次 |
| disc | 已授权的区域巡防和新盘复核 | 事件 | L2 / 3 | `verified` → A7 | 只复核结果，禁止重复提交，3 次 |
| A7 | 当前任务已复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |
| D1 | 暂停输入，检查异常 | 事件 | L2 / 3 | `recheck` → D2、`failed` → D6 | 重读关键区域，3 次 |
| D2 | 本地复核与 Terra 裁决 | 周期 | L3 / 2 | `retry` → D2、`failed` → D6 | 核对未决操作后恢复，3 次 |
| D4 | 保留未决操作及证据 | 事件 | 无 / 0 | `logged` → D6 | 停止并记录 |
| D6 | 停止，等待复核 | 事件 | 无 / 0 | 结束 | 停止并归档 |

### 免费日常

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| daily.F2_COMBAT | 手册作战页转日常 | 事件 | L2 / 3 | daily.DAILY_START、daily.DAILY_200、daily.DAILY_300、daily.DAILY_FULL、daily.DONE | 重读关键区域，3 次 / 14 秒 |
| daily.ENTRY | 登录入口 | 事件 | L2 / 3 | daily.READY | 等加载和前台稳定，4 次 / 120 秒 |
| daily.READY | 进入游戏 | 事件 | L2 / 3 | daily.WORLD、daily.MONTHLY | 等加载和前台稳定，4 次 / 120 秒 |
| daily.MONTHLY | 月卡提示 | 事件 | L2 / 3 | daily.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.WORLD | 世界与日常入口 | 事件 | L2 / 3 | daily.DAILY_START、daily.DAILY_200、daily.DAILY_300、daily.DAILY_FULL、daily.DONE、daily.F2_COMBAT、daily.MONTHLY | 等世界界面稳定，4 次 / 150 秒 |
| daily.DAILY_START | 初始活跃 | 事件 | L2 / 3 | daily.CAFE_COUNTER | 重读关键区域，3 次 / 14 秒 |
| daily.CAFE_COUNTER | 咖啡店柜台 | 事件 | L2 / 3 | daily.CAFE_DIALOG | 重读关键区域，3 次 / 14 秒 |
| daily.CAFE_DIALOG | 咖啡店对话 | 事件 | L2 / 3 | daily.CAFE_CHOICES | 重读关键区域，3 次 / 14 秒 |
| daily.CAFE_CHOICES | 咖啡选项 | 事件 | L2 / 3 | daily.COFFEE_REWARD | 重读关键区域，3 次 / 14 秒 |
| daily.COFFEE_REWARD | 电量奖励 | 事件 | L2 / 3 | daily.WORLD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DAILY_200 | 200 活跃 | 事件 | L2 / 3 | daily.BOX_COUNTER | 重读关键区域，3 次 / 14 秒 |
| daily.BOX_COUNTER | 盲盒柜台 | 事件 | L2 / 3 | daily.FREE_BOX | 重读关键区域，3 次 / 14 秒 |
| daily.FREE_BOX | 免费次数 | 事件 | L2 / 3 | daily.BOX_REVEAL | 重读关键区域，3 次 / 14 秒 |
| daily.BOX_REVEAL | 开盒 | 事件 | L2 / 3 | daily.BOX_HALF | 重读关键区域，3 次 / 14 秒 |
| daily.BOX_HALF | 翻卡 | 事件 | L2 / 3 | daily.BOX_REWARD | 重读关键区域，3 次 / 14 秒 |
| daily.BOX_REWARD | 盲盒奖励 | 事件 | L2 / 3 | daily.CARD | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.CARD | 卡片详情 | 事件 | L2 / 3 | daily.SOLD | 重读关键区域，3 次 / 14 秒 |
| daily.SOLD | 售罄 | 事件 | L2 / 3 | daily.WORLD | 重读关键区域，3 次 / 14 秒 |
| daily.DAILY_300 | 300 活跃 | 事件 | L2 / 3 | daily.STORE_COUNTER | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_COUNTER | 录像店柜台 | 事件 | L2 / 3 | daily.STORE_DIALOG | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_DIALOG | 录像店对话 | 事件 | L2 / 3 | daily.STORE_CHOICES | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_CHOICES | 营业选项 | 事件 | L2 / 3 | daily.STORE_YESTERDAY | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_YESTERDAY | 昨日经营报告 | 事件 | L2 / 3 | daily.STORE_EMPTY | 重读关键区域，3 次 / 14 秒 |
| daily.STORE_EMPTY | 待选宣传员 | 事件 | L2 / 3 | daily.PROMOTER | 重读关键区域，3 次 / 14 秒 |
| daily.PROMOTER | 确认宣传员 | 事件 | L2 / 3 | daily.NEED_TAPES | 重读关键区域，3 次 / 14 秒 |
| daily.NEED_TAPES | 待选录像带 | 事件 | L2 / 3 | daily.TAPES | 重读关键区域，3 次 / 14 秒 |
| daily.TAPES | 推荐录像带 | 事件 | L2 / 3 | daily.READY_STORE | 重读关键区域，3 次 / 14 秒 |
| daily.READY_STORE | 准备开店 | 事件 | L2 / 3 | daily.CONFIRM_STORE | 重读关键区域，3 次 / 14 秒 |
| daily.CONFIRM_STORE | 确认开店 | 事件 | L2 / 3 | daily.OPENED | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.OPENED | 营业结果 | 事件 | L2 / 3 | daily.WORLD | 重读关键区域，3 次 / 14 秒 |
| daily.DAILY_FULL | 400 活跃待领取 | 事件 | L3 / 2 | daily.DAILY_REWARD、daily.DONE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DAILY_REWARD | 领取结果 | 事件 | L2 / 3 | daily.DONE | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| daily.DONE | 400 且四档已领 | 事件 | L3 / 2 | disc.training | 重读关键区域，3 次 / 14 秒 |

### 素材本

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| material.preset | 素材本预设与电量条件 | 事件 | L2 / 3 | material.team、material.power | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| material.team | 实际三人顺序与出战条件 | 事件 | L2 / 3 | material.fight、material.power | 等加载和前台稳定，4 次 / 120 秒 |
| material.fight | 出战位与终结技 | 连续 | L1 / 24 | material.result | 暂停连招，等待结算动画，3 次 / 10 秒 |
| material.result | 结算与材料数量 | 事件 | L3 / 2 | material.preset、material.power | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| material.power | 电量不足或待核实 | 事件 | L2 / 3 | material.preset、material.team | 只复核结果，禁止重复提交，3 次 / 22 秒 |

### 驱动盘本

| ID | 定位依据 | 模式 | VP / FPS | 允许到达的下一个画面节点 | 本地预案 |
|---|---|---|---|---|---|
| disc.training | 特训页 | 事件 | L2 / 3 | disc.list | 重读关键区域，3 次 / 14 秒 |
| disc.list | 同一行的目标关卡、单价与前往按钮 | 事件 | L2 / 3 | disc.transfer、disc.stage | 等加载和前台稳定，4 次 / 120 秒 |
| disc.transfer | 目标关卡传送确认 | 事件 | L2 / 3 | disc.stage | 等加载和前台稳定，4 次 / 120 秒 |
| disc.stage | 关卡与电量 | 事件 | L3 / 2 | disc.team | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.team | 巡防编队与电量 | 事件 | L3 / 2 | disc.opening | 等加载和前台稳定，4 次 / 120 秒 |
| disc.opening | 三人上场与起手 | 周期 | L1 / 24 | disc.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.result | 电量、结算及本场掉落 | 事件 | L3 / 2 | disc.detail、disc.opening、disc.stage | 只观察下一场入场或离开关卡，3 次 / 50 秒 |
| disc.detail | 新盘、词条与标记 | 事件 | L3 / 2 | disc.marked、disc.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
| disc.marked | 同一件盘的标记回读 | 事件 | L3 / 2 | disc.result | 只复核结果，禁止重复提交，3 次 / 22 秒 |
