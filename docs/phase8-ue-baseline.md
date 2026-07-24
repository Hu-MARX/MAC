# Phase 8 Unreal 验收基线

日期：2026-07-24

测试项目：`F:\UE5Projects\test0609 (2)`

用户确认该项目已有备份并允许直接测试。项目在本轮开始前已有以下 Git 改动，全部视为
用户现有工作，MAC 不得覆盖、回滚或提交：

```text
 M Content/3Dmap/map0715_1.umap
 M Content/Agent/Agent/BP_chadaUAV_B.uasset
 M Content/Agent/Agent/BP_chadaUAV_R.uasset
 M Content/Agent/BP_AgentManager.uasset
 M Content/UI/BP_UI.uasset
 M Source/test0609/Private/AgentSpawn.cpp
 M Source/test0609/Private/MinimapManagerComponent.cpp
 M Source/test0609/Public/AgentSpawn.h
 M Source/test0609/Public/MinimapManagerComponent.h
?? Backup_kimi_chada_fix/
?? Content/Blueprints/
?? Scripts/fix_fog_connections.py
?? Scripts/list_methods.py
?? Scripts/remove_fog_node.py
```

本轮写入边界：

- Unreal 资源仅允许 `/Game/MAC_Acceptance`。
- 不保存或覆盖 `Content/3Dmap/map0715_1.umap`。
- 临时关卡 Actor 必须使用 `MAC_ACCEPTANCE_` 前缀，并在测试后删除。
- 不修改、提交、推送或合并上述用户现有改动。

启动后 Editor 打开的是仅包含默认系统 Actor 的空白关卡。Unreal MCP 只读连接已成功。

## 自动化验收结果

真实任务级网关 smoke 通过，最终保留的验收任务为：

- Goal：`goal_53509e22314c`
- Run：`run_ue_smoke_f23dcd00`
- 人工验证：`verify_19b355385980`
- 当前状态：`waiting_user`

已验证：

- 通过 MAC 网关读取当前关卡和现有 `/Game/UI/BP_UI` 蓝图信息。
- 审慎模式下 `spawn_actor` 在审批前被阻断，批准后成功。
- 临时 `MAC_ACCEPTANCE_5e2ef255` Actor 可被读回确认。
- `delete_actor` 作为破坏性操作要求独立的逐次审批。
- 删除后无法再读到临时 Actor。
- 人工持有 UE 写锁时，第二写入者被拒绝；只读调用仍可执行。
- 每次写入完成或失败后资源锁均释放，共记录 13 条审计事件。
- 未授权工具在创建审批前即被拒绝，避免诱导用户批准越权请求。
- UE 项目测试后的 Git 状态与上述基线完全一致。

后台 MAC 服务曾因没有继承 `MAC_UNREAL_MCP_DIR` 返回 502；失败被正确审计且授权已撤销。
随后使用 `F:\UE5Projects\unreal-mcp\Python` 重启并通过测试，该路径也已写入当前用户的
Windows 环境变量，供后续 `mac` 启动继承。

剩余人工步骤：在 Editor 中启动 PIE，确认项目正常进入运行状态且不存在
`MAC_ACCEPTANCE_` 前缀的遗留 Actor，然后解析上述人工验证。

## 后续基线偏差

2026-07-24 23:31:18，Editor 将 `Content/3Dmap/map0609.umap` 写入磁盘。该文件不在
本轮开始前的 Git 改动清单中；发现时临时 Actor 已删除且 UE 写锁为空。

- 当前 Git blob：`9a33100092a213a7923ef5171f83d9e0aa92b69d`
- HEAD Git blob：`cefb461732088464ec0f6f47099e88498b2a796f`

由于 `.umap` 是二进制资源，无法可靠判断差异是否仅为 Editor 序列化状态。MAC 没有
擅自恢复或覆盖该文件，等待用户决定保留或恢复。
