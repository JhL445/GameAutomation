# 参考项目与实现对照

[返回 README](../README.md#references) · [组件台账](Components.md) · [交互接口](Ext-Intf.md)

这里按开发问题列出上游资料和本项目的实现入口。上游文件与许可链接固定到调研时阅读的提交，便于核对。运行时依赖版本以[依赖清单](../requirements-capture.txt)和[模型安装脚本](../scripts/setup_l3_ocr.py)为准。本仓库不附带这些项目的源码。

## 采集和识别用了什么？

| 项目 | 使用方式 | 本项目入口 |
|---|---|---|
| [windows-capture](https://github.com/NiiightmareXD/windows-capture) · [MIT](https://github.com/NiiightmareXD/windows-capture/blob/36d65d2ab74ac0423ff638a74a96615295a5bec9/LICENCE) | 采集环境安装 `windows-capture`。通过[窗口句柄和帧回调](https://github.com/NiiightmareXD/windows-capture/blob/36d65d2ab74ac0423ff638a74a96615295a5bec9/windows-capture-python/windows_capture/__init__.py#L187-L283)取得目标窗口画面和采样时间。在回调结束前复制像素，避免后续读到已复用的缓冲区。 | [窗口采集](../ext_intf/wgc.py) |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) · [Apache-2.0](https://github.com/RapidAI/RapidOCR/blob/0eef63ec6f4c73b61d94779a18aa9c164971bc4c/LICENSE) | 可选安装器从 `rapidocr==3.10.1` 的 wheel 中提取识别权重，校验权重的 SHA-256，预期摘要与[模型清单](https://github.com/RapidAI/RapidOCR/blob/0eef63ec6f4c73b61d94779a18aa9c164971bc4c/python/MODEL_LICENSES.md#L135)一致。也可以提供同一权重的本地文件。 | [权重安装](../scripts/setup_l3_ocr.py) |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) | [PP-OCRv6 small 识别模型](https://huggingface.co/PaddlePaddle/PP-OCRv6_small_rec_onnx)负责读取文字行。各游戏分别定位文字区域、解析字段、复核读数。推理由本地 ONNX Runtime 执行。 | [文字识别后端](../visual_processing/l3_ocr.py) · [回放验证](L3-OCR-Replay.md) |

## 如何取得可用于决策的新画面？

| 项目 | 参考的做法 | 本项目如何处理 |
|---|---|---|
| [ok-script](https://github.com/ok-oldking/ok-script) · [自定义条款](https://github.com/ok-oldking/ok-script/blob/a49f17d16b7fcedabc6ff18ce4458e0ac5aef131/LICENSE.txt) | [等待窗口稳定](https://github.com/ok-oldking/ok-script/blob/a49f17d16b7fcedabc6ff18ce4458e0ac5aef131/ok/core/start_controller.py#L17-L37)，等待中允许取消。 | [Launch Manager](../ext_intf/launch.py) 分开检查进程、窗口位置和稳定时间，游戏内的就绪条件交给各游戏识别器。 |
| [MaaFramework](https://github.com/MaaXYZ/MaaFramework) · [LGPL-3.0](https://github.com/MaaXYZ/MaaFramework/blob/15d8636b42b766b5bc1d258fc67bab2ba60deb6c/LICENSE.md) | [对照可见外框和客户区](https://github.com/MaaXYZ/MaaFramework/blob/15d8636b42b766b5bc1d258fc67bab2ba60deb6c/source/MaaWin32ControlUnit/Screencap/FramePoolScreencap.cpp#L114-L146)，[比较局部区域的变化](https://github.com/MaaXYZ/MaaFramework/blob/15d8636b42b766b5bc1d258fc67bab2ba60deb6c/source/MaaFramework/Task/Component/ActionHelper.cpp#L112-L172)。 | [客户区裁剪](../ext_intf/frame_capture.py)核对边界。[操作复核](../ext_intf/feedback.py)要求证据帧晚于动作回执，画面稳定后还要检查目标是否达成。 |
| [better-genshin-impact](https://github.com/babalae/better-genshin-impact) · [GPL-3.0](https://github.com/babalae/better-genshin-impact/blob/b18fca3322b8a460aae6a4d0de450346ca3557c4/LICENSE) | 原神项目 BetterGI 将图像和帧号放在[同一份帧数据](https://github.com/babalae/better-genshin-impact/blob/b18fca3322b8a460aae6a4d0de450346ca3557c4/BetterGenshinImpact/GameTask/CaptureContent.cs)中，按[前台状态](https://github.com/babalae/better-genshin-impact/blob/b18fca3322b8a460aae6a4d0de450346ca3557c4/BetterGenshinImpact/GameTask/TaskTriggerDispatcher.cs#L444-L462)筛选任务。 | [共享帧缓存](Frame-Capture.md)允许多个读取方按帧号对齐。输入前由[控制接口](../ext_intf/control.py)再次检查窗口身份和焦点。 |
| [BetterNTE](https://github.com/BetterAutoFramework/BetterNTE) · [GPL-3.0](https://github.com/BetterAutoFramework/BetterNTE/blob/3365247447a699e77113e2d43214de8d8d1b378f/LICENSE) | 异环项目的 [WGC 采集端](https://github.com/BetterAutoFramework/BetterNTE/blob/3365247447a699e77113e2d43214de8d8d1b378f/crates/betternte-capture/src/wgc.rs#L149-L161)用新帧替换旧帧。 | [实时流](../ext_intf/stream.py)优先处理最新画面，识别比采集慢时允许跳帧。[短期缓存](../ext_intf/frame_buffer.py)单独保留复核所需的前后帧。 |

## 识别结果怎样变成下一步动作？

| 项目 | 参考的做法 | 本项目如何处理 |
|---|---|---|
| [StarRailOneDragon](https://github.com/OneDragon-Anything/StarRailOneDragon) · [GPL-3.0](https://github.com/OneDragon-Anything/StarRailOneDragon/blob/1ffd7e082c38bcdb559d2c0a194191ae21514ef0/LICENSE) | 用[手机菜单配置](https://github.com/OneDragon-Anything/StarRailOneDragon/blob/1ffd7e082c38bcdb559d2c0a194191ae21514ef0/assets/game_data/screen_info/phone_menu.yml)命名区域，再做[局部文字与模板匹配](https://github.com/OneDragon-Anything/StarRailOneDragon/blob/1ffd7e082c38bcdb559d2c0a194191ae21514ef0/src/one_dragon/base/screen/screen_utils.py#L138-L180)。 | [星铁识别器](../visual_processing/games/starrail.py)输出场景、事实和元素位置。[每日流程](../apps/starrail/route.py)根据当前任务选择动作。 |
| [StarRailAssistant](https://github.com/Shasnow/StarRailAssistant) · [AGPL-3.0-or-later](https://github.com/Shasnow/StarRailAssistant/blob/21d02bf428777fac302783a09969fed753411e08/LICENSE) | [启动任务](https://github.com/Shasnow/StarRailAssistant/blob/21d02bf428777fac302783a09969fed753411e08/tasks/StartGameTask.py#L62-L86)允许出现不同候选画面，限制等待和重试。 | [星铁执行循环](../apps/starrail/live.py)按上一步动作等待预期页面，处理网络提示和过渡动画。 |
| [StarRailCopilot](https://github.com/LmeSzinc/StarRailCopilot) · [GPL-3.0](https://github.com/LmeSzinc/StarRailCopilot/blob/16f49e3192099f51e1be064289857a6c043d7018/LICENSE) | [OCR](https://github.com/LmeSzinc/StarRailCopilot/blob/16f49e3192099f51e1be064289857a6c043d7018/module/ocr/ocr.py) 区分文字行和数字。[设备层](https://github.com/LmeSzinc/StarRailCopilot/blob/16f49e3192099f51e1be064289857a6c043d7018/module/device/device.py#L216-L285)分别检查卡住时间和点击历史。 | [视觉处理](Visual-Levels.md)按字段复核读数。[动作重试](../apps/action_retry.py)只对已声明可重试的步骤设置次数和期限。 |
| [ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon) · [GPL-3.0](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/blob/e637675144b19398d38911453e51c533e3114a76/LICENSE) | [菜单配置](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/blob/e637675144b19398d38911453e51c533e3114a76/assets/game_data/screen_info/menu.yml)与[通用视觉流程](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/blob/e637675144b19398d38911453e51c533e3114a76/src/one_dragon/base/cv_process/cv_pipeline.py)分开，便于逐步定位识别问题。 | 绝区零的[页面识别](../visual_processing/games/zzz.py)和[本地决策](../apps/zzz/agent.py)各自维护，可分别回放和检查。 |
| [ok-wuthering-waves](https://github.com/ok-oldking/ok-wuthering-waves) · [AGPL-3.0](https://github.com/ok-oldking/ok-wuthering-waves/blob/4a0d432dcd910080a7cc1bd6238b3ba656d6b05e/LICENSE.txt) | [弹窗测试](https://github.com/ok-oldking/ok-wuthering-waves/blob/4a0d432dcd910080a7cc1bd6238b3ba656d6b05e/tests/TestDailyStartInRealm.py#L47-L56)覆盖底层界面仍然可见的情况。[每日任务](https://github.com/ok-oldking/ok-wuthering-waves/blob/4a0d432dcd910080a7cc1bd6238b3ba656d6b05e/src/task/DailyTask.py#L90-L198)分开处理奖励、声骸和电台。 | [鸣潮本地决策](../apps/wuthering/controller.py)根据当日活跃缺口选择补充任务。[菜单复核](../apps/wuthering/menus.py)独立确认活动与电台结果。 |

## 哪些方案只做了对比？

- [DXcam](https://github.com/ra1nty/DXcam) · [MIT](https://github.com/ra1nty/DXcam/blob/1e595ff55e57263c4b5d0414828f74104afa86f4/LICENSE) 的[最新帧接口](https://github.com/ra1nty/DXcam/blob/1e595ff55e57263c4b5d0414828f74104afa86f4/dxcam/dxcam.py#L612)和[视频模式的重复帧处理](https://github.com/ra1nty/DXcam/blob/1e595ff55e57263c4b5d0414828f74104afa86f4/dxcam/core/capture_loop.py#L75-L83)用于比较屏幕采集与窗口采集。当前采集绑定游戏窗口，复核时检查采样时间，避免把重复画面当作新证据。
- [视觉流调研](Visual-Stream.md)还比较了 [OmniParser v2](https://huggingface.co/microsoft/OmniParser-v2.0) 的通用界面元素定位与 [MCEchoSys](https://github.com/SwordSong/MCEchoSys) 的声骸面板定位。这两项没有纳入该轮计时，也不随项目安装。

## 图形设计

感谢 Chen Liu 的 [figures4papers](https://github.com/ChenLiu-1996/figures4papers) · [CC-BY-NC-4.0](https://github.com/ChenLiu-1996/figures4papers/blob/daa2833f03878454cb9b6ad3f9ecb68acad36ade/LICENSE)。[排版指南](https://github.com/ChenLiu-1996/figures4papers/blob/daa2833f03878454cb9b6ad3f9ecb68acad36ade/scientific-figure-making/references/design-theory.md)与[示意图](https://github.com/ChenLiu-1996/figures4papers/blob/daa2833f03878454cb9b6ad3f9ecb68acad36ade/assets/ImmunoStruct_schematic.png)提供了分区、配色和标注层次的参考。[框架图](Framework.drawio)和[星铁流程图](StarRail-Control-Flow.drawio)提供可编辑源文件。
