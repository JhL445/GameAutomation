# 按当前任务处理视觉异常

同一张图上的信息可以分别使用。例如星铁任务卡的小字模糊时，查询总活跃度仍可继续。若当前任务是核对这张卡的奖励，IA 必须取得可靠读数。**部分可用只限于列明的观测字段。领奖、消耗资源、锁定或弃置装备仍须满足原控制器的全部条件。**

[持续观测实机联测](Visual-Live.md)在任务层分开记录单帧判断、本地重试和实际送审。下表中的通用观测流策略适用于单独的 StreamReviewer。联测按启动和菜单分别计数。

## 识别和决策

[VP v2](Visual-Levels.md)报告可见事实、候选、置信度和问题。[星铁 IA](../apps/starrail/vision_policy.py)和[鸣潮 IA](../apps/wuthering/vision_policy.py)分别判断当前任务所需的证据，并决定下一帧的读取级别。该路径已接入单帧评估与[持续观测](Visual-Stream.md)，未替换五款游戏正式每日执行器。

| 当前证据 | 本地处理 | 对调用方的约束 |
|---|---|---|
| 场景可信，只有非关键字段读不清 | 只允许游戏策略明确列出的 `partial` 情形 | 只读 `decision.usable_facts(obs)`。保留原始 `issues` 和 `deferred_issues`，不沿用按钮或旧读数 |
| 当前请求的字段缺失或矛盾 | `upgrade` 逐级重读，最高 L3 | 必须保留全部请求字段，读不到就 `review` |
| 识别到页面过渡、闪光或升级动画 | `wait` 等新帧 | 不根据背景推断奖励是否已领。连续等待默认 12 秒后转复核 |
| 位置、布局、费用、遗器状态等关键证据有冲突 | 按策略升档，仍有歧义就 `review` | 连续流在相同问题出现两次后写入本机复核队列。单帧评估本身不写盘 |
| 全部需要的观测可信 | `accept` 交给任务逻辑 | 只完成观测判断，不能代替输入前校验和操作后复核 |

场景低置信或出现未解释的 OOD 原因时，不能用非关键字段白名单取得 `partial`。黑屏、启动提示或战斗 HUD 只有过渡证据时，场景仍可为 `UNKNOWN`。等待超时覆盖这些情况。费用或领取状态不能用任务名称、历史读数或页面模板里的旧数值填补。

### 星铁

- [星铁 VP](../visual_processing/levels/starrail.py)在需要读取菜单时加载数字模型，消除先访问遗器页才读得出勋礼等级的顺序依赖。`HONOR_TAB` 仅核对页签，`HONOR_PROGRESS` 还要求等级、经验和周经验。勋礼升级动画期间清空底层事实和按钮并等待。
- `DAILY_PROGRESS` 核对总活跃度及已领、可领里程碑。已达档位必须完整覆盖且互不重复。奖励发光时暂停，其他无法解释的里程碑缺失继续复核。任务卡奖励数字首次读不出时，L3 用两个裁剪区域重读，两个结果都有效且一致才恢复读数。读数冲突优先于局部放行。
- 只有世界区域读数可信时才可跳过延迟数字。明确要求任务卡时，不能用总进度代替任务卡。

### 鸣潮

- 培养页新增目标姓名字段 `target_name`。已确认材料组但库存模板不匹配时，改用分区 OCR 核对四个分数。材料读数未核实且姓名可信，只允许独立读取姓名。要求完整 `target` 时仍须复核。

- [鸣潮 VP](../visual_processing/levels/wuthering.py)用指南标题位置、卡片和活跃度图标的可见程度区分展开动画与未知页。标题出现但内容未就绪时，IA 等新帧。稳定页面的活跃度失败仍须核实。
- 波片任务的标题可独立定位计数区域，不从模板继承完成状态或奖励。波片进度、击败数读不清时，只有高置信的总活跃度可以单独返回。`DAILY_PROGRESS` 只读总活跃度。
- `REWARD_COST` 要求当前波片、上限、单次和双倍费用。后备波片需要完整 L3。余额和价格未知时暂停相关判断。战斗的槽位、目标点和交互提示仍按原策略处理。

## 开发接入

```python
from pathlib import Path
from apps.starrail import vision_policy as ia
from apps.vision_events import VisionEvents
from apps.vision_review import ReviewInbox, StreamReviewer
from visual_processing.stream import ObservationStream


def watch_daily(profile, stop, run: Path):
    events = VisionEvents(run / "observations")  # 每次实验用新的目录
    reviewer = StreamReviewer(ReviewInbox(run / "inbox"), events=events)
    with ObservationStream(profile, ia) as stream:
        stream.request(ia.DAILY_PROGRESS, follow_upgrades=True)
        while not stop.is_set():
            item = stream.take(timeout=5)
            case = reviewer.consume(item, handling={"intent": "read_daily_progress"})
            if case:
                return {"needs_review": case}
            if item.decision.kind in ("accept", "partial"):
                return item.decision.usable_facts(item.observation)
```

