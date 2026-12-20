# MAC — Multi-Agent Collaboration Platform

MAC 是一个在本机运行的多 Agent 协作与任务编排工具。用户在浏览器中提交目标，
MAC 负责让 Master 生成结构化计划、选择执行 Agent 和模型、调度 Executor、
安排 Reviewer、管理审批与预算，并汇总测试和最终验收证据。

MAC 不是新的模型服务。它调用已经安装并登录的 CLI Agent。目前内置支持 Codex、
Kimi Code、Hermes Agent 和 OpenCode，也可以添加其他支持 one-shot 调用的 CLI。

## 主要能力

- Windows、Ubuntu Linux 和 macOS 跨平台运行；
- 首次启动自动扫描并注册本机已安装的 Agent；
- Web 页面管理角色、执行池、供应商、模型和性能描述；
- Master 只能从用户登记并启用的模型配置中选型；
- 自动、审慎、手动三种审批模式；
- Git worktree 或隔离目录任务工作区；
- Token、Run 次数、时间、并行度和重试预算；
- Reviewer 返工闭环、服务重启恢复和幂等最终接受；
- 任务级 MCP 授权、审计和 Unreal Editor 单写锁；
- Web 与 `macctl` 共享同一套结构化任务接口。

> 项目仍处于开发阶段。请先在测试项目中验证 Agent 参数、模型凭证和审批策略，
> 再用于重要代码或高权限外部系统。

## 系统要求

- Windows 10/11、Ubuntu Linux 或 macOS；
- Python 3.11 或更高版本；
- Git；
- 至少一个已安装并完成登录的 CLI Agent；
- 本机端口 `8420` 可用。

| Agent | 默认命令 | 登录与配置 |
|---|---|---|
| Codex | `codex` | 使用 Codex CLI 登录状态 |
| Kimi Code | `kimi` | 使用 Kimi CLI 登录或供应商配置 |
| Hermes Agent | `hermes` | 支持供应商、模型及 Token 用量上报 |
| OpenCode | `opencode` | 使用 `opencode run` 非交互执行 |

## 安装

### Windows

在 PowerShell 中运行：

```powershell
git clone https://github.com/Hu-MARX/MAC.git
cd MAC
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

`install.ps1` 会创建 `.venv`、安装依赖，并把仓库的 `bin` 目录加入当前用户 PATH。
重新打开终端后，可以在任意目录运行：

```powershell
mac
```

也可以直接双击 `run.bat`，或在仓库中运行：

```powershell
.\run.bat
```

如果提示找不到 Python，请先安装
[Python 3](https://www.python.org/downloads/)，安装时建议勾选 “Add Python to PATH”。

### Ubuntu Linux

```bash
sudo apt update
sudo apt install -y python3 python3-venv git
git clone https://github.com/Hu-MARX/MAC.git
cd MAC
chmod +x install.sh
./install.sh
```

安装脚本默认把 `mac` 和 `macctl` 链接到 `~/.local/bin`。如果终端提示找不到 `mac`：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

然后在任意目录启动：

```bash
mac
```

### macOS

使用 Homebrew 安装基础环境：

```bash
brew install python git
git clone https://github.com/Hu-MARX/MAC.git
cd MAC
chmod +x install.sh
./install.sh
```

如果 `~/.local/bin` 不在 PATH：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

启动：

```bash
mac
```

## 更新

MAC 支持从 GitHub Releases 一键更新，不需要删除安装目录，也不会覆盖
`data/`、`.env`、API Key、Agent 配置和历史任务。

### 网页更新

打开“系统状态”，点击“检查更新”。发现新版本后点击“立即更新并重启”。
MAC 会依次完成：

1. 确认没有正在规划、执行或验收的任务；
2. 下载当前平台的 Release 安装包并校验 SHA-256；
3. 备份当前程序、数据库和本地 `.env`；
4. 更新程序与 Python 依赖；
5. 更新失败时恢复旧程序，成功后自动重启。

### 命令行更新

```bash
mac update --check
mac update
```

`mac update` 通过正在运行的 MAC 服务执行安全更新。如果服务尚未启动，
请先运行 `mac`，然后在另一个终端执行更新命令。

### 开发版更新

直接从 Git 仓库运行、且尚未发布 Release 的开发版本仍可使用：

```bash
cd /path/to/MAC
git pull
```

依赖发生变化时重新安装：

```powershell
# Windows
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```bash
# Linux / macOS
./.venv/bin/python -m pip install -r requirements.txt
```

然后重启 MAC。正式用户应优先使用网页或 `mac update`，无需手动运行以上命令。

## 首次启动和配置

MAC 默认打开 <http://127.0.0.1:8420/>。

### 1. 自动扫描 Agent

启动时 MAC 会扫描 PATH 和 Windows、Ubuntu、macOS 常见安装目录，只注册实际检测到的
Codex、Kimi、Hermes 和 OpenCode。安装新 CLI 后，在“Agent 设置”点击
“重新扫描本机 Agent”。

点击 Agent 的“测试”验证 CLI、登录状态、供应商、模型和输出格式。自动扫描不会复制
API Key，也不会修改 Agent 的个人全局 MCP 配置。

### 2. 设置角色和执行池

- **Master**：分析需求并生成计划；
- **Executor Pool**：Master 可以选择的执行 Agent；
- **Reviewer**：审查复杂、高风险或重要步骤。

MAC 会根据实际发现的 Agent 自动建立初始绑定。如果只有一个 Agent，它可以暂时承担
多个角色；用户之后可在页面中修改。

### 3. 注册模型配置

