# 六款游戏的 Claude 通信与离线回放

[当轮异常修复](Adaptive-Rules.md#executor-repair)和[退出后复盘](Continuous-Learning.md)共用分游戏绑定。常驻规则从手册和目标游戏的 `SKILL.md` 读取。每个游戏只接受自己的请求、帧、回复和授权。后台复盘要求独立通道，未就绪就保留本地待办。

星铁、绝区零、鸣潮、异环和原神共用一个[传输选择器](../apps/claude_transport.py)。原有正式入口启用 `--claude` 后生效。本地 IA 决定何时请求养成建议或异常复核，独占输入并验证结果。无人值守时可关闭 Claude Desktop，无须预开终端。调用 Claude 仍需联网和有效登录。

## 开机一次，之后按游戏自动切换

[命令脚本](../scripts/claude-ga.cmd)随仓库提供。若未将 `scripts` 加入 PATH，可在仓库根目录执行 `.\scripts\claude-ga.cmd all`。

在 Windows 终端运行一次 `claude-ga all`。本地启动器使用 [Windows Terminal 多标签页](https://learn.microsoft.com/en-us/windows/terminal/command-line-arguments)准备五个常驻通道。按各标签页实际提示确认 `server:ga_control`，保持标签页开启。确认可能在下次重启进程后再次出现。首次使用 [Claude Code 的会话参数](https://code.claude.com/docs/en/cli-reference)为每款游戏建立空白历史，后续按原 ID 恢复。未复制共享会话的历史，也没有指定新模型。

| 指令 | 行为 |
|---|---|
| `claude-ga all` | 选用分游戏模式，复用已有标签页，只补齐缺失项 |
| `claude-ga status` | 查看当前模式的通道是否 `ready` |
| `claude-ga clear zzz` | 在已运行的绝区零专属终端中清空对话，重新加载规则并切换绑定。也支持其余四款游戏的名称和别名 |
| `claude-ga context` | 查看每款游戏的规则版本和加载来源，并在会话日志末尾 16 MiB 中查压缩和输入统计，不请求模型 |
| `claude-ga zzz` | 调试单款。也可使用 `starrail`、`hsr`、`wuwa`、`wuthering`、`genshin`、`nte`。连续运行无需逐个执行 |
| `claude-ga` | 选回原共享模式。保留各游戏专属的历史和已打开的标签页 |

没有本机别名时可在仓库根目录使用项目 Python，例如 `python -B -m scripts.claude_channel_host all` 或 `python -B -m scripts.claude_channel_host here zzz`。以上操作不启动游戏。手动开机命令不安装系统自启动项。

每个通道沿用现有工具授权、[Remote Control](https://code.claude.com/docs/en/remote-control) 及 MCP 配置，手机端名称包含游戏名称。桌面、手机连接情况仍需在 Claude 端查看。框架串行投递，一次只请求一个游戏。每款游戏的实机、回放和补丁实验共用该游戏会话，正式运行仍以 Monitor 和本次请求为准。五个 CLI 进程会占用更多本机内存。独立会话不能消除单款长期使用的压缩，也不隔离项目文件。

[会话路由](../apps/claude_sessions.py)仅在本机 `.local/claude-channel/routes.json` 保存模式与会话映射。执行器不自动新建会话。分游戏模式覆盖下表的共享通道选择，强制只用对应游戏的 Channels。错误游戏、重复 ID、通道未就绪或掉线时，不改投其他通道或共享 CLI。原始配置限定 `cli` 时不能开启通道池。实机与离线的本地权限仍分别核验。授权未决或已有投递时不要切换模式。

公开测试用合成请求验证分游戏路由与会话身份。详见 [离线检查](Development.md#offline)。

## 在同一终端开始空白对话

保留原来的游戏标签页，等任务结束，确保提示行为空。用相同权限的 PowerShell 运行以下命令。无 PATH 入口时可使用仓库里的 [claude-ga.cmd](../scripts/claude-ga.cmd) 或 `python -B -m scripts.claude_channel_host clear zzz`。

```powershell
claude-ga clear zzz
claude-ga context
```

只处理一个已就绪的专属通道。可选 `starrail`、`zzz`、`wuthering`、`genshin`、`nte`，另支持 `hsr` 和 `wuwa`。没有全局清空命令。未运行的终端不会被启动，默认共享会话不参与。执行前结束所有相关投递，执行期间不要同时编辑目标输入框。权限不足时不会自动提权。

[控制台适配器](../apps/claude_console.py)通过 Windows 的 [AttachConsole](https://learn.microsoft.com/en-us/windows/console/attachconsole) 连接专属进程，限定 [WriteConsoleInput](https://learn.microsoft.com/en-us/windows/console/writeconsoleinput) 的输入为固定命令。仅匹配空白单行提示框，核对命令回显后才发送回车，不切焦点、不用剪贴板。终端样式不匹配、指令未确认或超时时停止，不自动重发。若输入框残留未提交的文本，先核对并清空该草稿。

[原生 /clear](https://code.claude.com/docs/en/commands) 创建新的空白对话，旧对话记录、项目记忆和游戏档案保留。服务端[提示缓存](https://code.claude.com/docs/en/prompt-caching)仍可能命中。请从框架执行清理，直接在 Claude 里手输命令缺少本次切换凭据，不能自动认领新会话。

[会话绑定](../apps/claude_clear.py)验证原进程、游戏、请求期限、原生 clear 钩子与规则版本，只替换对应游戏的 ID。MCP 通道沿用启动身份。新回执和用量只按新对话归属。旧 ID 归档在本地供历史报告核对，已持有旧绑定的执行器需重新构建。完成时显示 `clear OK`，随后 `context` 显示 `clear` 和对应规则版本。

离线回归用 `python -B -m unittest tests.test_claude_clear tests.test_claude_sessions`。五款游戏都已在原标签页验证清除、重绑、常驻规则全文和真实 Channels 回执。每次只切换请求指定的会话，宿主、Claude CLI 和 MCP 进程不变。旧会话可追溯。模型沿用用户设置。

## 游戏专属规则如何进入会话

分游戏模式下，[加载器](../apps/claude_guide.py)按本机通道绑定的游戏 ID，从[手册](Ext-Agent-Handbook.md)和对应 `skills/<游戏>/SKILL.md` 提取“Ext Agent 常驻规则”，再加入本游戏 `ext_context.json` 的术语、每日目标和选本原则。启动与恢复时通过 [SessionStart](https://code.claude.com/docs/en/hooks#sessionstart) 的 `additionalContext` 加入会话，压缩后重新读取。无需发送初始化消息。上下文会占用输入 token，系统不会为加载规则单独请求模型。

| `claude-ga context` 的来源 | 含义 |
|---|---|
| `startup`、`resume`、`compact`、`clear` | 当前版本已由启动、恢复、压缩或清空对话时的钩子输出 |
| 待下次任务补载 | 旧进程还没有该版本，LA 会在下次养成、原神培养或异常复核请求中附带 `game_guide` |
| `request` | 带更新的请求已有合法的通道回执。同一版本不再附带全文 |

每条请求仍按当次节点发送匹配的恢复指引、已知事实、证据范围与许可。常驻规则不能扩大授权、补造可选动作或证明任务已完成。输入用途、剩余预算和角色取本次请求，不能从旧记录推定。共享终端保持按请求切换，不常驻某一游戏说明。独立补丁实验使用封存的原始事件，跳过请求内补载。

未收到有效回执时保留待补载状态，不重发原动作。会话压缩期间到达的旧回执不会替代新版本。执行记录中的 `guide_revision` 标记版本，`guide_refreshed` 表示该次投递是否附带说明。加载记录无法证明模型遵循了规则，验收时仍核对决策和回执。

## 如何选择通道

私有 `.local/claude-control.json` 的可选字段 `transport` 默认为 `auto`。按配置核对会话 ID、思考深度、游戏列表和实机许可。**模型由用户在 Claude Code 中选择。** 常驻终端和无界面 CLI 都不传 `--model`，忽略旧配置及旧主机中的模型名。切换模型无需改动五款游戏的配置。当前终端已启动时，修改启动参数不会改变正在使用的模型。未启用 Claude 的流程不触发云端请求。

| 配置 | 调度方式 |
|---|---|
| `auto` | 先检查同 ID、同深度且协议匹配的常驻主机，已就绪就复用。没有主机且会话空闲时，直接用无界面 CLI 恢复原 ID。 |
| `mobile` | 本地 Claude 执行器初始化时自动拉起或复用交互终端，等本人确认，最多 90 秒。未就绪则停止初始化，运行中断开也不切到无界面 CLI。适合有人在电脑旁、希望从手机查看的实验。 |
| `channels` | 仅接受已就绪的原生通道，缺失时报告不可用。 |
| `cli` | 只用原会话的无界面 CLI，运行前应释放常驻主机。 |

一次请求只投递一次。会话占用、身份不符、取消、超时、无效答复均不触发跨通道重发。无法获得外部意见时，规划遵循各游戏保底策略，异常复核保留未决状态。不会初始化其他代理或新会话。

## 查看常驻会话

已配置 `claude-ga` 的 Windows 用户可在任意目录打开 PowerShell 或 CMD，输入 `claude-ga` 在当前终端恢复已绑定的会话。入口使用项目虚拟环境执行 `python -B -m scripts.claude_channel_host here`，自动带上 Remote Control 和 `server:ga_control`。直接输入 `claude` 只启动普通 Claude Code。终端启动后请按提示核对通道，保留窗口。

用 `claude-ga status` 只查状态。`ready` 表示可复用原终端，`in_use` 表示其他客户端占用原会话，此时请先在该客户端结束这条会话再运行 `claude-ga`。`waiting_session` 或 `waiting_channel` 表示已有终端正在启动，`stopped` 表示可以启动。命令入口和用户 PATH 属于本机配置，不随仓库分发。

使用仓库内的 `.venv-capture` 环境时，可双击 [Claude 手机同步](../scripts/Claude-手机同步.cmd)，或在实验开始前由本地程序运行 `python -B -m scripts.claude_channel_host ensure`。只准备通信，不启动游戏或发送模型请求。

1. 复用原会话。已有终端则等它就绪，没有才新开。其他程序占用同一会话或绑定不一致时停止，保留原窗口。
2. 在 Claude 的终端核对并确认开发通道 `server:ga_control`。保留终端，可最小化。重新启动进程时可能再次要求确认。自定义通道需要交互式确认，详见 [Claude Channels 文档](https://code.claude.com/docs/en/channels-reference#test-during-the-research-preview)。
3. `ensure` 最多等 90 秒。超时不关闭窗口、不发送请求，完成确认后可以重新运行。只想拉起窗口可用 `open`。使用 `status` 查看本地状态。`ready` 只表示本机会话和 MCP 已就绪，不能证明手机已收到消息。
4. 查看 Claude 终端的 `/rc` 连接指示。手机找不到时可在该终端输入 `/remote-control` 查看连接面板和二维码。保持电脑联网。日常 `auto` 复用就绪的终端，关闭后在原会话空闲时使用无界面 CLI。需要强制使用常驻通道时选择 `channels`。

打开 [网页 Code](https://claude.ai/code) 或手机 Claude App 的 Code 页，选择 **GameAutomation · Ext Agent**。早期实验中网页自动显示请求和回复，手机有时仅显示回复。无界面 CLI 复用本地会话记录，不保证即时同步或补发此前的消息。不要从第二个客户端同时写入。详见 [Remote Control 文档](https://code.claude.com/docs/en/remote-control)。

### 识别挂起和注册冲突

六款游戏共用[通道归属检查](../apps/claude_owner.py)。每个通道只接受启动器直接创建的 Claude CLI，核对进程启动时间、会话、设置文件和 MCP 配置。后台派生会话可能沿用这些配置，不能改写原会话身份、注册读帧进程、抢走请求或提交回执。单个通道同时只允许一个读帧进程。`/clear` 仍通过原进程核验新对话。

| 状态 | 处理 |
| --- | --- |
| `parked` | 原会话进入 [Agent 列表](https://code.claude.com/docs/en/agent-view)，进程仍存活。先在原标签页按 Esc 返回对话，再查状态。若持续挂起，关闭该游戏标签页，再用对应命令恢复，例如 `claude-ga nte`。 |
| `registration_conflict` | 读帧登记与原终端不匹配。保留现场，检查该游戏通道。不要清空历史或手改会话 ID。 |

LA 在派发前以及等待回执时检查这两种状态。识别到异常就记录 `channel_state`，不跨游戏投递，不重发旧请求。挂起检测依赖客户端提供的进程元数据。最终验收仍要核对请求编号、读帧记录、原会话回复和状态机裁定。新请求必须绑定本次证据。

需要手机同步时，可双击 [Claude 手机同步](../scripts/Claude-手机同步.cmd)，或在实验开始前由本地程序运行 `python -B -m scripts.claude_channel_host ensure`。只准备通信，不启动游戏或发送模型请求。

1. 复用原会话。已有终端则等它就绪，没有才新开。其他程序占用同一会话或绑定不一致时停止，保留原窗口。
2. 在 Claude 的终端核对并确认开发通道 `server:ga_control`。保留终端，可最小化。重新启动进程时可能再次要求确认。自定义通道需要交互式确认，详见 [Claude Channels 文档](https://code.claude.com/docs/en/channels-reference#test-during-the-research-preview)。
3. `ensure` 最多等 90 秒。超时不关闭窗口、不发送请求，完成确认后可以重新运行。只想拉起窗口可用 `open`。使用 `status` 查看本地状态。`ready` 只表示本机会话和 MCP 已就绪，不能证明手机已收到消息。
4. 查看 Claude 终端的 `/rc` 连接指示。手机找不到时可在该终端输入 `/remote-control` 查看连接面板和二维码。保持电脑联网。日常 `auto` 复用就绪的终端，关闭后在原会话空闲时使用无界面 CLI。需要强制使用常驻通道时选择 `channels`。

打开 [网页 Code](https://claude.ai/code) 或手机 Claude App 的 Code 页，选择 **GameAutomation · Ext Agent**。原神第一版常驻回放中，网页自动显示请求和回复，手机确认自动显示回复。无界面 CLI 复用本地会话记录，不保证即时同步或补发此前的消息。不要从第二个客户端同时写入。详见 [Remote Control 文档](https://code.claude.com/docs/en/remote-control)。

## 各游戏执行边界

五款游戏共用一个终端。每次请求独立装载该游戏的上下文，校验本次请求编号、选项和证据。手机有时只显示回复，通道会提示 Claude 在理由中注明游戏、养成或异常复核，回放另加「回放」标记。该前缀仅供阅读，不用于授权或判断操作。

| 游戏 | 启用 `--claude` 的执行入口 |
|---|---|
| 星铁 | [星铁每日](../apps/starrail/daily.py) |
| 绝区零 | [完整每日](../apps/zzz/live_v2.py) |
| 鸣潮、原神 | [开放世界每日](../scripts/field_daily.py)，原神另有[培养检查](../scripts/probe_genshin_training.py) |
| 异环 | [异环独立每日](../scripts/nte_daily.py) |

[普通接力队列](../scripts/daily_sweep.py)中已有四款游戏，异环单独启动。单独运行 `claude-ga` 只准备通信，执行器仍需启用 Claude。

| 游戏 | 养成 | 复核样例 |
|---|---|---|
| 星铁 | 核对现有方案，按许可选择周本与常规本分配 | 登录网络错误 |
| 绝区零 | 从已校准的材料本、驱动盘本及筛选方案中选择 | 咖啡奖励回执 |
| 鸣潮 | 核对目标、候选副本和波片预算，声骸由游戏管理 | 挑战失败 |
| 异环 | 目标和背包状态决定硬币、材料或卡带候选 | 重连提示 |
| 原神 | 提升指南首位目标，确认缺口与开放后按武器、天赋、圣遗物排序 | 空月祝福 |

[正式复核入口](../apps/claude_control.py)沿用每款游戏的节点、候选动作和未决保护。[原神培养入口](../scripts/probe_genshin_training.py)保留独立组合规则和历史缓存。选本建议不能授权消耗，原神未完成每日标定的版本仍只更新培养数据。

## 请求内容与读图权限

[请求生成器](../apps/claude_brief.py)只把当前问题需要的数据交给模型。保留游戏、预算单位、候选、局部恢复指引与未决保护。整张状态机、界面坐标、逐件筛选表、其他游戏的操作说明留在本地。装备规则仍由本地原始策略执行。

| 任务 | 通道可用的证据 | 取图规则 |
|---|---|---|
| 启动时养成规划 | Monitor 快照、缺口、预算、候选和冻结规则摘要 | 数据足够就直接选方案。没有附图时禁用工具，缺证可选 `defer`。 |
| 养成页面有歧义 | 本地 IA 可显式传入同游戏的 `frame` | 只有标记 `evidence=optional` 时允许按需读一次。未取图也可交回答案。 |
| 养成期间有连续采集 | IA 同时提供原始依据帧和 `stream.frames` | 有 `frame_source` 时选读指定历史帧、最新帧或两帧合读。未启用新工具的终端沿用一次补帧。 |
| 异常复核 | 当前节点、失败原因、计数、允许动作、触发帧和可选前帧 | 必须读到触发帧，单读历史帧拒收。未决操作只能保留或上报。 |

[原生通道](../apps/claude_channel.py)预先允许 `current_frame(ref)`，无需逐次确认。它只读取本次编号对应、已裁掉底部标识的预览，不接受文件路径，也不自行截桌面。会核对会话、请求、时限和图像摘要，结束即移除临时图。实机养成图要求同游戏、可用的 WGC 帧且采集不超过 5 秒，回放只接受禁止输入的历史帧。旧版常驻终端未声明 `plan_preview` 时，养成只发结构化信息一次。下次正常启动 `claude-ga` 即加载新能力。工具权限不改变本地 IA 的执行许可。通过 [Stop hook](https://code.claude.com/docs/en/hooks#stop) 核对最终回复。无界面 CLI 禁用工具，有图时直接随请求附带。

仅识别大场景、动作限定为观察、等待、保留或上报时，部分入口与结果页预览限宽 960 像素。需要小字、装备、扣费核账、存在未决事项或允许重试时保留 1600 像素上限。原始帧与本地 L3 分辨率不变。

### 长会话

每个事件独立组装，复用会话时 Claude 仍会处理历史。新版 `claude-ga` 在子进程设置 [Claude Code 自动压缩窗口](https://code.claude.com/docs/en/model-config#set-the-auto-compact-window)默认为 100,000 token，沿用已有的 `CLAUDE_CODE_AUTO_COMPACT_WINDOW` 环境变量。仅新启动的常驻终端生效，保留用户选定的模型。压缩本身消耗时间和模型用量，框架不会在每次切换游戏时要求压缩或新建会话。

## 五款游戏回放结果

以下为一次使用历史样本和真实常驻通道的开发实验。五次规划和五次异常复核共用一个会话，十次均通过回执校验。异常场景模拟本地尝试耗尽，只验证判断与建议，不向游戏输入。下表为归纳结果，原始画面、响应、请求编号和账号信息均未发布。

| 游戏 | 养成结论 | 异常样本 | 规划 / 复核（秒） | 新输入 | 缓存读取 | 输出 |
|---|---|---|---:|---:|---:|---:|
| 星铁 | 采用密伶之径 | 无名勋礼 | 2.060 / 3.374 | 4,817 | 130,977 | 439 |
| 绝区零 | 读取两帧后选扈从与私兵 | 咖啡奖励 | 3.043 / 2.470 | 5,695 | 198,120 | 429 |
| 鸣潮 | 采用余烬终课 | 挑战失败 | 1.430 / 2.435 | 2,721 | 161,065 | 320 |
| 异环 | 目标缺少证据，选硬币记 | 重连中 | 1.713 / 2.306 | 2,575 | 168,908 | 341 |
| 原神 | 武器与天赋未确认开放，顺延冬隙 | 空月祝福 | 3.664 / 2.460 | 5,040 | 240,651 | 589 |
| 合计 | 5 项 | 5 项 | 11.910 / 13.045 | 20,848 | 899,721 | 2,118 |

共 17 次模型调用、7 次读图和 8 张预览。后三列为 token 数，每个场景仅一次，历史长度、缓存与图片都会影响耗时和用量。不能按三列总和直接推算费用。星铁首次已知登录异常仍由[本地重试](StarRail-Daily.md#登录确认与恢复)，这里另用勋礼样本验证异常通道。

## 离线复现通信路径

[协议测试](../tests/test_claude_transport.py)用合成帧串行切换五款游戏，模拟接收方通过同一工具读取证据并返回结果。覆盖养成不读图、合读两帧、一次补帧、触发帧缺失、原神只读选本、同一会话重复投递保护和临时文件清理。测试无需真实会话，不复现上表的模型结论或延迟。

```powershell
python -B -m unittest tests.test_claude_transport tests.test_claude_recapture tests.test_claude_channel_usage tests.test_frame_buffer
```

[共享帧接口](Frame-Capture.md) · [消息传输](../apps/claude_transport.py) · [证据读取](../apps/claude_frame_bridge.py) · [用量统计](../scripts/claude_channel_usage.py)

## 独立的白银之城通道

`claude-ga sp` 和 `claude-ga silverpalace` 指向同一个专属会话。默认池保留五款，`all` 可以恢复已启用的实验通道。此设置不把白银加入每日主队列。

[本地配置读取](../apps/claude_control.py)要求将 `silverpalace` 纳入 `replay_games`。只做回放时保持受限模式。独立实测另需本地显式授权。会话、工具权限、真实路径、证据和请求日志均由部署者保存在本地。详见[职责边界](Ext-Agent-Handbook.md)与[六款游戏的交接回放](Adaptive-Rules.md#executor-repair)。

## 缺少套装策略时

收到 `farm.lookup` 后，只补查本游戏、该目标与本场缺失的规则。星铁、绝区零和异环使用 `plan`，原神使用 `training`。Ext Agent 在当次请求中核实公开来源，LA 对照工具结果和返回的 HTTPS 引用，再取新帧确认物品。规则缺失、引用不符或超时均保留装备。详见[协议与离线结果](Equipment-Screening.md)和[操作手册](Ext-Agent-Handbook.md)。