`follow_upgrades=True` 允许 IA 在下一张新图上短暂升档，处理后回到本任务的档位。默认显式请求固定档位。`stream.request(None)` 恢复自动调度。切换任务会作废未消费的旧结果。单帧可使用 `assess_frame(processor, ia, frame, start=ia.DAILY_PROGRESS)`。同一帧只能重读，等待动画必须另取新帧。

### 留下能用于训练的证据

[VisionEvents](../apps/vision_events.py)只在开发时显式开启，由消费端记录。记录里有游戏、会话、帧来源、请求字段、识别证据、IA 判断、可用字段和处理上下文。调用方用 `handling` 传入实际意图、回执、后续帧引用和结果。没有后续证据时保留未知。外部复核由 [ReviewInbox](Visual-Quality.md) 单独保存，不向外发送图像。

- 实机选中的观测写入可回放的 `observation.json` 和原图。已经交给复核队列的帧引用案例编号。回放传入加载器核过的 `trace_sha256`，复用原图。
- 相邻相同状态合并。场景、任务、读取路线、问题、关键事实、控制决策或结果改变都保留。未请求的延迟与倒计时抖动不触发新事件。未知画面还检查缩略图差异。合并只减少新产生的记录，旧动作链独立保留。
- 私有回放目录中的 `frame.ref.json` 指向经过摘要验证的星铁原图。用 `inbox.image_path(case)` 解析所在位置，`inbox.request(case)` 核验。导出文件的 `image` 相对该文件所在目录解析。原图、外部标注与当前推断分别保存。模拟遮挡只写变换参数，不扩充真实 GT。

## 2026-12-16 离线回归

本轮使用已看过的国服截图，未启动游戏。下表比较相同帧、相同完整 L3 请求的单帧决定。`review` 表示当前帧需要复核，实际持续流还会去除短时抖动。246 张按原图 SHA 去重，包含旧的页面模板参考帧和开发数据。样本集中选择了问题页面，不能据此估算日常运行的外部调用率。

| 游戏 | 帧数 | 改动前 review | 改动后 accept | wait | review |
|---|---:|---:|---:|---:|---:|
| 星铁 | 111 | 41 | 107 | 4 | 0 |
| 鸣潮 | 135 | 14 | 121 | 12 | 2 |

- 62 项人工复阅的局部事实或预期处理均吻合。星铁 35 张恢复勋礼等级，4 张任务奖励重读为 +100。勋礼升级和里程碑发光各有一段缺少后续帧，无法证明已恢复。
- 鸣潮 4 段打开指南的 18 帧连续回放中，2 张证据不足的单帧在任务流里先升档。12 张等待帧之后均有同会话读数，4 次最终读到 0、20、20、30。没有触发外部复核。此处验证读图恢复，未执行游戏输入。
- 另对旧版从 L1 起步的 310 张回归样本复查，279 张接受，25 张等待，6 张仍需复核。5 张战斗演出没有充分界面证据，1 张遗器状态不明。已标注检查项中没有发现错误接受。与上表有交集，不相加。
- 另做 187 次局部遮挡。73 次非关键字段缺失只允许受限事实，114 次关键字段缺失停止相关判断。明确请求被遮字段的 187 次均转复核。首次试验发现 10 张鸣潮波片任务模板随数字消失而漏报，补独立标题定位后复测通过，还多定位到一张 0/180 的图。

### IA 只要求当前字段时的耗时

同一处理器先完整读取，再按任务读取。表中为 VP 处理时间中位数，含可能的重读。未包括采集、排队、落盘、输入或等待新帧。151 次核对要求的字段与处理结果一致。这是两种读法之间的比较，不能当成 151 个独立人工标注。

| 任务 | 帧数 | 完整 L3 | 任务 L2 |
|---|---:|---:|---:|
| 星铁每日进度 | 24 | 81.84 ms | 11.08 ms |
| 星铁勋礼页签 | 39 | 42.97 ms | 6.17 ms |
| 鸣潮每日活跃度 | 78 | 21.18 ms | 16.25 ms |
| 鸣潮领取费用与当前余额 | 10 | 20.30 ms | 16.19 ms |

### 事件合并结果

本轮 246 帧形成 195 条观测事件，合并 51 条连续重复项。128 条事件有关联的历史决策。原始记录仅用于内部开发。
