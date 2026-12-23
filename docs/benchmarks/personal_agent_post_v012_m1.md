# Personal Agent Post-v0.12.0 · M1 验收报告（双模型路由 + 费用透明 + 受控 tools-in-a-loop）

> 日期：2026-12-23  
> 范围：`docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md` 第 3 节 M1.1 / M1.2 / M1.3  
> 离线验证：0 次真实模型调用（全部 Fake Provider + 隔离临时 PostgreSQL 18.7）  
> 迁移版本：**无**（`SCHEMA_VERSION` 仍为 22，本里程碑未新增迁移）

---

## 1. 本里程碑目标与已完成项

| 编号 | 目标 | 完成情况 |
| --- | --- | --- |
| M1.1 | 双外部模型槽位（`main` + `fast`）与可选本地/内网兜底槽位（`local_fallback`） | ✅ `DEFAULT_SETTINGS` 向后兼容新增 `fast_enabled/fast_provider/fast_base_url/fast_model/fast_api_key` 与 `local_fallback_enabled/local_fallback_base_url/local_fallback_model/allow_lan_local`；`fast_api_key` 经 `secrets_store` 加解密，`public_settings` 仅暴露 `has_fast_key`；`load_slot_settings(conn, tier)` 在 `fast` 未启用时回退 `main` |
| M1.1 | `is_local_url(base_url, *, allow_lan=False)` 扩展 | ✅ 默认仅回环（`127.0.0.1`/`localhost`/`::1`）；`allow_lan=True` 使用标准库 `ipaddress` 额外放行 RFC1918 私网（`10/8`、`172.16/12`、`192.168/16`），拒绝公网地址 |
| M1.1 | `intelligence.resolve(..., tier="main")` 与 `privacy_gate.authorize_model` 本地兜底优先级 | ✅ `local_only` 拦截外部模型时按 `local_fallback` 槽位 → 主配置 `ollama` → 拒绝；`fast` 槽位同样经过 `privacy_gate`；`allow_lan_local=False` 时拒绝 `192.168.x.x` 私网兜底 |
| M1.2 | 单轮 Token 与费用透明化 | ✅ `usage_ledger.estimate_cost(model, input_tokens, output_tokens)` 内置估算价目并支持 `SHIYUAN_MODEL_PRICES_JSON` 覆盖，未知模型返回 `0.0`；`ResumeBudget` 累计 `usage_by_model` 并输出 `usage_summary`；SSE `done` 事件与持久化消息均携带；前端 `ConversationPanel` 底栏克制展示并展开分模型明细 |
| M1.3 | 受控 `tools-in-a-loop`（反 Harness Tax） | ✅ 新增纯 Python `agent_loop.py`：JSON-Action 协议、`max_turns=4`、仅 5 个只读工具（`search_kb`/`read_chunk_window`/`compare_versions`/`recall_memory`/`verify_draft_claims`）、`pinned_constraints` 每轮固定注入、核验失败允许自修 1 次、二次失败 fail-closed 回退本地 |
| M1.3 | 双模式协作（直出 vs 规划确认） | ✅ `TurnRequest.execution_mode: Literal["auto","direct","plan_first"]`；`plan_first` 先推送 SSE `plan_preview` 并暂停，新增 `POST /api/personal-agent/conversations/{conversation_id}/turns/{request_id}/confirm` 支持确认执行与取消 |
| M1.3 | 渐进切换开关 | ✅ `SHIYUAN_PA_AGENT_LOOP=auto|on|off`（默认 `auto`，普通请求保持旧链路避免既有回归；`on` 或 `execution_mode=direct/plan_first` 启用新回路） |

---

## 2. 改动 / 新增文件清单与数据库迁移版本

