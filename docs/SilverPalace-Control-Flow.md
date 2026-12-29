# 白银之城 · 城中漫游与历练

[游戏指南](../skills/silverpalace/SKILL.md) · [节点与采样](IA-Nodes.md#白银之城) · [可编辑源图](hsm/SilverPalace-00.drawio) · [专属上下文](../apps/silverpalace/ext_context.json)

![城中漫游与历练](hsm/SilverPalace-00.svg)

## 三个入口

| 入口 | 输入和职责 | 终点 |
|---|---|---|
| [示范回放](../scripts/silverpalace_replay.py) | 按采集顺序读本地观测，输出 VP 字段和 LA 意图。默认不调用外部模型 | 给缺少证据的步骤留出复核位置 |
| [无消耗练习](../scripts/silverpalace_practice.py) | 识别关卡、接近敌人、战斗和寻找发光点。只有明确选择外部协助时才请求专属通道 | 两帧确认 F 与领取奖励提示，停止输入 |
| [独立每日](../scripts/silverpalace_daily.py) | 明确授权后指定模型目录和精力上限，按任务缺口逐场核算 | 核对足迹、各档奖励和侦探行令，记录未决项 |

白银之城使用独立的实验入口，默认五款游戏的每日队列保持原范围。公开版提供[安装路径示例](../profiles/silverpalace.yaml)，实际路径放在本地覆盖配置中。运行需要自行校准视觉模板和动作参数，仓库不包含实机样本或个人模型。

## 如何判定进度

1. [视觉处理](../visual_processing/games/silverpalace.py)分别确认标题、加载、月卡卡面、领取回执和大世界。检查待办事项时，区分城中漫游、历练、信箱与限时活动。角标只用于辅助定位。
2. [规划器](../apps/silverpalace/daily.py)核对足迹缺口、已领取档位、地产收益、精力和单价。空闲行程单独读取。记录历练页的培养目标和选中关卡，二者需独立核实。
3. [战斗控制](../apps/silverpalace/combat.py)先接近目标。热能充足时长按 E，消耗后用普攻回充。绝技就绪才考虑 Q，变身期间根据重击提示长按普攻，退出变身后恢复热能循环。
4. [控制器](../apps/silverpalace/circuit.py)按发光点方向转镜和接近。满足[反向纠偏条件](Reward-Tracking.md)才短退。看到标记仅说明目标可定位，停稳后还需要交互提示。
5. 每日进入结算后检查倍率、奖励回执、余额和累计消耗。未确认支付时通过[独立复核](../apps/silverpalace/audit.py)核账。没有扣费证据时不能盲目重发，也不能把重登后遗留的奖励点计为新通关。

## 异常接回和验证范围

专属通道使用 `claude-ga sp`。先在本地配置中明确允许相应模式。请求类型、可读帧及允许的操作见[委派接口](../apps/silverpalace/delegation.py)。未打开支付页且没有未决支付时可以重新寻点。若账目未明，保留现场证据。

历史演示覆盖战斗、重挑和足迹奖励。无消耗练习与每日核账分段测试过，完整流程仍待一次不中断的验收。公开测试使用合成场景，既不启动游戏，也不要求用户提供原录像。

~~~powershell
python -B -m unittest tests.test_silverpalace tests.test_silverpalace_practice tests.test_silverpalace_daily tests.test_sp_circuit
~~~
