# 异环每日执行器

国服 1.5.14 为原始副本校准版本。1.6.8 已分段实测从活动签到、城市任务、推荐卡带到赏令免费等级奖励。见[联测复盘](../../docs/Development.md) · [流程图与规则](../../docs/NTE-Control-Flow.md) · [开发记录](../../docs/Development.md#nte) · [连招库](../../docs/Combat-Routines.md)

## 城市与推荐卡带

优先培养目标的推荐卡带本。候选不足时 Ext Agent 可联网补充，选本时一并给出主套和伴生套的词条策略。LA 每批核账后核对新掉落，详情或策略不全的保持原状。展馆回放已覆盖 1.6.8、1.6.9 两版结算槽位，详情标记还需实测。

1.6.9 已分段完成每日和退出。版本变化沿用已有识别与连招，按界面、关卡和队伍确认是否适用。异常时，Ext Agent 可以直接裁定本次开放的导航节点，随后本地执行下一步并核实结果。见[恢复协议](../../docs/IA-Recovery.md#delegation)和[现场复盘](../../docs/Development.md#nte)。

见[状态机](../../docs/hsm/NTE-00.svg)、[执行边界](../../docs/NTE-Control-Flow.md)和[分段实测记录](../../docs/Development.md#nte)。当前只在一套配队及雕塑展馆 VI 完成新流程。私人回放和账号状态不随源码发布。

## 运行

从仓库根目录执行。需要 Windows 采集环境、中英文 OCR 和本机的示范图。以下命令均离线，第一条只显示保底关卡与预算。

~~~powershell
$py = '.\.venv-capture\Scripts\python.exe'
& $py -B -m scripts.nte_daily
~~~

明确增加 `--execute` 才会通过官方启动器启动游戏、抢占前台并操作。每个账号固定一个不同的本机别名。没有外部方案时先查成功历史，无可用记录时固定刷硬币记 VI。只做单场小心鸽子 VII 实验可用 `--trial-dove --execute`，独立保存记录，仅结算 40 点。

~~~powershell
& $py -B -m scripts.nte_daily --execute --account local
~~~

可选参数 `--plan <本地 JSON 文件>` 接收外部 Agent 的当天方案。下例日期按国服 05:00 换日，实际运行需与目标页及游戏日一致。费用是单份费用。只接受已校准的关卡和本地规则版本。

~~~json
{
  "game": "nte", "version": "1.5.14", "account": "local", "day": "2026-12-16",
  "target": "曳尔沐", "stage": "小心鸽子", "level": "VII", "cost": 40, "rules": "nte-1"
}
~~~

## 单场实测与回放

在大世界进入探索指南，从目标材料页前往小心鸽子 VII。当前角色必须已标定且仍缺橄榄枝。训练用单场入口不受正式每日已完成标记影响，会实际消耗 40 点本性像素，不足时按补给策略补足。

~~~powershell
& $py -B -m scripts.nte_daily --trial-dove --execute
$run = Get-Content -Raw -Encoding utf8 state/nte/dove/latest.json | ConvertFrom-Json
~~~

回放从打开指南开始，逐步核对动作、同一会话中的相邻帧、输入回执、结算支出与返回世界。登录阶段单独验收。遇到中途接管、记录缺失或未核实的付款，不能把该段算作连续通过。

## 模块与恢复

- [视觉](../../visual_processing/games/nte_growth.py)与[交互](live.py)核对签到、目标、库存、关卡和卡带。未知情形留待复核。
- [策略](strategy.py)只决定副本和筛选。[每日](agent.py)控制预算，[补给](refill.py)优先备用，[战斗](battle.py)按队伍匹配连招。[会话](session.py)检查窗口、焦点、两帧证据和输入回执。
- [实机入口](../../scripts/nte_daily.py)将目标、方案来源、余额、支出和复核原因写入 `state/nte/latest.json`。如果 `pending` 非空，先核对游戏内实际结果，保留原记录并归档后再恢复。满包时需自行腾出空幕空间。勿直接反复运行。
- 同日已完成和刷新后从零开始分开验证。当前没有通用的部分进度续跑，也未验证可领取的签到或赏令等级奖励。
