# Visual Interface 共享帧缓存

<a id="共享帧缓存"></a>

## 共享帧缓存

[ObservationStream](../visual_processing/stream.py) 与 [LatestStream](../ext_intf/stream.py) 在各自的采集会话中先发布原帧，再执行识别。只在流开启期间按 IA 设定的频率采集，VP 较慢时实际频率可能更低。单次调用 `VisualInterface` 默认不留历史。指定 `shared=True` 可缓存每次 `capture()` 的结果，不会额外启动采集线程。

[FrameReader](../ext_intf/frame_buffer.py) 通过 `stream.frames` 访问。所有读者可独立读取同一帧，不会取走 IA 的 `take()` 结果。返回的像素为只读副本，帧保留源时间戳 `captured_ns` 和 `frame_id`，去除输入许可与安全控制器。

| 读取方法 | 结果 |
|---|---|
| `get_latest_frame()` | 最新有效帧 |
| `get_frame(frame_id)`、`get_recent_frames(n)` | 指定帧，或按时间正序的最近 n 帧 |
| `get_frame_after(t, timeout=0, latest=False)` | 采集时间严格晚于 t 的最早帧，`latest=True` 时选最新帧。超时或无可用帧抛出 `LookupError`。 |
| `get_latest_observation()` | VP 流最近完成的场景、级别、事实及异常副本。可能落后于最新画面，按帧号对齐，没有结果时返回 `None`。 |
| `window_at(frame)` | 取出该决策的依据帧和缓存中紧邻的上一张帧，封装为只读 `FrameWindow`。不会加入触发时刻之后的画面。 |

同步菜单流程也可以使用 `FrameCapture(..., shared=True)`。生产端返回的 `frame.frames` 弱引用同一缓存，避免保留一帧时把整段历史一起保留。只要调用者持有已提取的 `FrameWindow`，就能在退出页面后核对该次判断。它不再访问采集源，也无法用于输入。

默认保留至多 12 帧、96 MiB 像素、6 秒。达到任一限制就淘汰最早的帧，实际时长还受分辨率、帧率影响。实机用采集时钟，回放用最新已发布帧的时间。会话之间不共享，观测到失焦、最小化、布局变化或采集失败会清空旧帧，关闭流后不能再读。原始缓存只在内存中，数据集仍由独立的记录器按节点筛选。

外部 Agent 通过 [Channels 读图接口](Claude-Channels.md#请求内容与读图权限)按请求查看裁剪预览。没有活动窗口的启动规划仍使用 Monitor 快照。

[只读缓存测试](../tests/test_frame_buffer.py) · [协议测试](../tests/test_claude_transport.py)
