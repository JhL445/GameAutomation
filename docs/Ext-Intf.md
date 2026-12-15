# Windows 接口与运行指南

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

## 一次输入的边界

1. [窗口模块](../ext_intf/window_manager.py)确认目标进程、窗口身份和几何。坐标使用客户区物理像素，矩形右下边界不包含。
2. [取帧](../ext_intf/visual_interface.py)返回带有会话和时钟的帧。后台能够取帧不代表有输入权限。显示器断开、客户区不完整或帧过期时需重新获取。
3. 识别器提供场景和证据，Agent 给出单步意图。[控制器](../ext_intf/control.py)再次检查动作、来源、焦点和目标。操作期间避免抢占鼠标键盘。
4. 回执只能证明输入已发送。用[操作后校验](../ext_intf/feedback.py)检查新帧时序，业务状态还需单独验证。结算、领取或标记不明确时停止。

<a id="field-trials"></a>
## 原神与鸣潮分段执行

[命令入口](../scripts/run_field.py)只连接已打开的游戏。两款游戏的战斗路径都要求前台、DISPLAY2、全屏样式和 1920×1080 客户区。先运行 `python -m scripts.run_field --help`。实机语法为 `python -m scripts.run_field 游戏ID 任务 --execute`，该开关允许输入。每项都要先核实起始页。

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
