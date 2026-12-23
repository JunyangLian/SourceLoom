# Personal Agent Post-v0.12.0 · M1–M5 汇总总报告

> 日期：2026-12-23  
> 施工单：`docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md`  
> 执行方式：M1 → M2 → M3 → M4 → M5 连续闯关，每关全部离线门禁全绿并落盘里程碑报告后进入下一关  
> 真实模型调用：**0 次**；外部服务连接：**0 次**；新增第三方重型依赖：**0 个**；未提交、未打包、未发布

---

## 1. 里程碑总览与结论

| 里程碑 | 核心交付 | 迁移版本 | 里程碑报告 | 结论 |
| --- | --- | --- | --- | --- |
| M1 | 双模型路由（`main`/`fast` + `local_fallback`）、单轮 Token/费用透明、受控 5 工具 `tools-in-a-loop`、`plan_first` 规划确认、`SHIYUAN_PA_AGENT_LOOP` 渐进开关 | 无（仍 v22） | [personal_agent_post_v012_m1.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/personal_agent_post_v012_m1.md) | 全绿 |
| M2 | `pa_turn_traces` 轨迹持久化、SSE `trace_step`、消息 `trace_summary` + `/trace` 详情、脱敏铁律、前端 `TurnTraceCard`、`[E#]` 行内引用高亮直跳 | **v23** | [personal_agent_post_v012_m2.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/personal_agent_post_v012_m2.md) | 全绿 |
| M3 | 四层透明记忆（`SOUL` 不入库、`user`/`project_memory`/`procedural`）、渐进披露索引、冲突 `superseded_by` 裁剪与 `locked` 保护、`pa_skills` 懒加载（最多 2 个）、Markdown 视图、`MemoryPanel` 4 标签页 | **v24** | [personal_agent_post_v012_m3.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/personal_agent_post_v012_m3.md) | 全绿 |
| M4 | 只读 Routines（3 模板 + 失效撤回 + fast 槽位护栏）、零重依赖 `table_calc`（Decimal/10s/护栏/按需注入）、`artifacts` 四格式导出（XLSX/MD/时间线/自包含 HTML）、`ArtifactDrawer` | **v25** | [personal_agent_post_v012_m4.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/personal_agent_post_v012_m4.md) | 全绿 |
| M5 | 受控 MCP Client 注册表（声明式安全字段 + 默认审批）、统一 HITL 门禁与凭证隔离、`ApprovalCard`、`strict_pii/full_entity` 脱敏分级 | 无（保持 v25） | [personal_agent_post_v012_m5.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/personal_agent_post_v012_m5.md) | 全绿 |

**止损情况**：全程未触发第 8.4 节止损条件；每个里程碑均在全部门禁通过后才进入下一关，无红灯推进。

---

## 2. 数据库迁移链（v22 → v25，全增量兼容）

| 版本 | 迁移名 | 内容 | 兼容性 |
| --- | --- | --- | --- |
| 22 | `0022_pgvector_dual_read`（基线已有） | pgvector `halfvec` 双读列与 HNSW 索引（SAVEPOINT 保护） | 基线 |
| 23 | `0023_pa_turn_traces` | 新增 `pa_turn_traces` 表 + `idx_pa_turn_traces_conv_msg` + 唯一索引 `idx_pa_turn_traces_req` | 仅新增表/索引 |
| 24 | `0024_pa_memory_layers_and_skills` | `pa_memories` 增量列 `memory_layer`（默认 `project_memory`）/`superseded_by`/`last_recalled_at` + 索引；新增 `pa_skills` 表 | 仅新增列（带默认/可空）与新表 |
| 25 | `0025_pa_routines_extension` | `pa_followups` 增量列 `routine_kind`/`schedule_cron`/`last_digest_at` + 部分索引 | 仅新增可空列与索引 |

- `SCHEMA_VERSION` 演进：22 → 23 → 24 → 25；全部迁移幂等（`IF NOT EXISTS`），无删列、无改类型、无无默认值 `NOT NULL` 列。
- 旧 `app_settings` 字段、`/api/personal-agent/*` 旧路由契约与 SSE 基础事件保持兼容；新增事件 `plan_preview`、`trace_step` 为向后兼容扩展。

---

## 3. 改动 / 新增文件清单

