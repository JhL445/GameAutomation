# 本地 IA 分层状态机

五款游戏的菜单、加载和结算默认 L3 / 2 FPS。实时战斗与移动先用 L1，按需复查。参见[实时追踪](Visual-Stream.md#tracking)与[异常优先级](Ext-Agent-Handbook.md)。

**已有分支**　[星铁混合结算](hsm/StarRail-05.svg) · [鸣潮休播返回](hsm/Wuthering-02.svg) · [绝区零盘片保留](hsm/ZZZ-03.svg) · [原神手册缺口](hsm/Genshin-01.svg) · [异环续战与收尾](hsm/NTE-03.svg)。各图的验证范围见[五款游戏复盘](Five-Game-Review-2026-12-21.md)。

[五款游戏的外部复核](Ext-Agent-Context.md)从当前状态机提取节点和出口。[本次调整](Daily-Recovery.md)涉及绝区零的[免费日常](hsm/ZZZ-01.svg)和[驱动盘](hsm/ZZZ-03.svg)，以及鸣潮的[每日](hsm/Wuthering-02.svg)、[选本](hsm/Wuthering-03.svg)和[结算](hsm/Wuthering-05.svg)。

[动作复核规则](VP-IA-Retry-OCR.md)作用在节点转移之间。没有目标页或同页业务结果时，保留当前节点和证据。绝区零子图覆盖 F2 培养目标、盘片退出后的活动卡片与恢复，异环入场子图包含签到回执。

[状态自检与恢复](IA-Recovery.md)区分画面定位、业务节点、无进展计时和外部恢复。星铁和鸣潮的 01、06 子图及绝区零的 01、04 子图展示各自的入场检查和外部复核分支。

[星铁](#星铁) · [鸣潮](#鸣潮) · [绝区零](#绝区零) · [原神](#原神) · [异环](#异环) · [全部节点和条件](IA-Nodes.md) · [历史图与验证范围](#历史图与验证范围)

**星铁、鸣潮和绝区零的启动规划**　先从同一档案取上轮培养快照，启动时并行发出一次请求。首次选本时读取答复，本轮后续批次复用已核实方案。退出前独立刷新下轮快照。见[规划与 Monitor](Growth-Monitor.md)和[同帧升档对照](VP-IA-Regression.md)。

每款游戏一张主图。先看入口、分支、复核循环和退出条件，再展开编号对应的子图。在浏览器单独打开主图 SVG，也可以点击带编号的节点进入子图。

**读图约定**　主图按任务划分。子图把任务转移和可观测画面分开，重复的 ID 代表同一状态。箭头展示主要路径，完整事件、目标、超时和重试上限见[节点表](IA-Nodes.md)。画面定位只触发控制器评估，任务切换需要核实结果。L1 / 24 表示请求 VP 以 L1 档每秒观测 24 帧。输入和存盘各有独立条件。

**编号与旧图**　星铁和鸣潮的 A2 就绪后进入 B1。B2 在首次缺口时转 A3，后续批次使用 B4。B3 处理收尾刷新，A9 表示下一轮目标。A6.* 是沿用的画面编号，采集时机由业务状态决定。下方旧版单图保留用于对照历史记录，当前顺序以 HSM 和节点表为准。

**实现范围**　这些图按[各游戏配置](../apps/node_control.py)组织现有 Workflow 和 Locator。星铁、鸣潮的编号分组用于评审，同一画面任务可以跨组，代码仍由现有执行器调度。绝区零由[主状态机](../apps/zzz/campaign.py)调度[日常与两种副本控制器](../apps/zzz/submachines.py)。图中的节点覆盖不代表所有转移都经过实机验收。

## 星铁

01 在启动时并行规划。02 检查签到、实训任务和档位，有实训缺口才进入 03。确认 500 活跃和五档已领后再查勋礼。04 核实支援位并等待自动战斗，05 逐件回读遗器标记。返回 02 后依据实际进度判断是否继续。退出前交叉核对培养目标、面板和六件装备。06 处理异常。

[放大 SVG](hsm/StarRail-00.svg) · [PNG](hsm/StarRail-00.png) · [编辑 draw.io](hsm/StarRail-00.drawio) · [节点表](IA-Nodes.md#星铁) · [原任务流程](StarRail-Control-Flow.md)

![星铁主状态机](hsm/StarRail-00.png)

<details>
<summary>01　启动与并行规划</summary>

[放大 SVG](hsm/StarRail-01.svg) · [PNG](hsm/StarRail-01.png) · [编辑 draw.io](hsm/StarRail-01.drawio)

![星铁 · 启动与并行规划](hsm/StarRail-01.png)

</details>

<details>
<summary>02　每日与奖励复核</summary>

[放大 SVG](hsm/StarRail-02.svg) · [PNG](hsm/StarRail-02.png) · [编辑 draw.io](hsm/StarRail-02.drawio)

![星铁 · 每日与奖励复核](hsm/StarRail-02.png)

</details>

<details>
<summary>03　选本与预算</summary>

[放大 SVG](hsm/StarRail-03.svg) · [PNG](hsm/StarRail-03.png) · [编辑 draw.io](hsm/StarRail-03.drawio)

![星铁 · 选本与预算](hsm/StarRail-03.png)

</details>

<details>
<summary>04　好友助战与自动战斗</summary>

[放大 SVG](hsm/StarRail-04.svg) · [PNG](hsm/StarRail-04.png) · [编辑 draw.io](hsm/StarRail-04.drawio)

![星铁 · 好友助战与自动战斗](hsm/StarRail-04.png)

</details>

<details>
<summary>05　结算与遗器筛选</summary>

[放大 SVG](hsm/StarRail-05.svg) · [PNG](hsm/StarRail-05.png) · [编辑 draw.io](hsm/StarRail-05.drawio)

![星铁 · 结算与遗器筛选](hsm/StarRail-05.png)

</details>

<details>
<summary>06　状态自检与 Terra 恢复</summary>

[放大 SVG](hsm/StarRail-06.svg) · [PNG](hsm/StarRail-06.png) · [编辑 draw.io](hsm/StarRail-06.drawio)

![星铁 · 状态自检与 Terra 恢复](hsm/StarRail-06.png)

</details>

## 鸣潮

01 启动时并行规划。02 先查签到和活跃，必要时补免费任务。03 在首次需要消耗波片时选本。04 和 05 在 C4 内交接，战斗 L1 / 24 FPS，寻箱 L1 / 10 FPS，出现交互提示后切回 L3 / 2 FPS，并核实费用。结算后回查活跃，达标后核对电台、返回大世界并复读培养页。声骸由游戏管理。无音区暂未开放自动消耗。

[放大 SVG](hsm/Wuthering-00.svg) · [PNG](hsm/Wuthering-00.png) · [编辑 draw.io](hsm/Wuthering-00.drawio) · [节点表](IA-Nodes.md#鸣潮) · [原任务流程](Wuthering-Control-Flow.md)

![鸣潮主状态机](hsm/Wuthering-00.png)

<details>
<summary>01　启动与并行规划</summary>

[放大 SVG](hsm/Wuthering-01.svg) · [PNG](hsm/Wuthering-01.png) · [编辑 draw.io](hsm/Wuthering-01.drawio)

![鸣潮 · 启动与并行规划](hsm/Wuthering-01.png)

</details>

<details>
<summary>02　每日与奖励复核</summary>

[放大 SVG](hsm/Wuthering-02.svg) · [PNG](hsm/Wuthering-02.png) · [编辑 draw.io](hsm/Wuthering-02.drawio)

![鸣潮 · 每日与奖励复核](hsm/Wuthering-02.png)

</details>

<details>
<summary>03　选本与预算</summary>

[放大 SVG](hsm/Wuthering-03.svg) · [PNG](hsm/Wuthering-03.png) · [编辑 draw.io](hsm/Wuthering-03.drawio)

![鸣潮 · 选本与预算](hsm/Wuthering-03.png)

</details>

<details>
<summary>04　编队、连招与战斗</summary>

[放大 SVG](hsm/Wuthering-04.svg) · [PNG](hsm/Wuthering-04.png) · [编辑 draw.io](hsm/Wuthering-04.drawio)

![鸣潮 · 编队、连招与战斗](hsm/Wuthering-04.png)

</details>

<details>
<summary>05　寻找宝箱与领奖</summary>

[放大 SVG](hsm/Wuthering-05.svg) · [PNG](hsm/Wuthering-05.png) · [编辑 draw.io](hsm/Wuthering-05.drawio)

![鸣潮 · 寻找宝箱与领奖](hsm/Wuthering-05.png)

</details>

<details>
<summary>06　状态自检与 Terra 恢复</summary>

[放大 SVG](hsm/Wuthering-06.svg) · [PNG](hsm/Wuthering-06.png) · [编辑 draw.io](hsm/Wuthering-06.drawio)

![鸣潮 · 状态自检与 Terra 恢复](hsm/Wuthering-06.png)

</details>

## 绝区零

[完整任务](ZZZ-Campaign.md)先执行 01 免费日常，预算允许时同时从 Monitor 读取上次培养档案并请求一次规划。400 活跃、四档已领且没有未决奖励时先保存每日完成记录，再核实电量。第二阶段按冻结的方案分派 02 素材或 03 驱动盘。预算不足、入场前电量读不清或批次结束时转向 F2 档案更新。04 处理异常。仅日常入口不清电。见[本地恢复回归](ZZZ-IA-Replay.md#local-recovery)。

[放大 SVG](hsm/ZZZ-00.svg) · [PNG](hsm/ZZZ-00.png) · [编辑 draw.io](hsm/ZZZ-00.drawio) · [节点表](IA-Nodes.md#绝区零) · [原任务流程](ZZZ-Control-Flow.md)

![绝区零主状态机](hsm/ZZZ-00.png)

<details>
<summary>01　免费日常</summary>

[放大 SVG](hsm/ZZZ-01.svg) · [PNG](hsm/ZZZ-01.png) · [编辑 draw.io](hsm/ZZZ-01.drawio)

![绝区零 · 免费日常](hsm/ZZZ-01.png)

</details>

<details>
<summary>02　清电量 · 素材本</summary>

[放大 SVG](hsm/ZZZ-02.svg) · [PNG](hsm/ZZZ-02.png) · [编辑 draw.io](hsm/ZZZ-02.drawio)

![绝区零 · 素材本](hsm/ZZZ-02.png)

</details>

<details>
<summary>03　清电量 · 驱动盘本</summary>

[放大 SVG](hsm/ZZZ-03.svg) · [PNG](hsm/ZZZ-03.png) · [编辑 draw.io](hsm/ZZZ-03.drawio)

![绝区零 · 驱动盘本](hsm/ZZZ-03.png)

</details>

<details>
<summary>04　状态自检与 Terra 恢复</summary>

[放大 SVG](hsm/ZZZ-04.svg) · [PNG](hsm/ZZZ-04.png) · [编辑 draw.io](hsm/ZZZ-04.drawio)

![绝区零 · 状态自检与 Terra 恢复](hsm/ZZZ-04.png)

</details>

<a id="genshin"></a>
## 原神

[主图源文件](hsm/Genshin-00.drawio) · [01 委托与领奖](hsm/Genshin-01.svg) · [02 目标与进本](hsm/Genshin-02.svg) · [03 古树与结算](hsm/Genshin-03.svg) · [回放](Field-Nodes.md)

![原神主状态机](hsm/Genshin-00.svg)

<a id="nte"></a>
## 异环

[主图源文件](hsm/NTE-00.drawio) · [01 入场、活跃和赏令](hsm/NTE-01.svg) · [02 目标与补给](hsm/NTE-02.svg) · [03 纪念品与结算](hsm/NTE-03.svg) · [回放](Field-Nodes.md)

![异环主状态机](hsm/NTE-00.svg)

## 2026-12-17 离线核对

当时星铁、鸣潮和绝区零的三个主图对应 16 张子图。子图中的 102 个画面节点均按当前配置检查了 ID、名称与采样请求。图中画出的任务和画面转移逐条校验，未画出的边仍以节点表为准。这次没有启动游戏。

| 游戏 | 历史轨迹回放 | 需要区分的情况 |
|---|---|---|
| 星铁 | 标注帧 282/282，切换 182/182 | 命中 25/34 种画面，未覆盖节点仍需取证 |
| 鸣潮 | 标注帧 573/574，切换 103/103 | 1 帧暂缓判断，命中 20/21 种画面 |
| 绝区零 | 4 段旧联测日常中 1 段复现到 DONE，核验 32 帧和 4 次输入 | 2 段在过渡页的画面标签有分歧，1 段缺少前帧。详见[旧轨迹审查](ZZZ-IA-Replay.md#旧轨迹审查) |

## 历史图与验证范围

以下为早期画面图和回放覆盖说明。绝区零后增的 F2_COMBAT 已纳入上方 01 子图。重建 HSM 图使用 `python -B -m scripts.render_hsm`，重建节点表使用 `python -B -m scripts.render_ia_nodes`。保留原报告用于核对时序证据。

星铁和鸣潮的画面图中，蓝色节点在进入时触发，黄色节点按周期检查，绿色节点持续更新控制，红色区域处理异常。节点下方的 `L1 / 24` 表示请求 VP 以 L1 档、目标 24 FPS 采样。**频率约束观测，不能据此推算每秒输入次数。** 虚线节点在 2026-12-16 的时序回放中未命中。实线只代表有该画面样本，不保证每条相邻路径都已经实测。

### 鸣潮历史画面图

[放大 SVG](Wuthering-IA-States.svg) · [编辑 draw.io](Wuthering-IA-States.drawio) · [任务分支](Wuthering-Control-Flow.md) · [全部节点](IA-Nodes.md#鸣潮)

`C4` 内的战斗与寻路需要连续控制。看到通关并出现宝箱方向标后，IA 停止连招，改用 10 FPS 追踪宝箱。如果已经有领取提示，可以从战斗直接进入交互。到费用界面才细读单倍和双倍的消耗。结算和余额由任务层复核，免费离场不记已领奖。

![鸣潮从登录到活跃复查的画面状态机](Wuthering-IA-States.png)

历史时序回放覆盖 20 / 21 个画面状态，缺少月相观测卡日赠结果。本图展开材料本，任务图中的无音区分支仍待专项验证。

### 星铁历史画面图

[放大 SVG](StarRail-IA-States.svg) · [编辑 draw.io](StarRail-IA-States.drawio) · [任务分支](StarRail-Control-Flow.md) · [全部节点](IA-Nodes.md#星铁)

`C1.team` 和 `C4.team` 都是编队页，前者待选好友，后者需要确认支援已经就位。开战后以 L3、2 FPS 等待结果，进入 `C5.result` 再读掉落。复核新遗器回到结算页时，历史位置帮助 IA 区分首次进入和已处理。

![星铁从登录、好友替换到遗器复核的画面状态机](StarRail-IA-States.png)

历史时序回放覆盖 25 / 34 个画面状态。额外的独立战斗图里有 3 张能认出战斗界面，6 张缺少 HUD。连续战斗片段仍然不足，故图中 `C4.auto` 保持虚线。

### 绝区零历史画面图

[三个子状态机与验证报告](ZZZ-IA-Replay.md) · [放大新版 SVG](ZZZ-IA-Routes.svg) · [新版节点表](IA-Nodes.md#绝区零)

![绝区零日常、素材本与巡防子状态机](ZZZ-IA-Routes.png)

### 免费日常展开图

[放大 SVG](ZZZ-IA-States.svg) · [编辑 draw.io](ZZZ-IA-States.drawio) · [含可选清电的任务分支](ZZZ-Control-Flow.md) · [开发记录](Development.md#zzz)

这张图依据[现有日常策略](../apps/zzz/agent.py)的 32 个状态。黄色表示按活跃度分支，绿色表示已核实领完。每次回到 `WORLD` 都重新检查进度。实际进入时允许从部分中间状态开始，只有 400 活跃且四档已领才接受 `DONE`。可选清电由独立执行器负责。下图记录原版规则。新版复用这些场景，档位和频率见上方节点表。

![绝区零旧策略按活跃度分流并核实四档奖励](ZZZ-IA-States.png)

[历史数据集](Trace-Curation.md)有 3,217 张绝区零视觉关键帧和 343 条决策，其中 208 条来自外部示范、135 条来自本地。首批训练集收录 42 条，另有 61 条待复盘。本轮选用其中有来源和前后画面的片段进行回放。视觉关键帧中包含重复场景和失败案例，训练前须复核动作结果。

| 2026-12-16 离线复核 | 已有证据 | 待补证据 |
|---|---|---|
| 日常与冷启动 | 34 步示范匹配，覆盖 31 种状态。独立冷启动识别出当日已领 | 月卡只有提示。活动签到、丽都城募成长任务和等级奖励缺内页与领取结果 |
| 素材本 | 从预设页到结算的 15 条操作匹配 | 不同队伍、技能未就绪与中途恢复 |
| [驱动盘](../tests/test_zzz_disc_sweep.py) | 重排两场巡防，10 件弃置样本 | 完美盘锁定前后、可复核的新一日连续轨迹 |

以上三组基线实验沿用绝区零原有识别器，不能与新版的节点定位命中率直接比较。各图的源文件保留原始状态 ID，可在 draw.io 中编辑。

### 离线检查

执行 `python -B -m unittest tests.test_ia_nodes tests.test_ia_diagrams tests.test_zzz_ia` 可以检查节点、转移边、频率与图表是否一致。这里使用合成观测。上方的历史样本统计来自开发环境，未附原图、控制记录或训练集。
