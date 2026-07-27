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
run.bat          # Windows 双击 / 或 .venv\Scripts\python.exe -m mac.launcher

# Ubuntu / macOS（首次安装一次，之后可在任意目录启动）
chmod +x install.sh
./install.sh
mac
```

打开 http://127.0.0.1:8420 。Windows 将 `bin\mac.bat` 加入 PATH 后可在任意终端输入
`mac`；Ubuntu/macOS 运行 `./install.sh` 后可直接输入 `mac`。安装命令默认放在
`~/.local/bin`，不需要 sudo；如果该目录尚未加入 PATH，安装脚本会显示需要添加的配置。

关闭最后一个 MAC 网页标签后，如果没有任务正在运行，服务会在 15 秒后自动退出。
短暂刷新、断网以及多个网页标签不会误触发退出。需要立即关闭时运行
`stop.bat`。如需让服务持续驻留，可在启动前设置
`MAC_AUTO_SHUTDOWN_SECONDS=0`。

`restart.bat` 会通过 MAC 自身的运行管理接口执行优雅重启；有任务正在执行时
默认拒绝重启，避免意外中断。系统状态页也提供“重启 MAC”和“查看服务日志”
入口。MAC 只管理 `data/runtime/mac.pid` 中登记的自身进程，不会按 Python
进程名批量结束；启动输出保存在 `data/runtime/server.log`。

## 用法

1. **Agent 设置**页：确认 master / executor / reviewer 三个角色绑定的 CLI agent（默认 kimi / hermes / opencode），可添加自定义 agent（任何支持 one-shot 的 CLI），并可为每个 agent 配置供应商/API Key/模型/思考强度。执行池（executor pool）允许主 agent 按任务难度自主选择执行 agent。
2. **目标看板**页：所有新任务统一使用结构化安全流程。Master 自动分析复杂度并生成计划，计划批准后自动执行；随后按自动/审慎/手动模式处理步骤、返工与风险操作。页面显示计划、预算、审批、验证证据与最终验收状态。
3. 可随时**中断/暂停/恢复/终止/介入**（介入消息会进入主 agent 的下一次决策上下文）。

### CLI

服务启动后可用可靠 CLI 操作同一套结构化流程：

```powershell
bin\macctl.bat create "修复登录问题" --project F:\MyProject
bin\macctl.bat status <goal_id>
bin\macctl.bat plan <goal_id> plan.json
bin\macctl.bat revise-plan <goal_id> revised-plan.json
bin\macctl.bat approve <goal_id> <approval_id>
bin\macctl.bat implemented <goal_id>
bin\macctl.bat verify <goal_id>
bin\macctl.bat resume <goal_id>
bin\macctl.bat accept <goal_id>
bin\macctl.bat budget <goal_id>
bin\macctl.bat request-budget <goal_id> --max-tokens 300000 --reason "需要补充验证"
bin\macctl.bat agents
bin\macctl.bat models
bin\macctl.bat doctor
bin\macctl.bat test-model hermes-ark-glm52
bin\macctl.bat test-model hermes-ark-minimax-m3
```

`plan.json` 格式为 `{"summary":"...","steps":[{"title":"..."}]}`。
`status` 与 Web 任务详情会公开每次 Run 冻结的 provider、model、模型配置和选型理由，
并返回验证证据；同时记录输入、输出、缓存读写、推理 Token、API 调用数、角色轮次
与单次输出上限、工具配置和预算结果。任务级 `max_calls` 限制 MAC 调度的 Run 数；
供应商实际请求数按每个 Run 的 `api_calls` 单独记录。Web 和 CLI 都可申请提高预算，
变更必须经过一次审批并写入决策记录。CLI 输出统一使用 UTF-8。
`doctor` 会实时检查当前提交、数据库版本、Agent、模型配置、Unreal MCP 连接、
UE 写锁和最近审计；Web 的“系统状态”页展示同一份脱敏诊断结果。

### 模型路由

MAC 将 Agent Runtime 与供应商/模型部署分开。内置 Hermes 模型配置为：

- `hermes-ark-glm52`：火山方舟 GLM 5.2，编程能力强，复杂、重要和审查步骤优先。
- `hermes-ark-minimax-m3`：火山方舟 MiniMax M3，成本低，简单、安全和成本优先步骤优先。

Master 只能从已登记且已授权的 `model_profile_id` 中选择，不能临时注入
Endpoint 或凭证。Run 会冻结实际 provider、model、选型理由与失败分类；模型不可用
或额度不足时按回退链切换，认证失败会停止并要求修复配置。
结构化 Master 本身也走同一模型路由：平衡模式的普通规划优先低成本配置，明显涉及
安全、迁移、架构、发布或 Unreal 的规划优先高质量配置；同分配置优先当前角色绑定的
Agent。每个 Run 会按角色、任务复杂度、风险和成本档位冻结轮次、上下文、软 Token
与单次输出上限。角色软 Token 使用“输入 + 输出 + 缓存写”口径，缓存读取不触发
`run_soft_limit_exceeded`；任务总预算仍按供应商报告的总 Token 停止后续调用。
已完成的 Run 即使使总预算越界，也只会阻止下一次模型调用，不会阻断本地测试、
证据汇总和状态收敛；暂停任务可通过 Web/API 或 `macctl resume` 恢复。
`test-model` 使用与正式 Run 相同的短生命周期隔离环境执行最小推理探针，不授予
写权限，也不会修改 Agent 的个人 MCP 配置。

## Agent 协议与 MCP

- **JSON 编排模式（当前默认）**：主 agent 输出结构化动作，MAC 校验并执行。该模式不依赖、也不会修改 Agent 的个人全局 MCP 配置。
- **任务级 MCP 网关（第一阶段）**：被授权的 Run 通过 `mac-task-gateway` 间接访问 Unreal MCP。MAC 在服务端检查令牌、读写权限、工具白名单、资源路径和 UE 单写锁，并记录审计日志。
- Agent 设置页和 `macctl agents` 会明确显示任务 MCP 隔离状态。Codex 使用临时参数注入；Kimi 使用每 Run 独立 `KIMI_CODE_HOME`；Hermes 使用独立 `HERMES_HOME`；OpenCode 使用独立 XDG 目录和运行时配置。三者都只声明 `mac-task-gateway`，不修改个人 MCP 配置。
- Kimi/Hermes 会把必要的模型配置或认证材料复制到短生命周期目录，个人 MCP 声明和 MCP OAuth 凭证不会复制。OpenCode 隔离运行要求在 MAC Agent 配置中明确供应商/模型/凭证，不会回退到个人全局认证。
- Hermes 的短生命周期配置会关闭个人 memory/user profile，按 Master、Executor、
  Reviewer 设置独立轮次上限并只启用该角色所需的内置工具集。MAC 会显式收集当前
  步骤适用的项目规则，因此 Hermes 同时跳过个人规则、记忆和预加载技能注入。
- Unreal 读取由 Run 的只读 grant 自动放行；写操作会依据自动/审慎/手动模式创建审批。破坏性和外部操作逐次审批，其他重要写操作按工具和 Run 授权，并继续受资源范围与 UE 单写锁约束。
- `mac-orchestrator` 旧版全局注册模块暂时保留用于兼容，但应用启动时不再自动调用。

## 架构

- `mac/engine/orchestrator.py` — tick 驱动的编排：事件（run 完成/卡住/用户介入）→ 组装快照 → 调用主 agent → 执行动作
- `mac/engine/dispatcher.py` — 子进程调度：spawn / 日志流 / 心跳 / 失败处理（默认不因沉默判定卡死，可用 STALL_SECONDS 开启）
- `mac/engine/run_artifacts.py` — 将 Run 日志与用量文件保存到 MAC 数据目录，避免污染项目 worktree
- `mac/mcp_server.py` — MCP 模式的 stdio 桥（工具调用 → 后端 HTTP）
- `mac/task_gateway.py` — 提供给 Agent 的任务级受控 MCP 网关
- `mac/engine/mcp_policy.py` — MCP 授权、审计、资源范围和 UE 单写锁
- `mac/engine/lifecycle.py` — 计划审批、结构化状态机与证据验证
- `mac/engine/structured.py` — Master 计划生成、复杂度路由、步骤执行、Reviewer 返工闭环和失败恢复
- `mac/engine/context_pack.py` — 有上限的角色上下文、项目规则、Git diff、未跟踪文件与验证证据；敏感文件内容会省略，疑似密钥行会脱敏
- `mac/engine/run_policy.py` — 每个角色的轮次、工具和上下文预算
- `mac/engine/model_router.py` — 已授权模型部署、质量/成本路由、调用快照和回退链
- `mac/engine/budget.py` / `mode_policy.py` — 成本预算、并行上限和三种任务模式
- `mac/cli.py` — 与 Web 共用 API 的结构化命令行
- `mac/agents/` — Codex/Kimi/Hermes/OpenCode profile、统一 CLI 适配与模型目录发现
- `mac/api/` — REST + WebSocket
- `mac/ui/` — 无构建步骤的原生 SPA（紫黑主题）
- `data/workspaces/<goal_id>/` — 非 Git 项目的隔离工作区（**不随仓库分发**）
- `data/runs/<goal_id>/<run_id>/` — Run 日志与用量文件（**不随仓库分发**）

## 测试

```
.venv\Scripts\python.exe -m pytest tests/ -q
```

## 安全说明

应用启动时不会自动修改 Codex、Kimi、Hermes 或 OpenCode 的个人 MCP 配置。Unreal MCP 写操作必须持有任务级写授权和全局 UE 单写锁；工具和资源路径可按 Run 限制。
Git 范围验证同时检查已跟踪改动与未跟踪文件，并按路径边界限制在计划批准的
`allowed_paths` 内；新 Run 的日志位于 MAC 数据目录，不写入项目 workspace/worktree。
旧任务遗留的 `logs/` 仍按系统文件忽略。

现有 CLI 自动批准参数和 API Key 本地存储仍属于过渡实现，尚不能视为完整安全隔离。请勿在未审查策略的情况下用于生产环境或高权限外部系统。

服务重启时，失去进程的 Run 会标为 `interrupted`，失效 MCP grant 和资源锁会被
撤销；处于 planning/executing/verifying 的结构化任务会从持久化状态恢复，避免把
服务中断混同为 Agent 实现失败。

旧版自由 JSON 目标仍可只读查看并由兼容 API 恢复，但 Web 与 `macctl create`
创建的新任务均走结构化生命周期。

配置 Unreal MCP 桥接：

```powershell
$env:MAC_UNREAL_MCP_DIR = "F:\UE5Projects\unreal-mcp\Python"
```

在已打开并启用 UnrealMCP 插件的测试项目上，可运行可回滚的真实网关验收：

```powershell
.venv\Scripts\python.exe -m scripts.acceptance.ue_gateway_smoke `
  --project "F:\UE5Projects\YourProject"
```

脚本会验证任务级授权、审批、临时 Actor 读写、破坏性操作逐次审批、UE 单写锁、
审计和锁释放，随后把任务置为 `waiting_user`，等待用户完成 PIE/视觉确认。
