# VP 置信度、未知画面与 IA 复核

目标是在常见画面上快速给出可信信息，在画面证据不足时保留问题，让各游戏的 IA 决定是否细读、等待或者请外部 Agent 复核。这一版在星铁、鸣潮的 [VP v2](Visual-Levels.md) 和[观测流](Visual-Stream.md)上完成离线验证，另有[实机联测记录](Visual-Live.md)。原每日执行器尚未迁移。

## VP 给出哪些证据

[Confidence](../visual_processing/levels/confidence.py) 给每帧的 `quality` 增加四项。场景级别和单项事实分别评价，避免一个图标的误报使整张战斗画面失效。

| 字段 | 解释 |
|---|---|
| `confidence.scene` | high 表示通过当前路径的识别检查，medium 表示接近边界，low 表示有冲突，unknown 表示缺少可确认场景 |
| `confidence.fields` | 给已评估的关键字段单独标档。未列出的字段没有单独评级。关键字段为空或有问题时仍需检查 `issues` |
| `confidence.scores` | 原始相似度、跨类别差距、局部模板相关性等。各信号的尺度不同 |
| `ood` | `suspected` 和 `reasons` 表达当前识别器无法解释画面的原因。信息不足、布局矛盾、训练未覆盖的页面和过场都可能触发 |
| `candidates` | 快速场景索引、可选神经网络的原始输出。包括候选类别、softmax、第一与第二名差距或检测峰值 |
| `rejected` | 记录被局部证据或场景约束排除的候选。局部候选被排除并不必然触发场景级 OOD |

档位是基于证据的等级。未做统计概率校准，不能把 `high` 理解为特定百分比。首次误判时，四张已装备遗器的 CNN softmax 全部超过 0.999，登录异常被误判为普通确认框时也有 0.9998。模型对已知类别的偏好无法证明当前帧属于其中任何一类。

星铁的一张已装备遗器图在 L1 的精简结果如下。IA 随后要求 L2 核对标题与部位，得到 `EQUIPPED_RELIC`，再读 L3。只有 VP 处理当前档位，所有升档选择都在应用层。

```json
{
  "level": "L1",
  "scene": "UNKNOWN",
  "quality": {
    "confidence": {"scene": "unknown", "scores": {"cosine": 0.9762}},
    "candidates": {"index": "RELIC", "scene": {"label": "RELIC", "softmax": 0.99942}},
    "ood": {"suspected": true, "reasons": ["drop_layout_missing"]},
    "rejected": {"scene": "not_confirmed_by_layout_or_index"}
  }
}
```

- [星铁 VP](../visual_processing/levels/starrail.py)综合索引相似度与类别差距。新掉落还要求五星、等级和主值布局成立。培养推荐正文空白、登录弹窗或缺少加载提示时，L1 保留未知状态。L3 在没有其他可靠锚点时检查健康提示或与训练集中至少两张加载图相似的背景。背景只说明可能处于过场。
- [鸣潮 VP](../visual_processing/levels/wuthering.py)分别检查战斗计时、队伍栏和通关提示。仅在通关后允许出现领奖目标。独立检测器与模板中心差距超过 12 像素时清除矛盾位置。无图标不能推出周围没有目标。活跃度沿用多次 OCR 一致性检查。100 是最后一档的门槛，允许显示值超过 100，声称已完成却读到不足 100 仍视为冲突。活动总览统一为 `EVENTS`，已识别的侧栏勾选只记录 `checked_campaign_badges`，不据此宣称当天已签到。
- [CNN 候选](../visual_processing/levels/candidates.py)可选。使用 OpenCV DNN 在 L1 对原图重新推理，未启用时无需 PyTorch 或 ONNX 权重。实验刻意在战斗和菜单也运行宝箱检测器，以检查误报。正式选择仍依据独立的布局与模板证据。

## IA 决定是否升级

[星铁策略](../apps/starrail/vision_policy.py)优先核对装备身份与弹窗，[鸣潮策略](../apps/wuthering/vision_policy.py)区分战斗槽位、目标位置、费用与日常进度。`accept` 只代表这一次视觉读取结束。执行动作仍需核对当前任务、物品身份、资源、窗口状态和实际回执。

| IA 返回 | 后续 |
|---|---|
| `accept` | 交给本地任务逻辑，仍须检查所需字段是否完整 |
| `partial` | 只用 [当前任务允许的字段](Visual-Handlers.md)，由 `decision.usable_facts(obs)` 返回，原问题保留 |
| `upgrade` | IA 指定下一档、频率与字段。单帧评估在同一张图上重读，最多 L3。连续流在下一张新图上执行，显式请求可通过 `follow_upgrades=True` 允许临时升档 |
| `wait` | 保留未知或加载状态，等待新帧，不补发输入 |
| `review` | 本地达到当前识别上限，暂停依赖这项信息的动作。单帧实验直接记录，持续流先排除短暂波动 |

单帧使用 [assess_frame](../apps/vision_triage.py)。以下示例只做识别和本地留档。