**后端（`core/shiyuan/`）**
- M1：`model_settings.py`、`intelligence.py`、`privacy_gate.py`、`api.py`、`usage_ledger.py`、`personal_agent/resume_model.py`、`personal_agent/conversation_models.py`、`personal_agent/conversation_store.py`、`personal_agent/conversations.py`、`personal_agent/router.py`、`personal_agent/agent_loop.py`（新增）。
- M2：`db.py`、`migrations/__init__.py`、`personal_agent/conversation_store.py`、`personal_agent/conversations.py`、`personal_agent/conversation_reverify.py`、`personal_agent/agent_loop.py`、`personal_agent/router.py`。
- M3：`db.py`、`migrations/__init__.py`、`personal_agent/memory_models.py`、`personal_agent/memories.py`、`personal_agent/skills.py`（新增）、`personal_agent/agent_loop.py`、`personal_agent/router.py`。
- M4：`db.py`、`migrations/__init__.py`、`personal_agent/routines.py`（新增）、`personal_agent/table_calc.py`（新增）、`personal_agent/artifacts.py`（新增）、`personal_agent/agent_loop.py`、`personal_agent/skills.py`、`personal_agent/router.py`。
- M5：`personal_agent/mcp_client.py`（新增）、`personal_agent/router.py`、`redaction.py`、`privacy_gate.py`。
- 测试与脚本：`core/tests/test_personal_agent_loop.py`、`core/tests/test_personal_agent_turn_traces.py`、`core/tests/test_personal_agent_memory_layers_skills.py`、`core/tests/test_personal_agent_table_calc_and_artifacts.py`、`core/tests/test_personal_agent_mcp_hitl_redaction.py`（均为新增）；`core/scripts/run_test_pyramid.py`（登记新测试文件）。

**前端（`desktop/src/`）**
- M1：`api.ts`、`modelConfig.ts`、`views/SettingsView.tsx`、`personal-agent/types.ts`、`personal-agent/ConversationPanel.tsx`、`personal-agent/ConversationPanel.test.tsx`、`personal-agent/workspace.css`。
- M2：`personal-agent/TurnTraceCard.tsx`（新增）、`TurnTraceCard.test.tsx`（新增）、`ConversationPanel.tsx`、`ConversationPanel.test.tsx`、`EvidenceReview.tsx`、`views/DocumentPreviewModal.tsx`、`types.ts`、`api.ts`、`workspace.css`。
- M3：`personal-agent/MemoryPanel.tsx`、`MemoryPanel.test.tsx`、`ConversationPanel.tsx`、`types.ts`、`api.ts`、`workspace.css`。
- M4：`personal-agent/ArtifactDrawer.tsx`（新增）、`ArtifactDrawer.test.tsx`（新增）、`ConversationPanel.tsx`、`types.ts`、`api.ts`、`workspace.css`。
- M5：`personal-agent/ApprovalCard.tsx`（新增）、`ApprovalCard.test.tsx`（新增）、`types.ts`、`api.ts`、`workspace.css`。

**报告（`docs/benchmarks/`）**
- `personal_agent_post_v012_m1.md`、`m2.md`、`m3.md`、`m4.md`、`m5.md`、`summary.md`（本文件）。

---

## 4. 最终测试矩阵（离线，0 次真实模型调用）

| 门禁 | 命令 / 方式 | 结果 |
| --- | --- | --- |
| 测试金字塔 · 全量（最终 M5 门禁） | `python -B core/scripts/run_test_pyramid.py --tier all` | UNIT 28 passed（1013 deselected）；RANKING 110 passed；PG_CORE 123 passed；退出码 0；`CLEANUP_OK: True` |
| 冻结附件（5 份，含 15 项 grounding / 9 项 scope） | 复制 `docs/fixtures/*.py.txt` 到临时目录，`pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`（`SHIYUAN_WATCH=0`、`SHIYUAN_API_AUTH=0`、`PA_SCOPE_ISOLATED=1`） | 51 passed；退出码 0；`CLEANUP_OK: True` |
| PA 跟进 / 理解 / 联网前检查（额外回归护栏） | 4 份测试文件 `-m "not slow_eval"`（隔离临时 PG） | 96 passed，2 deselected；退出码 0；`CLEANUP_OK: True`（M1 门禁时执行） |
| 前端 Vitest（最终 M5 门禁） | `npm test -- --run`（`desktop/`） | 15 个测试文件 / 113 passed；退出码 0 |
| 前端类型检查（最终 M5 门禁） | `npx tsc --noEmit`（`desktop/`） | 退出码 0，无类型错误 |
| 代码卫生 | `git diff --check` | 退出码 0（仅 LF→CRLF 提示，无空白错误） |
| 临时 PG / 目录清理 | 运行器 `finally` + `%TEMP%` 复核 | 无 `shiyuan_*` 残留目录，无残留测试 PG 进程；`CLEANUP_OK: True` |

