# MAC — Multi-Agent Collaboration

多 CLI agent 协作平台：浏览器提交任务目标，**主 agent** 规划并动态调度 **执行 agent** 与 **审查 agent** 完成。角色绑定哪个 agent 完全在页面上配置，不硬编码。

## 安装

```
git clone <repo> && cd MAC
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt   # Windows
# Linux/macOS: .venv/bin/python -m pip install -r requirements.txt
```

## 启动

```
run.bat          # Windows 双击 / 或 .venv\Scripts\python.exe -m mac.main
```

打开 http://127.0.0.1:8420 。`bin\mac.bat` 加入 PATH 后可在任意终端输入 `mac` 启动。

## 用法

1. **Agent 设置**页：确认 master / executor / reviewer 三个角色绑定的 CLI agent（默认 kimi / hermes / opencode），可添加自定义 agent（任何支持 one-shot 的 CLI），并可为每个 agent 配置供应商/API Key/模型/思考强度。执行池（executor pool）允许主 agent 按任务难度自主选择执行 agent。
2. **目标看板**页：输入目标（标题可留空，主 agent 自动总结），创建后主 agent 自动开工——制定 plan.md、派任务、审查、驳回、修正，全过程实时可见（右侧实时日志 + 心跳计时 + token 统计）。
3. 可随时**中断/暂停/恢复/终止/介入**（介入消息会进入主 agent 的下一次决策上下文）。

## 主 agent 的两种协议模式

- **MCP 模式（默认，三家 CLI 自动启用）**：主 agent 通过真实的 MCP 工具调用（dispatch / followup / stop_run / update_plan / note / finish / list_runs）做决策。首次启动时 MAC 自动把 `mac-orchestrator` 注册进本机 kimi/hermes/opencode 的 MCP 配置（写前自动备份为 `*.mac-bak`；设 `MAC_DISABLE_MCP_SETUP=1` 可完全关闭自动注册，卸载 = 从备份恢复或删除该条目）。
- **JSON 模式（兜底）**：主 agent 输出 JSON 动作块，MAC 解析执行。自定义 CLI 或 MCP 不可用时自动降级到此模式，功能等价。

## 架构

- `mac/engine/orchestrator.py` — tick 驱动的编排：事件（run 完成/卡住/用户介入）→ 组装快照 → 调用主 agent → 执行动作
- `mac/engine/dispatcher.py` — 子进程调度：spawn / 日志流 / 心跳 / 失败处理（默认不因沉默判定卡死，可用 STALL_SECONDS 开启）
- `mac/mcp_server.py` — MCP 模式的 stdio 桥（工具调用 → 后端 HTTP）
- `mac/agents/` — agent profile 注册表、CLI 适配（模型/供应商/密钥按 CLI 类型翻译）、模型目录发现、MCP 自动注册
- `mac/api/` — REST + WebSocket
- `mac/ui/` — 无构建步骤的原生 SPA（紫黑主题）
- `data/workspaces/<goal_id>/` — 每个目标的 plan.md、日志、产出文件（**不随仓库分发**）

## 测试

```
.venv\Scripts\python.exe -m pytest tests/ -q
```

## 安全说明

执行/审查 agent 以 `--yolo` / 自动批准模式运行，工作目录被限制在 `data/workspaces/<goal_id>/` 内，但 CLI agent 理论上仍可越权操作，请自行评估风险。API Key 仅保存在本地 `data/mac.db`（已在 .gitignore 排除），接口层只下发掩码。
