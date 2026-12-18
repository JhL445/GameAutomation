# 异环开发入口

[主状态机](../../docs/IA-States.md#异环) · [观测和恢复](../../docs/Field-Nodes.md#异环) · [节点配置](nodes.py) · [分级识别](../../visual_processing/levels/nte.py)

[开发状态](../../docs/Development.md#nte) · [任务图](../../docs/NTE-Control-Flow.md) · [保底策略](../../docs/Daily-Fallback.md)

- [会话](session.py)负责登录过程、重连和目标窗口。[每日](agent.py)核实活跃、领奖和副本进度。
- [读图](../../visual_processing/games/nte.py)和[培养信息](../../visual_processing/games/nte_growth.py)提供当前证据。[策略](strategy.py)根据已确认的目标与材料缺口选择方案。
- [战斗](battle.py)依据配队和副本选择已校准的连招，结束后确认纪念品并接近。[补给](refill.py)核对资源类型和变化。
- [每日脚本](../../scripts/nte_daily.py)包含实机操作。此分支仅附示例安装路径，游戏原图与本地标定未发布。建议先使用合成测试。

```powershell
python -B -m unittest tests.test_nte tests.test_nte_growth tests.test_nte_navigation
```
