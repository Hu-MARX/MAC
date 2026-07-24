# Phase 7 Hermes 模型对比

日期：2026-07-24

这是一次受控的单样本对比，用于验证 MAC 能否让 Master 在同一个 Hermes Runtime
下选择不同供应商模型。两组使用相同的简单 Python 任务、仓库基线、预算、写入范围
和 GLM Reviewer；只替换 Executor 模型。

| 指标 | 火山方舟 GLM 5.2 | 火山方舟 MiniMax M3 |
| --- | ---: | ---: |
| Executor 耗时 | 109.3 秒 | 34.8 秒 |
| Executor API 请求 | 4 | 4 |
| Executor 总 Token | 30,087 | 30,243 |
| 整组 API 请求（含 Reviewer） | 7 | 6 |
| 整组总 Token（含 Reviewer） | 53,399 | 47,627 |
| 本地测试 | 13 通过 | 18 通过 |
| 严格拒绝 `str` 子类 | 未满足 | 满足 |

结果：本次样本中 MiniMax M3 更快、整组 Token 更少，并更准确地满足“只接受精确
`str` 类型”的边界要求。GLM Reviewer 对两组都返回 PASS，未发现 GLM Executor
接受 `str` 子类的问题，说明 Reviewer 通过不能替代独立的边界验证。

限制：

- 这是单任务、单次运行，不足以形成通用模型排名。
- 两个任务的计划验证命令在基准夹具中被 PowerShell 展平为字符串，导致 MAC 无法
  自动执行计划内验证；没有修改数据库掩盖该问题。
- 上表的正确性结论来自相同 worktree 上独立运行的 pytest 与显式 `str` 子类探针。
- 两个 worktree 均只产生 `normalize.py` 和 `test_normalize.py`，没有提交、推送或合并。
