# 扩展 GameAutomation

[模块索引](docs/Components.md) · [数据与运行边界](SECURITY.md) · [离线示例](docs/Examples.md)

## 添加一个游戏

按需要接入接口。仅启动游戏只需配置 Profile，无需提供完整的战斗和养成模块。

1. 在 Launcher 中新增配置。确认本机路径、模式、窗口类和显示器。若提交新模板，将 EXE 路径替换为 `C:\Example\...`，并更新配置集测试。
2. 在 `visual_processing/games/` 定义该游戏的观测对象与拒识条件。输入为已有帧或像素，识别器不拥有窗口。不要为套用星铁的字段而编造默认事实。
3. 在 `apps/<game>/` 把观测变为可单测的下一步意图。分开保存低频策略与高频状态机。先接入只读或模拟路径，显式区分未观察、不能执行和任务完成。
4. 采用与原神、鸣潮类似的路线时，实现 [FieldGame](apps/field_game.py) 的版本读取和导航定义，再注册到 GAMES。只有共用状态机的游戏才接入该适配器。独立流程可参考[绝区零](apps/zzz/agent.py)。
5. 引入控制时核对目标窗口、前台、输入白名单、动作预算与下一帧验证。新游戏不能只改 ID 就获得已有游戏的输入权限。受限助手与 Python 两侧都要复核。
6. 补充代表成功、歧义、过期、错误版本和操作未生效的测试。提交适配范围、失效条件和流程图，说明哪些分支只做过模拟。

为游戏建立 `skills/<game>/SKILL.md`，在 [AGENTS.md](AGENTS.md) 添加入口。写明完成条件、易混状态、恢复边界、验证范围和可离线执行的命令。链接本游戏的节点、`ext_context.json` 与开发记录。每次复盘按证据更新，运行 `python -B -m scripts.lint_agents` 检查入口及链接。

## 给现有游戏扩展连招

[ComboLibrary](apps/combo_library.py) 用不可变的 Battle 作为键。先在自己的目录里验证匹配，不修改进程全局状态。

```python
from dataclasses import replace
from apps.combo_library import CATALOG, ComboLibrary, Unavailable

record = next(c for c in CATALOG if c.id == "genshin.ice.i.v1")
library = ComboLibrary([record])
assert library.select(record.battle) == record
try:
    library.select(replace(record.battle, version="unknown"))
except Unavailable as error:
    assert error.code == "NEEDS_CALIBRATION"
```

新动作放在 [combo_data.py](apps/combo_data.py)。未核准条目必须设置 `approved=False`，先验证槽位转换、延迟、通关停止及有限纠错。实机校准后再启用。不要提交用于验证的个人历史文件。

## 离线质量检查

Windows x64、Python 3.13，在项目根目录运行。安装步骤首次执行一次。

```powershell
py -3.13 -m venv .venv-capture
$py = ".\.venv-capture\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt
& $py -m ruff check .
& $py -m ruff format --check .
& $py -m scripts.lint_agents
& $py -m scripts.check_public
& $py -m scripts.check_models
& $py -X utf8 -m examples.demo
& $py -X utf8 -m examples.teams
& $py -B -X utf8 -m unittest discover -s tests
```

[Windows 工作流](.github/workflows/check.yml)运行相同检查。测试禁止依赖已安装游戏、私人样本或管理员权限。模型文件变更另见[模型约定](models/README.md)。
