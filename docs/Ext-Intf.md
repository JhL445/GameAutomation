# Windows 接口与运行指南

[共享帧缓存](Frame-Capture.md)保留同一窗口、同一采集会话的近期帧。读者取得只读副本，可以按帧号对齐 VP 结果。外部复核只获得[本次许可的预览](Claude-Channels.md#请求内容与读图权限)，不能通过缓存发出输入。

[原神与异环](Field-Nodes.md)由 IA 决定观测档位，使用同一窗口的两张新帧复核结果。控制接口继续独立核验权限和帧时效。

[状态恢复](IA-Recovery.md)和[可选 Terra 适配器](Terra.md)由 IA 管理。视觉接口仍只提供画面，控制接口只执行本地核准的一步。恢复必须取得新帧，外部答复不能直接触发输入。

[组件台账](Components.md) · [视觉处理](Visual-Processing.md) · [运行与隐私](../SECURITY.md)

Ext. Intf. 由 03 和 04 构成。下表保留与其他模块协作时使用的接口编号。GUI、命令行和任务程序共用同一套窗口、采集和控制代码。

| 编号 | 子模块 | 提供的能力 | 主要交付 |
|---|---|---|---|
| 01 | Launch Manager | 选择显示器、启动、关联和关闭指定实例 | Profile、Manager |
| 02 | Window Manager | 核实句柄、进程创建时间、客户区与前台状态 | WindowInfo |
| 03 | Visual Interface | 获得与窗口绑定的新鲜帧 | Frame |
| 04 | Control Interface | 将允许的意图绑定到单个来源帧并发送 | Command、Receipt |
| 05 | State Monitor | 保存任务摘要和待处理问题 | 本机状态与 GUI |
| 06 | Feedback System | 核验同一实例在操作后的新帧 | validate_after |
| 07 | Safety Controller | 检查显示拓扑和前台条件 | DisplaySafety |
| 08 | Stream Processor | 只保留最新可处理帧 | LatestStream |

## 安装与只读检查

采用[首页的环境](../README.md#quickstart)。视觉任务需要 Windows Graphics Capture、可用的简体中文和英文 Windows OCR。输入助手使用本机 .NET Framework 64 位编译器。只有启动、关闭和 GUI 时也可单独安装 `requirements.txt`。

先用 Launcher 编辑游戏，确认 EXE、窗口类和目标屏幕。直接启动使用游戏主程序，Steam 模式指定 App ID 并以实际游戏 EXE 验证身份。安装路径后缀、区服、启动器和版本必须与对应适配器一致。若无法确认，请先停止实机测试。

```powershell
$py = ".\.venv-capture\Scripts\python.exe"
& $py -m ext_intf displays
& $py -m ext_intf launch starrail --dry-run
# 以下三条要求目标游戏已经打开
& $py -m ext_intf window starrail
& $py -m ext_intf control-check starrail
& $py -m ext_intf capture starrail --count 1
```

<a id="version-manager"></a>
## 版本检查

[启动代码](../ext_intf/launch.py)区分已有实例和本轮启动。星铁的版本检查会查询官方分支。预下载提示、版本未知和确认需要更新是不同状态。更新需通过官方启动器执行。本项目不会自行安装补丁。

<a id="primary-4k"></a>
## 主屏 4K 与 1080p 模型坐标

自动化测试、训练采样和每日执行默认使用主屏。可在 Launcher 为单款游戏选择副屏，绝区零联测也可用 `--monitor secondary` 临时覆盖一次。启动器本身的位置独立。主屏未就绪时停止，不自动换屏或切换系统显示模式。

1. **窗口**　[Manager](../ext_intf/launch.py) 按系统主屏标记或配置的设备选择目标。[WindowInfo](../ext_intf/window_manager.py) 保留物理客户区、DPI、显示布局与窗口身份。
2. **截图**　[标准化](../ext_intf/reference.py)要求全屏客户区覆盖所选屏幕。客户端 3840×2160 时仅对内存中的 BGRA 帧做面积插值，1920×1080 时直接复用。其他尺寸停止自动化。原始 `FrameCapture` 和 CLI `capture` 可用于物理像素诊断，`record`、`observe` 默认输出模型视图，显式 `--no-reference-1080` 可关闭转换。启动器按钮仍按各启动器的原生窗口校验。
3. **动作**　VP 与 IA 继续在 1920×1080 图像坐标系工作。4K 下鼠标和滚轮位置在 Control Intf 中映射一次，例如中心点 (960,540) 映射到原生客户区 (1920,1080)。快捷键不缩放，坐标不再乘 DPI。未转换的原始 4K 帧和回放帧不得驱动游戏。窗口身份、布局、焦点与动作时间仍须通过检查。
4. **训练**　JSON 的 `source.client_size` 和 `client_rect` 是物理尺寸与矩形。缩放时用 `image_size` 标记图像尺寸，历史录制无此字段时沿用物理尺寸。旧模板、标签与状态机可以复用。对字体、布局、抗锯齿和操作反馈的差异单独取证。

[离线测试](../tests/test_reference_display.py)覆盖五款游戏的坐标、目标屏幕、DPI、时效和回放隔离。[绝区零验证](ZZZ-IA-Replay.md)记录了实机范围。其他游戏仍需分别验证。

## 一次输入的边界

1. [窗口模块](../ext_intf/window_manager.py)确认目标进程、窗口身份和几何。坐标使用客户区物理像素，矩形右下边界不包含。
2. [取帧](../ext_intf/visual_interface.py)返回带有会话和时钟的帧。后台能够取帧不代表有输入权限。显示器断开、客户区不完整或帧过期时需重新获取。
3. 识别器提供场景和证据，Agent 给出单步意图。[控制器](../ext_intf/control.py)再次检查动作、来源、焦点和目标。操作期间避免抢占鼠标键盘。
4. 回执只能证明输入已发送。用[操作后校验](../ext_intf/feedback.py)检查新帧时序，业务状态还需单独验证。结算、领取或标记不明确时停止。

<a id="field-trials"></a>
## 原神与鸣潮分段执行

[命令入口](../scripts/run_field.py)只连接已打开的游戏。两款游戏的战斗路径都要求前台、目标显示器及 1920×1080 或 3840×2160 全屏客户区。先运行 `python -m scripts.run_field --help`。实机语法为 `python -m scripts.run_field 游戏ID 任务 --execute`，该开关允许输入。每项都要先核实起始页。

| 任务 | 约定 |
|---|---|
| daily | 从自由行动画面打开每日页，读取进度并建议下一步 |
| target / plan | 从自由行动画面核对培养信息。plan 另给策略建议 |
| domain | 从已校准的入口导航、核对编队并战斗，不提交领奖 |
| combat | 从已到达的机关开始。原神冰蚀 I 用 `--level SOLO`，IV 用 `--level ICE_IV`，鸣潮余烬终课 VI 用 `--level DOMAIN`。调用者单独确认难度 |
| rehearsal | **会消耗普通体力**。必须同时传 `--claim-cost 40`，只在当日奖励已完成时尝试一次已校准副本并核对结果 |

[绝区零](ZZZ-Control-Flow.md)的非战斗任务入口为 `apps.zzz.daily`。实战模拟单独使用 `apps.zzz.simulator`，需要在已核对的五卡四波预设页开始，提供游戏日和本机别名，预算为 100 电量。两个入口均要求显式 `--execute`。默认三人轮换，`--solo` 为同阵容的主力输出模式。见[连招查找](Combat-Routines.md)。

## 诊断与退出

[本机状态](../SECURITY.md)可能含有账号别名和角色信息。显式取图或启用诊断时，检查输出路径。关闭 Launcher 不等于关闭游戏。`ext_intf close` 会结束进程，可能丢失进度。在自动清理程序中只关闭本轮创建且身份未变化的实例。

## 三款游戏的启动规划与状态监控

[启动规划与统一档案](Growth-Monitor.md)连接星铁、鸣潮及绝区零完整任务。各游戏的 IA 决定何时选本与更新快照。VP 只处理观测，控制接口继续核实前台、目标窗口和帧时效。[联测范围](VP-IA-Regression.md)单独列出。

绝区零由[一张主状态机](hsm/ZZZ-00.svg)串起日常与清电量两个阶段。外部 Agent 在启动时读取上次培养快照，一次给出养成分析、目标副本和筛选规则。日常完成后本地 Agent 核实电量、冻结方案并分派素材本或驱动盘本。退出前复核 F2 特训目标。Launcher 每行的监控按钮可查本地记录，详见[完整任务与 Monitor](ZZZ-Campaign.md)。 外部请求协议、账号隔离、证据有效期和失败条件见[任务接口](ZZZ-Campaign.md)。窗口身份、输入时效与目标电量仍由本地复核。

## 白银之城的接入边界

[示例配置](../profiles/silverpalace.yaml)供启动器读取，路径按本地安装单独覆盖。VI 向[专属 VP](../visual_processing/levels/silverpalace.py)传递游戏帧。控制接口限制练习动作，收到领取提示即停。独立每日按[单独的结算规则](SilverPalace-Control-Flow.md)核对预算与回执。
