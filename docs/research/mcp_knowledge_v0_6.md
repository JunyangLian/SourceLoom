# Phase 4C（第一步）：MCP 知识包与候选回流

> 日期：2026-11-30  
> 范围：Task 37（MCP 精简工具 / Knowledge Pack / 候选提交 / 写入权限 / 审计前置）  
> 约束：默认只读；写入默认关闭；Agent 提交只进候选池，不自动晋升。

## 一、工具档位

- 新增环境变量 `SHIYUAN_MCP_TOOLSET=essential|advanced|all`（默认 `all`，保持兼容）。
- Essential 只暴露 5 个工具：
  `search_knowledge`、`collect_evidence`、`get_evidence`、`query_table`、
  `get_knowledge_pack`。
- 不在当前档位的工具即使被直接调用也返回错误，不再依赖客户端自觉。

## 二、Knowledge Pack 工具

`get_knowledge_pack`（只读）：

- 入参：`query`、`limit`、`max_chars`、`level`、`project_id`；
- 输出复用 `knowledge_pack.build`：`facts / source_statements / evidence /
  related_* / conflicts / missing_evidence / coverage / budget`；
- 项目范围沿用 MCP 绑定项目与隐私策略检查；
- `conflicts` 与 `missing_evidence` 为空表示“尚未检测到”，不是“确定不存在”。

## 三、候选知识提交（默认关闭）

`submit_knowledge_candidate`：

- 只有 `SHIYUAN_MCP_ALLOW_WRITE=1` 时才出现在工具列表并可调用；
- 必须提供 `statement`、`chunk_id`、`quote`，且 chunk 必须属于当前接口可见资产；
- 走统一 `knowledge_atoms.submit`：来源记为 `external_agent`，
  引文/数值/单位校验失败直接 rejected；
- 通过校验也只晋升为 `pending_review`，不会进入默认检索；
- 支持 `request_id` 幂等：重复提交返回同一候选；
- 记录 `agent_identifier` 与候选状态，供后续审计页与人工审核使用。

## 四、验证

| 项目 | 结果 |
| --- | --- |
| `test_mcp.py` 新增 | 4 项：知识包结构、essential 档位、写开关默认关闭、开启后候选不晋升 + 幂等 |
| 全量 | 后端 333 passed / 3 deselected（共 336，3 项 LibreOffice 环境用例除外） |
| MCP 工具数 | 默认 23；`SHIYUAN_MCP_ALLOW_WRITE=1` 时 24；essential 5 |

## 五、限制

- 尚未实现候选提交频率限制、字段长度上限与管理员审核页；
- 审计仅记录在 `knowledge_candidates`（source / agent / request_id / status / reason），
  没有独立审计表与使用情况统计；
- 未做真实 Agent 同题对照（A6/A7 的确定性对照见 `agent_benchmark_v0_6.md`，
  真实模型档标记 untested）。
