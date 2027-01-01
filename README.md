# GameAutomation

GameAutomation 的目标是让 Windows 上的游戏日常在本地自动完成，从启动游戏、选择副本到领取奖励，每一步都用游戏画面核实结果。遇到新场景时，先让人或外部 AI 示范，再让本地系统学会处理。

[模块分工](#modules) · [交互层次](#layers) · [多游戏配置](#games) · [训练流程](#learning)　｜　[快速开始](#quickstart) · [开发进度](#progress) · [接入新游戏](CONTRIBUTING.md) · [参考与致谢](#references)

<a id="modules"></a>
## 01 · 哪些工作交给 AI？

Launcher 集中展示版本、启动和任务进度。窗口管理器核对焦点，外部接口采集画面、执行输入。橙色虚框标出我们从外部 AI 示范中学习的两项能力。**视觉处理（VP）读懂画面，本地智能体（LA）决定下一步。**

![框架模块图。运行管理包括版本、启动和监控，窗口管理与外部接口负责交互，VP 和 LA 负责感知与决策。](docs/Framework.png)

[矢量图](docs/Framework.svg) · [编辑源图](docs/Framework.drawio) · [七个模块与代码目录](docs/Components.md)

<a id="layers"></a>
## 02 · 从游戏窗口到决策，再回到游戏

从图底部的《鸣潮》窗口看起。**沿蓝线向上**，VP 找到宝箱图标，LA 让角色先靠近。交互提示出现后，**沿绿线向下**，系统检查窗口和焦点，再发送按键。按键回执只能说明输入已发出，LA 还要从新画面确认是否进入结算界面。

![交互层次图。底层游戏画面经视觉接口和 VP 送到 LA，动作经安全检查和控制接口回到游戏，新的画面用于复核。](docs/Framework-Layers.png)

[矢量图](docs/Framework-Layers.svg) · [编辑源图](docs/Framework-Layers.drawio) · [采集与控制接口](docs/Ext-Intf.md) · [输入后的复核](docs/IA-Recovery.md)

<a id="games"></a>
## 03 · 同一套框架，以五款游戏为例

每款游戏都有自己的 **VP 识别器和 LA 状态机**，共用窗口采集、文字识别和输入保护。以清体力为例，《绝区零》先核实日常四档奖励，再安排剩余电量。《鸣潮》则可以在无音区消耗波片，同时推进行迹任务。

图中展示五款游戏的配置。第六款[白银之城](docs/SilverPalace-Control-Flow.md)也使用独立的识别器和状态机，目前的每日入口仍在实验中。

![多游戏分支图。星铁核对实训宝箱，绝区零安排电量，鸣潮追踪宝箱，原神按材料缺口选本，异环识别偏好礼物。](docs/Framework-Games.png)

[矢量图](docs/Framework-Games.svg) · [编辑源图](docs/Framework-Games.drawio) · [各游戏状态机](docs/IA-States.md) · [公开模型清单](models/README.md)

<a id="learning"></a>
<a id="agent-first-gradually-localize"></a>
## 04 · Agent First, Gradually Localize

怎么让 LA 学会什么时候靠近宝箱、什么时候按交互键？我们把人或外部 AI 的示范记录为 **Trace（轨迹）**，保留动作前后的关键帧、决策和结果。复核后标注画面事实与预期动作，作为 **GT（参考答案）**。离线回放时，从第一处差异判断该改进 VP 识别还是 LA 规则。

![训练流程图。从示范、记录、标注、回放到换样本验证。外部 AI 的职责逐步缩小，本地系统接手识别、执行与复核。](docs/Framework-Training.png)

**验证时关闭外部 AI，换一段没用于调试的轨迹。** 两帧都显示「通关」，LA 仍要根据交互提示做出不同选择。我们把这样反复出现的判断蒸馏到本地模型和规则中，让外部 AI 集中处理低频的养成规划和疑难异常。

[矢量图](docs/Framework-Training.svg) · [编辑源图](docs/Framework-Training.drawio) · [关键帧与样本筛选](docs/Trace-Curation.md) · [离线示例](docs/Examples.md)

<a id="quickstart"></a>
## 快速开始

使用 Windows x64 和 CPython 3.13，在克隆后的仓库根目录打开 PowerShell。以下命令不需要启动游戏。

```powershell
py -3.13 -m venv .venv-capture
$py = ".\.venv-capture\Scripts\python.exe"
& $py -m pip install -r requirements-capture.txt
& $py -X utf8 -m scripts.check_models
& $py -X utf8 -m examples.demo
& $py -X utf8 -m examples.nodes
```

运行 `examples.nodes` 可以看到第二张图中的鸣潮例子。它使用合成画面信息演示 [LA 如何切换节点](docs/Examples.md)，全程无需登录游戏或调用外部 AI。表中 FPS 是各节点的目标采样率。

| 画面证据 | 本地状态 | 观测设置 |
|---|---|---|
| 正在战斗 | `C4.fight` 持续战斗 | L1 · 24 FPS |
| 通关，只有宝箱方向 | `C4.seek` 追踪宝箱 | L1 · 10 FPS |
| 通关，出现交互提示 | `C4.interact` 复核交互 | L3 · 2 FPS |

`examples.demo` 还演示了四个游戏的决策和两次连招查找。队员相同但槽位改变时，示例返回 `NEEDS_CALIBRATION`。

<a id="progress"></a>
## 开发进度

[六款游戏的开发状态](docs/Development.md)分别标注实机测试、离线回放和模拟结果。公开分支包含开发实现和汇总指标。原始游戏画面、逐帧操作、训练数据集、账号配置和本机标定均留在开发环境。

| 游戏 | 任务流程 | IA 与 VP | 当前证据 |
|---|---|---|---|
| [星穹铁道](docs/Development.md#starrail) | [实训、勋礼与养成](docs/StarRail-Control-Flow.md) | [状态机](docs/IA-States.md#星铁) · [节点](docs/IA-Nodes.md#星铁) | 五档已核实。周本与普通本分开结算，混合掉落保留 |
| [鸣潮](docs/Development.md#wuthering) | [日常和波片](docs/Wuthering-Control-Flow.md) | [状态机](docs/IA-States.md#鸣潮) · [节点](docs/IA-Nodes.md#鸣潮) | 4.0 无音区和每日五档已分段核实，重挑和批量领奖修正已离线验证 |
| [绝区零](docs/Development.md#zzz) | [日常和清电量](docs/ZZZ-Control-Flow.md) | [状态机](docs/IA-States.md#绝区零) · [节点](docs/IA-Nodes.md#绝区零) | 已分段核实四档、巡防和城募，驱动盘槽位复核已回放 |
| [原神](docs/Development.md#genshin) | [树脂和历练点](docs/Genshin-Control-Flow.md) | [状态机](docs/IA-States.md#原神) · [节点](docs/IA-Nodes.md#原神) | 7.3 培养检查、秘境和领奖已分段验证，完整连续流程待复测 |
| [异环](docs/Development.md#nte) | [培养与补给](docs/NTE-Control-Flow.md) | [状态机](docs/IA-States.md#异环) · [节点](docs/IA-Nodes.md#异环) | 1.6.9 雕塑展馆、纪念品与每日收尾分段通过，需本地标定 |
| [白银之城](docs/Development.md#silverpalace) | [足迹、历练与奖励](docs/SilverPalace-Control-Flow.md) | [状态机](docs/IA-States.md#白银之城) · [节点](docs/IA-Nodes.md#白银之城) | 独立实验入口，需本地校准，未加入默认每日队列 |

- **Visual Processing (VP)**　[分级观测](docs/Visual-Levels.md) · [持续观测与轻量网络](docs/Visual-Stream.md) · [置信度与未知场景](docs/Visual-Quality.md) · [局部可用证据](docs/Visual-Handlers.md)
- **Intelligent Agent (IA)**　[各游戏本地控制](docs/Local-Control.md) · [状态机图集](docs/IA-States.md) · [节点与转移表](docs/IA-Nodes.md) · [默认策略](docs/Daily-Fallback.md)
- **实验结果**　[五款游戏的每日流程与异常恢复](docs/Five-Game-Review-2026-12-21.md) · [星铁和鸣潮节点定位](docs/IA-Replay.md) · [绝区零回放](docs/ZZZ-IA-Replay.md) · [实机持续观测](docs/Visual-Live.md) · [训练样本筛选方法](docs/Trace-Curation.md)

### 分层状态机

每款游戏都有一张主图，展开子图可以查看节点、识别档位、采样率和恢复条件。星铁和鸣潮每批结算后回到每日复核。六款游戏共 [6 张主图和 22 张子图](docs/IA-States.md)，提供 SVG、PNG 与 draw.io 源文件。

星铁、鸣潮和绝区零共用[启动规划与任务监控](docs/Growth-Monitor.md)。普通自动化任务在游戏启动时并行请求养成方案，首次选本时检查答复。外部方案未及时返回时使用成功历史或本地保底。退出前重新核实的目标只影响下一轮。点击对应游戏行的监控图标即可查看。

[分层状态机图集](docs/IA-States.md)包含六款游戏的主图，前五款附子图。星铁按实训缺口安排挑战，五档领完后检查勋礼。鸣潮把波片消耗和活跃合并完成。绝区零先做免费日常，再按电量分派素材本或驱动盘本。详见[三款游戏的回归结果](docs/VP-IA-Regression.md)。[原神与异环](docs/Field-Nodes.md)分别核对委托奖励和活跃宝箱，副本结算后重新读进度。

[星铁主图](docs/hsm/StarRail-00.svg) · [鸣潮主图](docs/hsm/Wuthering-00.svg) · [绝区零主图](docs/hsm/ZZZ-00.svg) · [原神主图](docs/hsm/Genshin-00.svg) · [异环主图](docs/hsm/NTE-00.svg) · [182 个画面节点](docs/IA-Nodes.md) · [关键帧留存](docs/Trace-Curation.md#新实验怎样留帧)

**六款游戏的接手指南**　[星铁](skills/starrail/SKILL.md) · [绝区零](skills/zzz/SKILL.md) · [鸣潮](skills/wuthering/SKILL.md) · [原神](skills/genshin/SKILL.md) · [异环](skills/nte/SKILL.md) · [白银之城](skills/silverpalace/SKILL.md)

**视觉处理**　五款游戏的系统界面从首帧使用 L3，目标每秒 2 帧。战斗或追踪需要快速响应时使用 L1，丢失目标再升档。[观测策略与移动对照](docs/Visual-Stream.md#tracking) · [各游戏的实测范围](docs/Development.md)

**六款游戏的更新**　[白银之城](docs/SilverPalace-Control-Flow.md)增加独立的回放、战斗练习和实验性每日入口。星铁加入[委托领取与自动续派](docs/StarRail-Daily.md#assignments)。菜单识别可过滤 [NEW、红点和角标](docs/Navigation-Badges.md)。动作游戏可按[队伍和角色](docs/Combat-Routines.md)复用连招，并根据[奖励点方向](docs/Reward-Tracking.md)修正移动。

**每日主流程**　[五款游戏的回归记录](docs/Daily-Followup.md)列出每款的改动和待实测步骤。动作游戏分别处理[战斗索敌](docs/Target-Tracking.md)与[战后移动](docs/Tracking-Controller.md)。[装备筛选](docs/Equipment-Screening.md)按培养目标判断初始词条，缺少套装策略时由 Ext Agent 联网补查，LA 核实来源和当前装备后继续。绝区零巡防[满仓清理](docs/Equipment-Screening.md#zzz-recycle)只处理已弃置盘。阻塞问题按需走[临时纠错](docs/Adaptive-Rules.md#executor-repair)，其他疑点由[学习队列](docs/Continuous-Learning.md)在游戏退出后复核。

**外部协助**　[Ext Agent 实机手册](docs/Ext-Agent-Handbook.md)说明何时等待、何时恢复、哪些操作必须先核账。每轮只选一个会话，可使用 [Claude Code](docs/Claude-Control.md) 或 [Terra](docs/Terra.md)。默认由本地 IA 执行。

[六款游戏分别加载 Ext Agent 上下文](docs/Ext-Agent-Context.md)。[绝区零和鸣潮每日复盘](docs/Daily-Recovery.md)记录了多段登录、柜台交互、声骸盒补分和结算重挑的验证范围。

五款游戏共用 [L3 文字识别](docs/L3-OCR-Replay.md) 和 [Action Retry](docs/VP-IA-Retry-OCR.md)。本地 IA 按节点选择识别级别，复核结果后再转移。共 21 项可重复导航或柜台交互有明确的补发上限。领奖、消耗和装备标记未决时只复核。

[星铁和鸣潮菜单实验](docs/L3-Menu-Replay.md) · [绝区零、原神和异环菜单实验](docs/L3-Menu-Three.md) · [本地异常恢复](docs/IA-Recovery.md) · [可选外部 Agent](docs/Terra.md)

## 按游戏阅读

[四款游戏的实测配队与策略](docs/Teams.md)展示了队伍槽位、起手顺序和选本依据。例如，原神同一队伍在冰蚀 I 和 IV 采用不同轮换，绝区零则为单波和多波准备了两支队伍。完成上面的安装后，运行 `& $py -X utf8 -m examples.teams` 可以查看本地策略输出。

[装备筛选与联网补查](docs/Equipment-Screening.md)给出三、四词条的决策表、分游戏交接方式和合成测试命令。

[动作游戏连招库](docs/Combat-Routines.md) · [原神和鸣潮的策略交接](docs/Field-Policy.md) · [星铁养成规则](docs/StarRail-Policy.md)

## 配置本机

运行 `& $py -m apps.launcher`，编辑目标游戏的 EXE 路径和显示器。随仓库分发的六份 [YAML](profiles/) 使用示例路径，GUI 的修改保存在本机 `.local/profiles/`。默认使用主屏，也可以为每个游戏选择副屏。4K 全屏截图在内存中转换成 1080p 模型视图，游戏和系统分辨率保持不变。配置完成后先按[只读检查](docs/Ext-Intf.md)核对窗口、分辨率和权限。

**实机操作会占用前台，部分任务会消耗游戏资源或标记装备。** 绝区零正式巡防遇到满仓时可自动分解最多 300 张已弃置驱动盘，操作不可撤销。启动前请检查已有弃置标记。 请先确认游戏规则、安装版本、简体中文界面、[全屏尺寸与输入映射](docs/Ext-Intf.md#primary-4k)和策略适合自己的账号。安装后不会定时启动。请勿上传窗口截图、账号信息、日志或本机配置。原始画面、逐帧操作、训练数据集和个人标定均留在本地。诊断和训练文件默认写入本机 `traces/`。可通过[数据目录设置](docs/Trace-Curation.md#本机数据目录)将它们放在仓库外。异环和新版画面识别需要补充本地标定。参阅[运行与隐私](SECURITY.md)。

## 开发入口

- [组件台账](docs/Components.md)把七个模块映射到源码、当前能力和后续验收。
- [视觉处理](docs/Visual-Processing.md)说明不同游戏如何定义自己的观测数据。
- [贡献指南](CONTRIBUTING.md)给出添加游戏、连招和测试的最小步骤。

<a id="references"></a>
## References & Acknowledgements

感谢下列项目的作者和维护者。我们参考了这些工作来设计窗口采集、界面识别和操作复核。

| 关注的问题 | 参考项目与借鉴内容 |
|---|---|
| 如何捕获正确的窗口？ | 用 [windows-capture](https://github.com/NiiightmareXD/windows-capture) 按窗口句柄取帧，参考 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 对齐窗口外框和客户区的方法。 |
| 何时可以开始操作？ | [ok-script](https://github.com/ok-oldking/ok-script) 将窗口稳定和取消等待纳入启动流程。[StarRailAssistant](https://github.com/Shasnow/StarRailAssistant) 等待多个候选画面，并限制重试次数。 |
| 如何让识别器共享画面？ | [BetterGI](https://github.com/babalae/better-genshin-impact) 将帧号与图像区域一起传递。[BetterNTE](https://github.com/BetterAutoFramework/BetterNTE) 优先发布最新帧。[DXcam](https://github.com/ra1nty/DXcam) 的缓冲与重复帧行为用于方案对比。 |
| 如何适配不同游戏的菜单？ | [StarRailOneDragon](https://github.com/OneDragon-Anything/StarRailOneDragon) 按页面命名区域，再匹配文字或图标。[ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon) 将页面配置与通用识别步骤分开。 |
| 怎样读清任务和资源数字？ | 参考 [StarRailCopilot](https://github.com/LmeSzinc/StarRailCopilot) 分开处理单行文字与数字的做法。可选 OCR 后端使用 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 的识别模型，权重由 [RapidOCR](https://github.com/RapidAI/RapidOCR) 分发。 |
| 如何避免误点和反复点击？ | [ok-wuthering-waves](https://github.com/ok-oldking/ok-wuthering-waves) 展示了弹窗下仍能看到游戏界面的误判场景。[StarRailCopilot](https://github.com/LmeSzinc/StarRailCopilot) 分别检查长时间无进展和短时间重复点击。 |

框架图和游戏流程图的分区、配色与排版参考了 Chen Liu 的 [figures4papers](https://github.com/ChenLiu-1996/figures4papers)。图中的模块、节点与连线由本项目绘制。

[逐项查看上游文件、许可和本项目的对应实现](docs/References.md) · [运行依赖](requirements-capture.txt)

本项目为独立实验，与各游戏发行方无隶属关系。游戏名称用于说明兼容范围。
