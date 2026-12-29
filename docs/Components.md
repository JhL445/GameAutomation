# 组件台账

[每日回归与待验证项](Daily-Followup.md) · [装备筛选](Equipment-Screening.md) · [战斗索敌](Target-Tracking.md) · [战后移动](Tracking-Controller.md) · [学习队列](Continuous-Learning.md)

[战斗控制器](../apps/target_tracking.py)读取双帧并给连招建议。[移动控制器](../apps/tracking.py)控制采样和停步。输入和交易仍由各游戏 LA 核实。[执行器纠错](../apps/executor_repair.py)处理阻塞问题，[学习队列](../apps/learning_queue.py)处理退出后的复核。

[近期验证](Five-Game-Review-2026-12-21.md) · [状态机图集](IA-States.md) · [节点与控制模式](IA-Nodes.md) · [外部复核边界](Ext-Agent-Context.md)

[Ext Agent 上下文](Ext-Agent-Context.md)由 [apps/terra_context.py](../apps/terra_context.py) 和各游戏的 `ext_context.json` 生成。规划与复核共同使用本游戏的节点定义。控制和回执验证归本地 IA。

[动作复核](VP-IA-Retry-OCR.md)覆盖五款游戏的 21 项交互。[L3 文字行定位](L3-OCR-Replay.md)与 [OCR 后端](../visual_processing/l3_ocr.py)共享，各游戏单独解释读数。验收范围见[星铁、鸣潮](L3-Menu-Replay.md)和[另外三款游戏](L3-Menu-Three.md)。

五款游戏已接入[状态自检与本地恢复](IA-Recovery.md)。[原神与异环](Field-Nodes.md)分别核对委托进度和纪念品结算。星铁复核实训、勋礼和结算，鸣潮复核任务、波片和战斗收尾，绝区零分别验收日常和清电。可选 [Terra](Terra.md) 只参与规划和超出本地预算的异常。

[框架图](Framework.svg) · [接口契约](Ext-Intf.md) · [视觉处理](Visual-Processing.md) · [扩展步骤](../CONTRIBUTING.md)

[分层状态机](IA-States.md)将六款游戏的任务调度与画面识别分开展示。绝区零实验执行器已接入控制接口。数据根目录由 [dataset_paths.py](../dataset_paths.py) 解析，开发机路径、回放和运行记录不进入仓库。

[开发进度](Development.md) · [状态机图集](IA-States.md) · [逐节点配置](IA-Nodes.md) · [持续观测实测](Visual-Live.md)

顶层有七个并列职责。启动、版本、窗口、状态、外部接口、视觉处理和智能决策分别演进。编号用于追踪接口，03 与 04 共同构成 Ext. Intf.。反馈、安全、流和用户入口支持多个模块。阶段完成只说明已验收当前范围。