```python
from pathlib import Path
from apps.starrail import vision_policy
from apps.vision_review import ReviewInbox, StreamReviewer
from apps.vision_triage import assess_frame
from visual_processing import VisualProcessor
from visual_processing.stream import ObservationStream

inbox = ReviewInbox(Path("traces/vision-review/run-01"))


async def inspect(processor, frame):
    result = await assess_frame(processor, vision_policy, frame)
    if result.decision.kind == "review":
        inbox.record(result)
    return result


def monitor(profile, stop):
    reviewer = StreamReviewer(inbox)
    with ObservationStream(profile, vision_policy) as stream:
        while not stop.is_set():
            item = stream.take(timeout=5)
            case_id = reviewer.consume(item)
            if case_id:
                return case_id
```

[复核队列](../apps/vision_review.py)由 IA 消费端显式启用。相同场景、任务字段及问题在不同帧上连续两次达到复核条件才提交。过场持续等待默认 12 秒才提交。升级的中间帧不增加次数。采集会话改变、时间断档超过 3 秒或恢复成功后重新计数，同一连续问题只提交一次。不能据此处理采集彻底中断，采集失败仍由原有安全检查报告。

每个案例的 `request.json` 保留来源、图像摘要、各档候选、拒判原因、IA 决策和最后一帧的事实。回放可关联原有动作日志，历史指令和标签不参与推理。`frame.png` 或经校验的 `frame.ref.json` 保留私有证据，通过 `inbox.image_path(case)` 找到原图。`label.json` 是单独的复核结果。文件接口允许 Codex、人工或其他外部 Agent 读取和填写。程序不自动联网、不上传图片，不把回复直接当作操作指令。无外部 Agent 时保留待办。正式输入前始终重新核实当前实机帧。

```powershell
python -m scripts.review_vision traces/vision-review/run-01 pending
python -m scripts.review_vision traces/vision-review/run-01 label $case $imageSha '{"scene":"DAILY","activity":120}' --by human --note '左下角显示 120'
python -m scripts.review_vision traces/vision-review/run-01 export training.jsonl
```

用待办的实际编号和图像摘要替换变量。导出前再次校验图片。未标注帧、错误摘要和操作指令不能写入训练标签。识别不出标记时单独写 `uncertain`，训练和执行均不能按未标记处理。导出均属开发材料，后续按采集场次和物品分组，排除已用于调试的图，再建立新盲测集。

## 2026-12-16 离线结果

按原始图像摘要去重共 310 张。逐帧实验故意从 L1 开始，验证每次升级是否由 IA 选择。对照标签在推理完成后用于打分。以下为修正后的开发回归，不代表用户日常遇到异常的比例。

| 样本 | 场景相符 | 本地接受 | 等待 | 需外部复核 |
|---|---:|---:|---:|---:|
| 星铁原 48 张与跨会话 52 张 | 100/100 | 94 | 6 | 0 |
| 鸣潮页面 52、战斗槽位 84、宝箱 33 | 169/169 | 169 | 0 | 0 |
| 另选星铁过场、战斗与菜单 | 26/34 | 9 | 13 | 12 |
| 另选鸣潮电台与活动列表 | 7/7 | 7 | 0 | 0 |
| 合计 | 302/310 | 279 | 19 | 12 |

场景相符包含正确保留 UNKNOWN 的反例。279 张接受结果中没有发现已标注场景或本档参与评分的已标注字段错误。并非每张图都有装备、按钮、数值等字段标签。补充组为看图标注的开发样本，同一会话和相似场景可能相关。场景相符、识别等待、动作成功分别衡量，本轮没有登录或控制游戏。

1. 星铁 100 张中 L1 标出 15 张可疑图，包含 TinyCNN 全部 8 张误判，其中 4 张已装备遗器、1 张指南分类页、1 张登录异常和 2 张过渡图。另 7 张 CNN 猜对但证据不足。鸣潮 33 个目标均定位到，84 张战斗负例出现 3 次 CNN 误报，均被通关条件拦下。另有 30 个非战斗页面的无关候选被排除。
2. 第一轮本地留下 5 张。Codex 查图确认 4 张星铁过场或提示，1 张鸣潮实际活跃度为 120。修正后四张保留 UNKNOWN 并等待，另一张读到 120。没有把复核答案写回预测。
3. 补充 41 张的初次回放中，鸣潮 4 张同一活动页被旧导航模板归入 MENU 或 SIGNIN，修正 VP 场景和侧栏事实后重新通过。星铁 8 张战斗特写仍返回未知，另有 2 张黑屏、1 张带通知的列车背景及 1 张遗器标记不清。这 12 张已逐张复核并留档，单帧算法遇到同类问题仍会请求复核。
4. 连续回放使用正常 IA 调度，星铁 18 帧达到 2、3 FPS，鸣潮 56 帧战斗段 23.69 FPS、寻宝段 9.96 FPS。鸣潮出现 3 次短时复核信号，均未达到持续提交条件。两条流未覆盖未读结果。没有测量 WGC、游戏前台负载与外部服务时延。

主样本每帧各次 VP 处理时间之和如下，单位为毫秒。排除读取文件、IA、保存证据和外部复核。仅单轮计时，未包含真实采集时延。

| 游戏 | 默认本地 P50 / P95 | 增加 CNN 对照 P50 / P95 |
|---|---:|---:|
| 星铁 | 4.77 / 75.89 | 5.28 / 81.93 |
| 鸣潮 | 2.29 / 21.57 | 6.91 / 24.68 |

## 离线检查

参考[合成测试](../tests/test_vision_quality.py)构造候选冲突、未知页面和字段缺失。外部复核的图片与答复留在本地。历史评测不随代码分发。