Agent 是运行器，模型配置是“运行 Agent + 供应商 + 模型 + 性能信息”的组合。
在“模型配置”区域可以：

- 选择运行 Agent；
- 填写或选择供应商和模型；
- 描述模型擅长的任务和限制；
- 设置质量等级与成本等级；
- 指定 Master、Executor、Reviewer 适用角色；
- 启用、停用、测试或删除用户配置。

例如：

```text
名称：Hermes · Kimi K3
运行 Agent：Hermes
供应商：kimi-code
模型：kimi-code/k3
质量等级：4/5
成本等级：2/5
性能描述：速度快，适合中小型代码修改；复杂架构任务优先 GLM 5.2。
适用角色：Executor
```

内置 GLM 5.2 和 MiniMax M3 配置可以编辑或停用，但不能删除。Master 只能选择已登记
且启用的配置，不能临时注入任意 Endpoint 或凭证。

## Web 使用流程

### 创建目标

在“目标看板”点击“新建目标”，填写标题、详细需求、项目路径、任务模式、成本偏好和
工作区模式。需求最好说明允许修改的范围和验收命令，例如：

```text
修复登录接口重复提交时创建两次会话的问题。
只修改 src/auth 和 tests/auth。
完成后运行 pytest tests/auth -q，并说明并发请求如何保证幂等。
```

### 任务模式

| 模式 | 行为 |
|---|---|
| 自动 `automatic` | 已批准计划内的安全操作自动执行 |
| 审慎 `cautious` | 重要操作、计划外步骤和审查返工需要确认 |
| 手动 `manual` | 除机械验证外，按步骤请求审批 |

初始计划始终需要用户批准；破坏性操作和外部操作始终逐次审批。

### 成本偏好

| 选项 | 路由倾向 |
|---|---|
| 质量优先 `quality` | 优先质量等级高的模型，预算更高 |
| 平衡 `balanced` | 简单步骤偏向低成本，重要和审查步骤偏向高质量 |
| 成本优先 `cost` | 优先成本等级低的模型，使用更紧的 Run 预算 |

明确、低风险且范围很小的任务可能走轻量直达流程，跳过 Master 和 Reviewer，
直接使用低成本 Executor，并通过本地验证证据完成收敛。

### 工作区模式

- `auto`：Git 项目优先使用 worktree，其他项目使用隔离目录；
- `worktree`：为任务创建独立 Git worktree；
- `direct`：直接使用指定目录。

MAC 不会自动覆盖用户已有修改，验证同时检查已跟踪和未跟踪文件是否超出批准范围。

### 计划到最终接受

1. Master 生成结构化计划；
2. 用户批准或要求修订；
3. Executor 执行步骤；
4. MAC 运行测试、范围检查和证据验证；
5. 复杂任务由 Reviewer 审查，失败时进入有限返工；
6. 用户检查证据并点击“最终接受”。

审批和最终接受接口是幂等的：只有第一次状态变更有效，重复点击返回当前结果。
执行期间可以暂停、恢复、终止或发送“介入”消息。

关闭最后一个网页标签后，如果没有任务正在运行，服务默认在 15 秒后自动退出。
如需持续驻留：

```bash
MAC_AUTO_SHUTDOWN_SECONDS=0 mac
```

Windows 可用 `stop.bat` 和 `restart.bat` 安全停止或重启。系统状态页也提供重启和日志入口。
MAC 只管理 `data/runtime/mac.pid` 登记的自身进程，不会按 Python 进程名批量结束。

## 命令行使用

服务启动后可用可靠 CLI 操作同一套结构化流程：

```text
macctl create "修复登录问题" --brief "限制修改 src/auth 并运行测试" --project /path/to/project --mode cautious --cost balanced --workspace-mode auto
macctl status <goal_id>
macctl plan <goal_id> plan.json
macctl revise-plan <goal_id> revised-plan.json
macctl approve <goal_id> <approval_id>
macctl approve <goal_id> <approval_id> --reject --response "请缩小修改范围"
macctl implemented <goal_id>
macctl verify <goal_id>
macctl resume <goal_id>
macctl accept <goal_id>
macctl budget <goal_id>
macctl request-budget <goal_id> --max-tokens 300000 --reason "需要补充验证"
macctl agents
macctl models
macctl doctor
macctl test-model hermes-ark-glm52
```

`plan.json` 格式为 `{"summary":"...","steps":[{"title":"..."}]}`。
`status` 与 Web 任务详情会公开每次 Run 冻结的 provider、model、模型配置和选型理由，
并返回验证证据；同时记录输入、输出、缓存读写、推理 Token、API 调用数、角色轮次
与单次输出上限、工具配置和预算结果。任务级 `max_calls` 限制 MAC 调度的 Run 数；
供应商实际请求数按每个 Run 的 `api_calls` 单独记录。Web 和 CLI 都可申请提高预算，
变更必须经过一次审批并写入决策记录。CLI 输出统一使用 UTF-8。
`doctor` 会实时检查当前提交、数据库版本、Agent、模型配置、Unreal MCP 连接、
UE 写锁和最近审计；Web 的“系统状态”页展示同一份脱敏诊断结果。

## 模型路由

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

```powershell
# Windows
.\.venv\Scripts\python.exe -m pytest -q
```

```bash
# Linux / macOS
./.venv/bin/python -m pytest -q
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

## 许可证

Hu-MARX 有权授权的原创内容采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)。该许可证不向 Anthropic 及第 2 条定义的其他排除方授予使用权。第三方内容仍适用各自的许可条款。
