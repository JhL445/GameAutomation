# 五款游戏的 Ext Agent 上下文

同一个监听会话可以依次处理五款游戏。每条请求都从对应游戏的配置和当前状态机重新生成 `ext-context/v1`，只使用本次快照、证据和许可。切换游戏不需要另开五个常驻模型。这个机制隔离请求数据，无法清空外部服务保留的聊天历史。需要独立聊天记录时，可以为各游戏指定单独的会话。

<a id="按游戏加载"></a>

## 按游戏加载

| 游戏与配置 | 主图 | 先核对什么 | 容易误判的出口 |
|---|---|---|---|
| [星铁](../apps/starrail/ext_context.json) | [星铁主图](hsm/StarRail-00.svg) | 列车补给、每日实训、开拓力和助战 | 任意地图的稳定 HUD 可通过补给检查。实训五档确认后才能进无名勋礼 |
| [鸣潮](../apps/wuthering/ext_context.json) | [鸣潮主图](hsm/Wuthering-00.svg) | 结晶波片、行迹、声骸任务、先约电台 | 开一个声骸盒属于每日补分。滚动只改变视野，核减一件后才能退出数量框 |
| [绝区零](../apps/zzz/ext_context.json) | [绝区零主图](hsm/ZZZ-00.svg) | 分清登录入口和就绪页，核实免费柜台与四档活跃 | 日常达标后还要检查电量。素材本和驱动盘本分开处理，最后核查丽都城募 |
| [原神](../apps/genshin/ext_context.json) | [原神主图](hsm/Genshin-00.svg) | 原粹树脂、长效历练点、每日委托和纪行 | 委托 4/4、额外奖励与树脂支出分别核实。版本变化需重新标定 |
| [异环](../apps/nte/ext_context.json) | [异环主图](hsm/NTE-00.svg) | 登录重连、补给、战后方向、卡带与通行证 | 胜利后还要找到纪念品，检查交互、扣费、掉落及宝箱回执 |

## 调用边界

每轮只启用一个外部会话，规划和超限复核共用该会话。切换游戏后重新核对目标、候选、节点及预算。遇到超出授权的事项时，保留最后确认的状态、帧和回执，交给设计者事后复盘。

[Ext Agent 实机手册](Ext-Agent-Handbook.md)说明权限、恢复优先级和交接方法。框架在每条请求的 <code>context.limits</code> 中附上相应摘要。[Claude Code 适配器](Claude-Control.md)只向选定会话发送必要字段，仓库引用不会让模型自动读到手册全文。

默认使用本地执行器和按事件唤醒的协议。等待、OCR、重采和限次重试都在本地完成。外部 Agent 使用独立的游戏上下文制定策略或处理超限异常。统计时分开记录规划、复核、升级和实际恢复，不能用请求次数推算模型 token。

Skydive 默认关闭。仅在现有协议无法表达、确实需要连续视觉操作时考虑短时接管。交接前暂停本地输入，恢复后用新帧确认窗口、当前状态和未决回执。这是操作边界，仓库未集成自动接管功能。

## 请求如何生成

1. [生成器](../apps/terra_context.py)按受支持的 `game_id` 读取一份配置，核对请求、身份和控制信息的游戏归属。配置只保存通用规则，角色快照、预算和证据来自本次请求。
2. `plan` 读取本游戏的规划节点和选本依据，外部 Agent 只能在当次候选和后备选项中选择。计划冻结后，退出前更新的目标用于下一轮。
3. `review` 保留执行器的原始 `phase`。先精确匹配节点，再按最长别名寻找 `anchor`。附上所属任务、相邻出口、恢复节点及各自的控制模式、VP 等级、频率和本地预案。找不到节点时保留未知，禁止臆测已完成。
4. [通信适配器](../apps/terra.py)为单次和常驻请求使用同一组规则。答复绑定请求 ID 和内容摘要，并受有效期、模式与可选动作约束。外部 Agent 按 `control.allowed` 和 `targets` 给出一条决定与依据。本地 IA 仍需取得新证据。未决领取、扣费、标记或道具使用不能重发。

状态机图和文档提供判读依据，不授予操作权限。实机联测时，由本地执行器记录节点、证据、结果和耗时。外部 Agent 汇总，设计 Agent 待结束后再复盘。外部协助和纯本地完成分别统计。

## 离线检查

在仓库根目录预览规划和两种局部复核。以下命令不会连接模型、启动游戏或写入正式邮箱。

```powershell
python -m apps.terra_context starrail
python -m apps.terra_context wuthering --phase B1.echo.quantity
python -m apps.terra_context zzz --phase daily.DAILY_200
python -m apps.terra_context genshin --phase commissions
python -m apps.terra_context nte --phase victory
python -m unittest discover -s tests -p "test_ext_context.py" -v
```

[隔离测试](../tests/test_ext_context.py)遍历五款游戏的节点和引用，使用临时邮箱连续切换游戏，检查错配身份、跨请求回复、未决动作和未知节点。五份配置均可生成规划与复核说明。原神通过提升指南完成独立的培养选本，7.3.0 不开放树脂消耗。离线结果不代表真实模型的判断质量或响应时间。

另见[会话通信](Terra.md)、[分级视觉处理](Visual-Levels.md)、[状态自检与恢复](IA-Recovery.md)和[节点表](IA-Nodes.md)。

## 开发与运行时如何切换

开发者按 [AGENTS.md](../AGENTS.md) 先读当前游戏的指南。运行时 [IA](../apps/terra_context.py) 按游戏和节点生成说明，[Claude 请求](../apps/claude_brief.py)只取本次决策需要的字段。不会逐次发送完整指南、状态机或其他游戏的策略。复用会话仍可能产生历史上下文用量。

[Channels](Claude-Channels.md) 复用已确认的会话，工具只读本次证据。原神在登录后核对首位培养目标，缺少可复用意见时再请求各类秘境偏好。是否开放由本地重新判断，详见[培养档案](Growth-Monitor.md#原神培养计划)。