**后端（`core/shiyuan/`）**
- `model_settings.py`：`fast` / `local_fallback` 槽位字段、`is_local_url(..., allow_lan)`、`load_slot_settings`、`local_fallback_settings`、双密钥加密与公开投影。
- `intelligence.py`：`_configured_kind(..., allow_lan_local)`、`resolve(conn, task, *, project_id=None, tier="main")`、`_local_available`。
- `privacy_gate.py`：`authorize_model(..., tier="main")` 返回 `settings`，补全 `local_only` 下的本地兜底槽位与拒绝路径。
- `api.py`：`AnswerSettingsPayload` 新增 fast/local 字段（含 `clear_fast_key`），旧字段保持兼容。
- `usage_ledger.py`：`estimate_cost` 估算价目。
- `personal_agent/resume_model.py`：`ResumeBudget` 分模型 usage 累计、`authorize_resume_model(..., tier)`、`_invoke_json_model(..., tier)`、`plan_queries` 走 `fast` 槽位。
- `personal_agent/agent_loop.py`（新增）：有界只读工具循环、JSON-Action 解析、固定约束提取、自修与 fail-closed、计划预览构造。
- `personal_agent/conversation_models.py`：`TurnRequest.execution_mode`、`ConfirmTurnRequest`。
- `personal_agent/conversation_store.py`：`_request_digest` 纳入 `execution_mode`、进程内待确认计划存储。
- `personal_agent/conversations.py`：`plan_first` 预览/暂停、确认/取消事件、`agent_loop` 接入与本地回退、`usage_summary` 下发与持久化。
- `personal_agent/router.py`：新增 `POST /api/personal-agent/conversations/{conversation_id}/turns/{request_id}/confirm`。
- `core/tests/test_personal_agent_loop.py`（新增）：1 个 `unit` + 5 个 `pg` 离线验收测试。
- `core/scripts/run_test_pyramid.py`：`PG_CORE_FILES` 纳入 `test_personal_agent_loop.py`。

**前端（`desktop/src/`）**
- `api.ts`、`modelConfig.ts`、`views/SettingsView.tsx`：设置类型/表单支持 fast 与私有兜底槽位、`isLocalModelUrl(..., allowLan)`。
- `personal-agent/types.ts`、`personal-agent/ConversationPanel.tsx`、`personal-agent/workspace.css`：`UsageSummary` 类型、底栏一行用量摘要与分模型明细样式。
- `personal-agent/ConversationPanel.test.tsx`：新增“回答底栏展示单轮调用次数、Token 与分模型费用明细”用例。

**数据库迁移版本：无**（本里程碑不涉及 Schema 变更，仍为 `SCHEMA_VERSION = 22`）。

---

## 3. 依赖与包体增量声明

- 未新增任何第三方 pip / npm 依赖；未改动 `core/shiyuan-core.spec`。
- 新增后端模块 `agent_loop.py` 为纯 Python 标准库实现；`is_local_url` 使用标准库 `ipaddress`。
- 未引入 `pandas`、`duckdb`、`scipy`、`playwright`、`chromium`、`ctranslate2`、`sentencepiece` 等重型依赖；177 MB 零重依赖红线保持。

---

## 4. 测试矩阵