> 各里程碑详细命令、通过数与修前/修后真实返回案例见对应 `m1.md`–`m5.md`。

---

## 5. 依赖与 177 MB 包体红线核对

- `core/pyproject.toml` 仅新增 pytest markers（`unit/pg/ranking_gate/slow_eval`），未新增任何运行时依赖。
- `desktop/package.json` 未改动，未新增 npm 依赖。
- 未改动 `core/shiyuan-core.spec`；新增模块全部位于 `core/shiyuan/personal_agent/`，由 `collect_submodules('shiyuan.personal_agent')` 自动收录。
- 新增模块依赖核对：
  - `agent_loop.py`、`skills.py`、`routines.py`、`mcp_client.py`、`artifacts.py`：纯 Python 标准库（`artifacts.py` 复用安装包已内置 `openpyxl`）。
  - `table_calc.py`：仅标准库 + 内置 `openpyxl`；静态测试确认无 `pandas/duckdb/scipy/subprocess/socket/urllib/requests` 导入与 `eval(`/`exec(`。
  - `redaction.py` 新增逻辑仅标准库正则。
- **结论：未新增任何重型依赖，177 MB 零重依赖红线保持。**

---

## 6. 已知限制汇总

1. 默认 `SHIYUAN_PA_AGENT_LOOP=auto` 下普通请求仍走旧单轮链路；需真实授权评测确认新回路稳定通过率 ≥ 90% 后再考虑切默认（当前 0 次真实模型调用）。
2. `plan_first` 目前需显式 `execution_mode="plan_first"`，`auto` 尚未自动识别高复杂度意图。
3. `trace_step` 在回路完成后、最终证据/文本块前统一发射；列表 `trace_summary` 为轻量计数，展开时按需拉取 `/trace`。
4. `last_recalled_at` 列已落库但召回处于只读快照时不回写时间戳。
5. `table_calc` 结果通过工具上下文参与推理，数字篡改由 `verification.py` 原文数值核验兜底，未伪造原文证据窗口。
6. Routines 以只读扫描与候选提醒卡 API 为主，`FollowupsPanel` 未新增独立巡检卡片列表。
7. MCP 注册表为进程内 Mock 验证，不连接真实外部 MCP Server；`ApprovalCard` 尚未挂载到真实外部写工具页面（当前无真实外部写工具）。
8. `full_entity` 人名识别沿用标签/称谓/jieba 词性策略，脱离上下文单独姓名可能漏检，可用自定义词库补充。
9. 云端脱敏预设切换通过后端策略 API 提供，前端设置页暂未新增预设选择控件。

---

## 7. 明早待人工决策项

1. **是否在真实授权下运行小样本联网评测**：验证新 `tools-in-a-loop` 回路稳定通过率是否达到 ≥ 90%，以决定是否把 `SHIYUAN_PA_AGENT_LOOP` 默认从 `auto` 切为 `on`（需用户明确授权并限定调用上限）。
2. **云端脱敏默认策略**：保持 `DEFAULT_CLOUD_REDACTION={"enabled": False}` 不变；若未来启用，确认默认预设 `strict_pii` 是否满足合规要求，以及是否在设置页暴露 `full_entity` 手动选择与预览弹窗。
3. **MCP 真实接入范围**：是否在后续版本接入真实外部 MCP Server（如 Zotero/Notion/飞书），以及首批工具清单与审批策略；本阶段严格离线未接入。
4. **Routines 调度与界面**：确认 3 类 Routine 的 `schedule_cron` 默认频率、是否需要在 `FollowupsPanel` 展示独立巡检卡片与角标，以及与 `watcher.py` 事件触发的联调方式。
5. **`auto` 模式高复杂度意图识别**：确认哪些意图（多文档对比 / 全库风险审阅 / 跨批次变更梳理）应自动进入 `plan_first`，避免过度打扰。
6. **Skill 工具限制强度**：当前 `allowed_tools` 已校验并传给模型但未强制截断可用工具集合，需确认是否要在运行时按激活 Skill 收紧工具白名单。
7. **版本发布**：本次未提交、未打包、未发布；待审查通过后按既有流程提交并打包。
