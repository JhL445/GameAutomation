# 星铁画面元数据 v1

[通用格式](observation-v1.schema.json) · [星铁约束](starrail-observation-v1.schema.json) · [两个合成情境](examples/starrail-observations.json) · [使用示例](Examples.md)

[提取器](../visual_processing/games/starrail.py)和[每日实训布局](../visual_processing/games/starrail_daily.py)负责读取可见事实，[示例规则](../scripts/review_daily.py)负责解释。模型输入与调用示例见[视觉处理](Visual-Processing.md)。

## 只读检查

打开并配置目标游戏后，在仓库根目录执行。默认返回一个对象，成功时 `state` 为 `OBSERVED`，每帧结果在 `observations` 数组内。加 `--stream` 后按帧输出。成功采集也可能得到 `UNKNOWN`。

~~~powershell
.\.venv-capture\Scripts\python.exe -m ext_intf observe starrail
.\.venv-capture\Scripts\python.exe -m ext_intf observe starrail --brief --fps 2 --count 3
.\.venv-capture\Scripts\python.exe -m ext_intf observe starrail --evidence
~~~

## 观测约定

| 字段 | 含义 |
|---|---|
| `schema` | `gameautomation.observation.v1`。允许补充字段，旧使用方可忽略未知字段 |
| `game_schema` | `starrail.observation.v1`。星铁场景、数值、标签和任务定义独立演进 |
| `source` | 会话、帧号、窗口、焦点、客户区、DPI、采集时钟。时间戳为本机单调时钟纳秒，非日期。帧号只在同一会话中比较 |
| `scene` | `ENTRY`、`LOADING`、`WORLD`、`PHONE`、`DAILY_TRAINING`、`UNKNOWN`。只描述当前单帧 |
| `status` | `ok`、`partial`、`loading`、`unknown`。无法判定时查 `issues`。缺失值不当作 0 |
| `detail` | `brief` 只读定位场景所需信息和地点或等级，`full` 追加任务、可见标签等细节 |
| `facts` | 结构化数值和文本。不同场景提供不同字段。奖励活跃度、任务进度、已到账活跃度分别保存 |
| `elements` | 可见标签、标记和客户区框。矩形为物理像素，左上包含、右下排除。红点只表示可见提示，文字框也不保证可点击 |
| `elapsed_ms` | 单帧解析耗时，排除采集等待和复用的 OCR 引擎初始化 |
| `evidence` | `--evidence` 返回 OCR 原文、区域、参数、文字框和局部图像判据。`--verbose` 存档始终包含识别依据 |

任务卡只记录完整可见项。卡片顺序是当前画面从左到右的顺序，不能作为跨帧任务 ID。`clipped_card_visible=true` 表示边缘有半张卡，即使为假也不能据此断定已读完整个列表。`status_text` 保留“进行中”等状态，只有明确看到“领取”或“前往”时才填入 `button`。声明一个按钮存在不代表用户已授权操作。
