# 使用 Claude Code 作为 Ext Agent

[通信与读图](Claude-Channels.md) · [实机手册](Ext-Agent-Handbook.md) · [各游戏上下文](Ext-Agent-Context.md) · [本地状态机](IA-States.md)

默认由本地 IA 决策。选择 Claude 时，一轮只用一个已绑定的会话。游戏执行器按需请求养成建议或异常复核，持有窗口和输入权限，并独立判断是否采纳。不要同时启用其他外部代理。

## 本地配置

先准备有效的 Claude Code 登录、在本工作目录可恢复的专用会话和 Python 环境。启用后，本次请求所需的游戏信息与可选的窗口预览可能发送至外部服务。预览仍可能含有角色名、聊天或账号信息。确认服务、费用和数据使用范围后再启用。不要提交配置、会话记录、原图或日志。

在仓库根目录创建 `.local/claude-control.json`，将示例路径和会话 ID 换为自己的值。模型在 Claude Code 中选择，框架不指定模型。

```json
{
  "scope": "game-control/v1",
  "cli": "C:\\Example\\claude.exe",
  "session_id": "<existing session UUID>",
  "effort": "medium",
  "games": ["starrail", "zzz", "wuthering", "genshin", "nte"],
  "transport": "auto",
  "live": false
}
```

将 `games` 缩小到需要的游戏。只有获得相应实机授权后才将 `live` 改为 `true` 并为已标定的执行入口指定 `--claude`。这不会解除版本、付款、次数或输入限制。原神 7.3.0 只开放[培养检查](Growth-Monitor.md#原神培养计划)。

## 启动或复用

在仓库根目录的 Python 环境中运行以下命令。第一条检查状态，第二条在当前终端恢复会话并启用 Remote Control 与 Channels。开发通道若提示确认，请先核对名称 `server:ga_control` 和项目路径。

```powershell
python -B -m scripts.claude_channel_host status
python -B -m scripts.claude_channel_host here
```

常驻模式需保持终端运行。无界面 CLI 可在会话空闲时工作，但手机不一定实时显示。详见[四种传输方式](Claude-Channels.md#如何选择通道)。同一请求一旦投递便不切换通道重发。可选的本地只读面板使用 `app_view`，默认关闭。它不参与授权和决策，请勿分享本地面板地址。

## 离线验证

```powershell
python -B -m unittest tests.test_claude_channel tests.test_claude_control tests.test_claude_transport tests.test_ext_context tests.test_frame_buffer
```

测试使用合成数据、临时目录与模拟接收方，不需要登录、游戏或服务调用。它验证本地协议、权限与回执，不能证明手机收到了通知。
