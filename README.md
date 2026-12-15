# GameAutomation

GameAutomation 的目标是让 Windows 上的游戏日常任务能在本地完成。框架读取游戏窗口，提取画面信息，根据养成目标选择任务，并在每次操作后核对结果。需要新策略或遇到陌生场景时，可以请外部 AI 协助判断。

[快速开始](#quickstart) · [配队与养成案例](docs/Teams.md) · [离线示例](docs/Examples.md) · [模块与接口](docs/Components.md) · [接入新游戏](CONTRIBUTING.md) · [模型清单](models/README.md)

## Agent First, Gradually Localize

![七个模块的边界与逐步本地化的开发方式](docs/Framework.png)

[放大矢量图](docs/Framework.svg) · [编辑 draw.io 源图](docs/Framework.drawio)

图 a 表示模块归属。Launcher GUI 集中呈现启动、版本检查和状态监控。Window Manager 提供客户区与窗口身份。Ext. Intf. 内部只有取帧与输入。Visual Processing 负责提取事实，Intelligent Agent 负责选动作和复核。

图 b 表示开发过程。接入初期，虚框内的读图和决策可以先由外部 Agent 示范。反复出现的场景逐步变成局部识别器、策略表和状态机。最终将外部调用缩小到养成方案、陌生队伍校准和异常复核。现有示例可完全离线运行，无需 API 密钥。

<a id="quickstart"></a>
## 快速开始

使用 Windows x64 和 CPython 3.13，在克隆后的仓库根目录打开 PowerShell。以下命令不需要启动游戏。

```powershell
py -3.13 -m venv .venv-capture
$py = ".\.venv-capture\Scripts\python.exe"
& $py -m pip install -r requirements-capture.txt
& $py -X utf8 -m scripts.check_models
& $py -X utf8 -m examples.demo
```

最后一行输出四个决策和两次查库结果。可以先看最后两行，同一队伍按原顺序出战时命中连招，调换槽位后得到 `NEEDS_CALIBRATION`。[逐步拆解示例](docs/Examples.md)

## 按游戏阅读

[四款游戏的实测配队与策略](docs/Teams.md)展示了队伍槽位、起手顺序和选本依据。例如，原神同一队伍在冰蚀 I 和 IV 采用不同轮换，绝区零则为单波和多波准备了两支队伍。完成上面的安装后，运行 `& $py -X utf8 -m examples.teams` 可以查看本地策略输出。

| 游戏 | 公开版能做什么 | 边界 |
|---|---|---|
| [崩坏：星穹铁道](docs/StarRail-Control-Flow.md) | [一键每日](docs/StarRail-Daily.md)、培养快照、助战、遗器判定与七日记录 | 部分周本、补充和恢复分支仅做了模拟 |
| [绝区零](docs/ZZZ-Control-Flow.md) | 本地非战斗每日、实战模拟和区域巡防执行器 | 首次手动核对选服，日常与养成分别运行 |
| [原神](docs/Genshin-Control-Flow.md) | 读取培养目标、模拟每日、指定秘境战斗与结算 | 圣遗物只给筛选建议，完整每日仍属模拟 |
| [鸣潮](docs/Wuthering-Control-Flow.md) | 读取目标、模拟每日、指定材料本轮换与结算 | 声骸交给游戏内方案，未覆盖全部副本 |

[动作游戏连招库](docs/Combat-Routines.md) · [原神和鸣潮的策略交接](docs/Field-Policy.md) · [星铁养成规则](docs/StarRail-Policy.md)

## 配置本机

运行 `& $py -m apps.launcher`，编辑目标游戏的 EXE 路径和显示器。随仓库分发的四份 [YAML](profiles/) 使用示例路径，GUI 的修改保存在本机 `.local/profiles/`。单屏可选择主屏验证启动，部分战斗执行器仅支持指定副屏。配置完成后先按[只读检查](docs/Ext-Intf.md)核对窗口、分辨率和权限。

**实机操作会占用前台，部分任务会消耗游戏资源或标记装备。** 请先确认游戏规则、安装版本、简体中文界面、1920×1080 客户区和策略适合自己的账号。安装后不会定时启动。请勿上传窗口截图、账号信息、日志或本机配置。参阅[运行与隐私](SECURITY.md)。

## 开发入口

- [组件台账](docs/Components.md)把七个模块映射到源码、当前能力和后续验收。
- [视觉处理](docs/Visual-Processing.md)说明不同游戏如何定义自己的观测数据。
- [贡献指南](CONTRIBUTING.md)给出添加游戏、连招和测试的最小步骤。

本项目为独立实验，与各游戏发行方无隶属关系。游戏名称用于说明兼容范围。图形排版参考 [figures4papers](https://github.com/ChenLiu-1996/figures4papers)，框架图与流程图源文件随文档提供。
