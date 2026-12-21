# 使用 Claude Code 作为 Ext Agent

[实机手册](Ext-Agent-Handbook.md) · [五款游戏上下文](Ext-Agent-Context.md) · [本地状态机](IA-States.md) · [可替换的 Terra 适配器](Terra.md)

默认只在本地执行。选择 Claude 后，启动规划与异常复核复用同一个已绑定的 Claude Code 会话。原神目前只接入复核，其余四款均支持规划和复核。每轮只选择一个外部代理。

## 传给模型的内容

| 请求 | 模型收到的证据 | 交还给本地 IA 的结果 |
|---|---|---|
| `plan` | 游戏术语、目标、优先级摘要、预算与培养快照、候选方案 | 选择一项本轮方案，延后决定或停止消耗 |
| `review` | 当前节点、可用出口、异常、尝试次数、未决动作与一张预览图 | 一项获准的决定、场景和一句可核实的依据 |

[请求生成器](../apps/terra_context.py)在本地列出手册引用，`limits` 含任务对应的优先级摘要。[请求封装](../apps/claude_control.py)发送摘要，省略引用路径和手册正文。[CLI 调用](../apps/claude_cli.py)关闭工具和 MCP，因此这个会话不能自行打开本地手册、搜索网页或发送按键。该限制适用于框架发起的调用。Claude App 中另开的交互会话有自己的权限。

本地校验会话、请求编号、游戏、证据摘要、期限及可用动作。模型回复后，IA 再核实现场。领取、扣费或标记未决时只能保留或上报。不能用另一位代理重复决定，也不能因调用超时重发游戏输入。

## 本机配置

只在同意向所选服务发送上述证据后启用。预览图仍可能含有角色名、聊天或账号信息。使用专用会话并注意服务费用和历史保留。不要提交会话信息、请求、图片或本地配置。

在仓库根目录创建 `.local/claude-control.json`。示例占位符须替换为已登录的本地 CLI、该工作区的现有会话 UUID 和实际可用的模型标识。

```json
{
  "scope": "game-control/v1",
  "cli": "<absolute path to claude.exe>",
  "session_id": "<existing session UUID>",
  "model": "<claude-model-id>",
  "effort": "medium",
  "games": ["starrail"],
  "live": false
}
```

仅当明确允许相应游戏的实机操作时，才把游戏 ID 加入 `games` 并将 `live` 设为 `true`。在已完成本机标定的正式执行入口选择 `--claude`，不能与 `--terra` 或其他会话绑定并用。每次调用按已配置的 ID 恢复会话，恢复失败时拒绝结果。下次调用不会自动创建新会话。

## 离线验证

```powershell
python -m unittest tests.test_claude_control tests.test_ext_context -v
```

测试以模拟 CLI 验证请求隔离、回复校验和本地执行边界，无需配置、联网或启动游戏。测试通过只能说明通信约束成立。
