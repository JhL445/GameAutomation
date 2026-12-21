# 视觉处理与本地决策

IA 决定[读取等级和频率](Visual-Stream.md)。系统界面优先完整读取，目标为 L3、每秒两帧。实时战斗和找目标从 L1 起步。[战后追踪](../apps/field_tracking.py)在目标丢失时逐级复查，重新看到交互提示后回到 L3。换档重读同一帧不会增加独立证据。

[五款游戏的分级观测](Visual-Levels.md)按 IA 要求在 L3 运行[文字识别](L3-OCR-Replay.md)，原始观测不会直接授予输入权限。

[接口](Ext-Intf.md) · [权重说明](../models/README.md) · [运行示例](Examples.md)

## 分级观测

五款游戏已接入 [VP v2](Visual-Levels.md)。适配器返回场景、读数、坐标和证据质量。[各游戏 IA](Local-Control.md)结合当前任务与历史选择观测档位与频率。[原神与异环](Field-Nodes.md)保留各自的读取规则和字段。

[持续读图](Visual-Stream.md) · [置信度与 OOD](Visual-Quality.md) · [字段可用性与本地复核](Visual-Handlers.md) · [实机联测](Visual-Live.md) · [状态机](IA-States.md)

窗口、取帧和安全检查是共享能力。不同游戏拥有自己的场景定义、视觉特征、任务状态机和决策策略。识别阶段只描述可见事实。是否行动还取决于任务状态、用户授权、预算和前一次操作的反馈。

| 游戏 | 识别入口 | 提供给决策层的信息 |
|---|---|---|
| 星铁 | [VisualProcessor](../visual_processing/processor.py) | [结构化观测](StarRail-Observations.md)，包括可见任务、面板、装备和状态 |
| 绝区零 | [日常](../visual_processing/games/zzz.py)、[模拟](../visual_processing/games/zzz_simulator.py)、[巡防](../visual_processing/games/zzz_patrol.py) | 场景、活跃度、槽位、起手资源、结算提示和可验证的驱动盘属性 |
| 原神 | [秘境与每日](../visual_processing/games/genshin.py)、[培养页](../visual_processing/games/training.py) | 已知目标、任务、难度、队伍和结果 |
| 鸣潮 | [材料本与每日](../visual_processing/games/wuthering.py) | 已知目标、队伍、变身和奖励状态。声骸使用游戏内管理 |
| 异环 | [识别器](../visual_processing/games/nte.py)、[培养信息](../visual_processing/games/nte_growth.py) | 登录与日常状态、材料、通关、纪念品提示与结算 |

## 读取一个窗口

下例要求已配置并打开星铁，只读取一次。需要连续采集时在循环外复用 `VisualProcessor` 和采集会话。

```python
import asyncio
from ext_intf import VisualInterface, load_profile
from visual_processing import VisualProcessor
from visual_processing.weights import MODELS

rail = MODELS / "starrail"
processor = VisualProcessor(model=rail / "relic-v1.npz", guide=rail / "guide-v2.npz")
with VisualInterface(load_profile("starrail"), fps=2) as camera:
    frame = camera.capture()
    data = asyncio.run(processor.metadata(frame, brief=True))
    print(data["scene"], data["issues"])
```

`VisualInterface.capture()` 返回客户区帧。日常通常使用低频采样，连续战斗可使用 [LatestStream](../ext_intf/stream.py) 提供最新帧。跨界面时需要等待预期状态，不能把像素变化直接当作操作成功。

## 从示范到局部模型

1. 先让熟悉任务的人或外部 Agent 指出决定动作的最小证据。例如“同一队伍并且难度正确”需要分别验证角色、顺序和关卡。
2. 给每个游戏定义缺失值与冲突处理。学习模板时保留其他队伍、禁用状态和部分遮挡等反例。不同批次用于训练和独立验证。
3. 将可重复的判断转成规则、分类器或局部匹配核，保留证据不足时的等待分支。优先统计误操作、误拒识与停止原因。
4. 通过离线检查后再做授权实机校准。局部识别成功、通关、奖励到账和每日完成需要分别核验，不能相互替代。