| 编号 | 组件 | 阶段 | 责任边界 | 主要使用方 | 当前能力与验证 | 下一项验收 |
|---|---|---|---|---|---|---|
| 01 | Launch Manager | 阶段完成 | 配置与进程生命周期 | GUI、CLI | [启动与实例检查](../ext_intf/launch.py)支持直接、启动器和 Steam 模式 | 新安装目录和多实例 |
| VM | Version Manager | 部分实现 | 已安装版本、正式分支与预下载 | 01、GUI | [星铁元数据](../version_manager/starrail.py)，其他游戏只校验本地适配版本 | 实际更新后复查 |
| 02 | Window Manager | 阶段完成 | 客户区、DPI、模式、焦点与坐标 | 03、04、05 | [窗口快照](../ext_intf/window_manager.py)与[单元测试](../tests/test_window_manager.py) | 混合缩放新布局 |
| 03 | Visual Interface | 阶段完成 | 窗口帧 | VP、08 | [FrameCapture](../ext_intf/frame_capture.py)校验目标身份和尺寸 | 更多分辨率 |
| 04 | Control Interface | 部分实现 | 单帧动作与回执 | AGENT | [受限动作](../ext_intf/control.py)与[原生助手](../ext_intf/native/InputOnce.cs) | 新按键的失焦保护 |
| 05 | State Monitor | 部分实现 | 区分任务进度、完成证据与培养快照 | GUI、用户 | [三款游戏共用的档案](Growth-Monitor.md)记录策略来源、结算、下轮目标和过去七天的结果。[Launcher 详情](../apps/launcher/monitor.py)只读展示 | 实机验证跨日与收尾刷新 |
| VP | Visual Processing | 部分实现 | 将图像转为可核查的事实 | AGENT | [同帧升档对照与三款 IA 回归](VP-IA-Regression.md)。 [绝区零电量](../visual_processing/games/zzz_energy.py)核对 F2 普通电量和实战模拟单价。 [分级 VP](Visual-Levels.md)、[未知场景与字段质量](Visual-Quality.md)、[适配器](../visual_processing/levels/)、[公开模型](../models/README.md) | 新版本独立样本 |
| AGENT | Intelligent Agent | 部分实现 | 选择动作、策略与停止条件 | GUI、CLI | [六款主状态机](IA-States.md)中星铁、鸣潮和绝区零在启动时并行规划，日常缺口或电量决定是否需要选本。历史回放到达末件复核，完整实机待验。 [任务与画面状态机](../apps/node_control.py)、[五款本地控制器](Local-Control.md)、[连招库](Combat-Routines.md) | 陌生队伍校准 |
| 06 | Feedback System | 部分实现 | 核对动作后的新观测 | AGENT | [校验器](../ext_intf/feedback.py)检查时序与目标窗口 | 更多延迟场景 |
| 07 | Safety Controller | 部分实现 | 检查显示变化与输入条件 | 03、04 | [显示状态](../ext_intf/safety.py)与焦点保护 | 热插拔和恢复 |
| 08 | Stream Processor | 部分实现 | 限制排队与旧帧 | AGENT | [持续观测](../visual_processing/stream.py)、[最新帧流](../ext_intf/stream.py)和[预备动作](../ext_intf/reflex.py) | 新设备延迟 |
| GUI | GameAutomation Launcher | 阶段完成 | 用户配置、显示和操作入口 | 用户 | [桌面应用](../apps/launcher/window.py)与[任务面板测试](../tests/test_launcher_daily.py) | 更多游戏的任务页 |
| CLI | 命令行与启动脚本 | 阶段完成 | 运行命令和离线示例 | 用户、脚本 | [命令行](../ext_intf/__main__.py)与[演示](Examples.md) | 更多免游戏示例 |

## 执行器与恢复

| 组件 | 本轮实现 | 适用范围 |
|---|---|---|
| [常驻通道](Claude-Channels.md) | 分游戏会话、规则版本、重连和冲突检查 | 默认五款，白银之城单独启用 |
| [本地恢复](Local-Recovery-2026-12-22.md) | 等待动画、确认页面、重试可重复动作 | 未决账目保留现场 |
| [临时分支](Adaptive-Rules.md) | 条件表达式回放，双帧验证后交还 LA | 鸣潮行迹页，模拟通道通过 |
| [动作控制](Combat-Routines.md) | 配队匹配、起手切人、反馈与重新接入 | 关卡负责进出与奖励，队伍决定连招 |

## 任务入口

[星铁](StarRail-Control-Flow.md) · [绝区零](ZZZ-Control-Flow.md) · [原神](Genshin-Control-Flow.md) · [鸣潮](Wuthering-Control-Flow.md) · [异环](NTE-Control-Flow.md)。各图同时展示目标设计和已实现路径。判断实机范围时请看图下说明。

## 六款游戏共用的接口

- [角标识别](Navigation-Badges.md)为导航提供证据，领取与标记仍须使用原画面复核。
- [角色和队伍](Combat-Routines.md)管理角色动作、切人目标和状态。索敌、[战后方向修正](Reward-Tracking.md)和支付由各自控制器处理。
- [异常交接](../apps/repair_context.py)分开记录当前节点、观察结果与未决动作。[白银之城](SilverPalace-Control-Flow.md)是独立接入示例。
