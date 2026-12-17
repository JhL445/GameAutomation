# 四款游戏的离线示例

## 从 VP 观测到 IA 控制模式

在装有项目依赖的 Python 上运行 `python -B -m examples.nodes`。[示例](../examples/nodes.py)直接构造合成观测，调用真实的游戏级策略与节点定位器。没有截图、历史数据集、账号或窗口依赖。

| 游戏与观测 | 进入的节点 | 控制模式 | 下一次读图 |
|---|---|---|---|
| 星铁 `BATTLE` | `C4.auto` | 周期 | L1 · 2 FPS |
| 鸣潮 `FIGHT` | `C4.fight` | 连续 | L1 · 24 FPS |
| 鸣潮 `CLEAR` 且存在宝箱方向 | `C4.seek` | 连续 | L1 · 10 FPS |
| 鸣潮 `CLEAR` 且已有交互提示 | `C4.interact` | 事件 | L2 · 3 FPS |
| 绝区零 `WORLD` | `daily.WORLD` | 事件 | L2 · 3 FPS |
| 绝区零 `DONE` 且四档已领 | `daily.DONE` | 事件 | L3 · 2 FPS |

同样的 `CLEAR` 在出现领取提示前后进入两个不同的节点。示例给出下次观测要求，未提交按键或支付操作。查阅[节点表](IA-Nodes.md)与[状态图](IA-States.md)可以看到对应的转移条件。

## 日常与连招

[返回首页](../README.md) · [实测阵容与养成决策](Teams.md) · [可运行源码](../examples/demo.py) · [接入新游戏](../CONTRIBUTING.md)

在仓库根目录运行。以下命令使用合成事实和随附策略，不启动游戏、不需要账号，也不写正式 Monitor。每段示例可以单独运行。

```powershell
$py = ".\.venv-capture\Scripts\python.exe"
& $py -X utf8 -m examples.demo
```

| 观察点 | 预期结果 | 原因 |
|---|---|---|
| 星铁的周一 | `RUN_ECHO_ONCE` | 模拟目标已不缺周本材料，核验第一行和支付明细后只建议打一场 |
| 绝区零的 100 活跃度页 | `go_coffee` | 读取已训练策略，返回意图和按钮位置，尚未绑定窗口 |
| 原神与鸣潮 | 两条 `finish`，各自 `simulated_cost=120` | 模拟器逐步提供挑战、结算与领取证据 |
| 另一次独立查库 | `genshin.ice.iv.v1` 和 `NEEDS_CALIBRATION` | 队员相同但槽位不同，原连招不能直接复用 |

养成策略可提出尚未实测的关卡。示例最后单独使用已登记的关卡查库，前两条模拟结果不能证明建议关卡已能自动通关。

## 从画面事实走到决策

[观测样例](examples/starrail-observations.json)包含两个虚构情境。加载时返回 `WAIT`，出现可领取字样时报告可见任务。领取按钮存在和奖励已到账是两个条件。将第二个对象的任务进度改成 0，逻辑会发现它与按钮冲突并要求复核。

```powershell
$py = ".\.venv-capture\Scripts\python.exe"
& $py -X utf8 -m scripts.review_daily docs/examples/starrail-observations.json
& $py -X utf8 -m apps.starrail docs/examples/starrail-policy.json --at 2026-12-14T12:00:00+08:00 --dry-run
```

绝区零使用单独的 [Reading](../visual_processing/games/zzz.py) 和 [Policy](../apps/zzz/agent.py)。以下代码展示了没有足够证据时策略如何等待。

```python
import json
from apps.zzz.agent import Policy
from visual_processing.games.zzz import Reading
from visual_processing.weights import MODELS

rules = json.loads((MODELS / "zzz/daily.json").read_text(encoding="utf8"))["rules"]
agent = Policy(rules)
assert agent.decide(Reading("UNKNOWN", 0.0, {})) is None
next_action = agent.decide(Reading("DAILY_START", 1.0, {"engagement": 100}))
assert next_action.intent == "go_coffee"
```

## 让异常中断流程

```powershell
$py = ".\.venv-capture\Scripts\python.exe"
& $py -X utf8 -m scripts.simulate_field genshin --scenario bag_full
& $py -X utf8 -m scripts.simulate_field wuthering --scenario bad_settlement
& $py -X utf8 -m scripts.simulate_field genshin --scenario external --example
```

前两项分别在 `bag_full` 和 `unverified_settlement` 停止。最后一项只打印模拟输入。保存为 UTF-8 后可用 `--input 文件路径` 传回，改一项余额或结算批次，观察 `stop`、`events` 和 `spent` 如何变化。更多情境见[策略接口](Field-Policy.md)。