| 门禁 | 命令 | 退出码 | 通过 / 失败 / 跳过 | 备注 |
| --- | --- | --- | --- | --- |
| 测试金字塔 · 全量 | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | UNIT 25 passed（1005 deselected）；RANKING 110 passed；PG_CORE 112 passed；失败 0 | 三层全绿；`CLEANUP_OK: True` |
| 冻结附件（5 份，含 15 项 grounding / 9 项 scope） | 临时目录复制 `docs/fixtures/*.py.txt` 后 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`（`SHIYUAN_WATCH=0`、`SHIYUAN_API_AUTH=0`、`PA_SCOPE_ISOLATED=1`） | 0 | 51 passed | 隔离临时 PG 18.7；`CLEANUP_OK: True` |
| PA 跟进 / 理解 / 联网前检查（非冻结） | 4 份测试文件 `-m "not slow_eval"`（隔离临时 PG） | 0 | 96 passed，2 deselected | 额外回归护栏；`CLEANUP_OK: True` |
| 前端 Vitest | `npm test -- --run`（`desktop/`） | 0 | 12 个测试文件 / 105 passed | 含新增 usage 展示用例 |
| 前端类型检查 | `npx tsc --noEmit`（`desktop/`） | 0 | — | 无类型错误 |
| 代码卫生 | `git diff --check` | 0 | — | 仅 LF→CRLF 提示，无空白错误 |
| 临时 PG / 目录清理 | 运行器 `finally` + 临时目录复核 | — | — | `CLEANUP_OK: True`，无 `shiyuan_*` 残留 |

> 说明：M1 定向首轮 `PG_CORE` 曾出现 3 个失败（测试用不存在的 `assets.name` 列、grounding 实体覆盖缺口、`local_only` 未返回 fallback 槽位原因），均在本轮内修复后复跑全绿，未触及止损条件。

---

## 5. 修前 vs 修后真实返回对比案例

以下均为隔离临时 PG + Fake Provider 实际运行返回（0 次真实模型调用）。

### 案例 1：同一问题的旧单轮路径 vs 新 `tools-in-a-loop` 路径

问题：`远帆采购第一批的付款顺序和验收要求是什么？`（库内含《讨论稿》与《正式通知》两份文件）

**修前（`SHIYUAN_PA_AGENT_LOOP=off`，旧单轮路径）**
- SSE 事件：`started → progress ×2 → evidence ×2 → block → done`
- 正文：仅拼接编号原文 `[E1]《远帆采购第一批正式通知.md》… [E2]《远帆采购第一批讨论稿.md》…`，没有模型综合结论
- 调用：`model_calls=2`（fast 1 + main 1），`retrieval_calls=1`，`elapsed_ms=72`
- 轨迹：`has_loop_trace=false`，无工具步骤、无核验统计
- 用量：`usage_summary` 存在但仅 2 次调用（旧路径未接入回路预算汇总）

**修后（`SHIYUAN_PA_AGENT_LOOP=on`，新回路）**
- SSE 事件：`started → progress ×2 → evidence ×2 → block ×3 → done`
- 正文：在编号原文之外输出经核验的结论：`远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。`
- 调用与用量：
  ```json
  {
    "calls": 4,
    "input_tokens": 2557,
    "output_tokens": 223,
    "estimated_cost": 0.0,
    "models_used": ["stub-fast-model", "stub-main-model"],
    "by_model": [
      {"model": "stub-fast-model", "tier": "fast", "calls": 1, "input_tokens": 199, "output_tokens": 6},
      {"model": "stub-main-model", "tier": "main", "calls": 3, "input_tokens": 2358, "output_tokens": 217}
    ]
  }
  ```
- 轨迹工作单（`loop_trace`）：
  ```json
  {
    "steps": [
      {"kind": "tool", "tool": "search_kb", "status": "ok", "summary": "检索「远帆采购第一批」命中 0 条", "hits": 0, "elapsed_ms": 12},
      {"kind": "tool", "tool": "read_chunk_window", "status": "ok", "summary": "读取 E1 原文窗口 66 字", "hits": 1, "elapsed_ms": 1},
      {"kind": "verification", "tool": "verification", "status": "passed", "summary": "核验通过 1 条", "hits": 0, "elapsed_ms": 0}
    ],
    "verification": {"passed": 1, "blocked": 0, "issues": [], "repair_attempted": false}
  }
  ```
- 差异：新路径多出扩窗读取（突破旧 `snippet[:280]` 截断）、结构化步骤轨迹与主张核验通过统计；`usage_summary` 准确区分 fast/main 分模型用量。

### 案例 2：`local_only` 项目的外部模型硬阻断与私有兜底槽位

同一 `local_only` 项目资产上调用 `authorize_resume_model` 的真实返回：

| 配置状态 | 返回摘要 |
| --- | --- |
| 修前：仅配置外部主模型（`openai`），无兜底槽位 | `{"allowed": false, "provider": "none", "code": "privacy_blocked", "reason": "当前范围包含仅本地使用的资料，已按隐私策略拦截云端模型，以下为本地整理结果。"}` |
| 修后：配置 `local_fallback` 指向 `http://192.168.1.50:11434`，`allow_lan_local=false` | 仍为 `{"allowed": false, "provider": "none", "code": "privacy_blocked", ...}`（私网地址未被默认放行） |
| 修后：`allow_lan_local=true` | `{"allowed": true, "provider": "local", "reason": "project_local_only_fallback_slot", "model": "lab-local-qwen", "tier": "local_fallback"}` |

结论：云端外发仍被硬拦截；只有用户显式开启 `allow_lan_local` 且槽位指向 RFC1918 私网时才回退到私有本地模型，安全默认不变。

---

## 6. 未完成项、已知限制与下阶段建议

- **已知限制**
  1. 默认 `SHIYUAN_PA_AGENT_LOOP=auto` 下，普通请求仍走旧单轮链路（为保护 106+ 既有离线回归与冻结夹具）；需在真实授权评测确认新回路稳定通过率 ≥ 90% 后再考虑切默认。
  2. `auto` 模式尚未自动识别“多文档对比/全库风险审阅”等高复杂度意图触发 `plan_first`，目前需显式传 `execution_mode="plan_first"`。
  3. 新回路步骤/核验轨迹目前仅随 SSE `done` 返回内存对象，尚未落库（由 M2 的 `pa_turn_traces` 持久化与 `trace_step` 事件补齐）。
  4. 估算费用依赖内置价目表/`SHIYUAN_MODEL_PRICES_JSON`；未知模型费用返回 `0.0`，前端不展示费用噪音。
- **下阶段建议**
  - 按施工单进入 **M2**：新增 Migration v23 `pa_turn_traces`、SSE `trace_step`、`TurnTraceCard` 工作单与 `[E1]` 行内引用高亮直跳。
