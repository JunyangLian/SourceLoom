# Personal Agent Post-v0.12.0 · M2 验收报告（过程与核验工作单 + 原文高亮直跳）

> 日期：2026-12-23  
> 范围：`docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md` 第 4 节 M2.1 / M2.2  
> 离线验证：0 次真实模型调用（Fake Provider + 隔离临时 PostgreSQL 18.7）  
> 迁移版本：**v23**（`SCHEMA_VERSION = 23`，新增 `pa_turn_traces`）

---

## 1. 本里程碑目标与已完成项

| 编号 | 目标 | 完成情况 |
| --- | --- | --- |
| M2.1 | Migration v23 新增 `pa_turn_traces` | ✅ `0023_pa_turn_traces` 增量建表（`trace_id/conversation_id/message_id/request_id/execution_mode/steps_json/excluded_sources_json/verification_json/usage_json/created_at`）及 `idx_pa_turn_traces_conv_msg`、唯一索引 `idx_pa_turn_traces_req` |
| M2.1 | 轨迹持久化与幂等重放 | ✅ 每轮完成后脱敏写入；`ON CONFLICT (conversation_id, request_id) DO NOTHING` 保证同 `request_id` 重放不重复插行；旧单轮路径与新 `agent_loop` 路径均生成轨迹 |
| M2.1 | SSE `trace_step` 实时事件 | ✅ 执行完成前逐条推送 `trace_step`（`step` 含 `kind/tool/status/summary/hits/elapsed_ms/query/docs/memory_code/memory_state`），旧客户端可忽略未知事件 |
| M2.1 | 消息列表轻量摘要 + 详情接口 | ✅ `GET /api/personal-agent/conversations/{id}/messages` 为 assistant 消息附加轻量 `trace_summary`；新增 `GET /api/personal-agent/conversations/{id}/messages/{message_id}/trace` 返回完整明细（404 诚实返回） |
| M2.1 | 字段安全脱敏铁律 | ✅ 白名单字段投影 + 正则清洗：Windows/Unix 绝对路径、SQL 语句、异常堆栈、`sk-*` 等密钥一律替换为占位符；不落盘磁盘路径/SQL/堆栈/API Key/环境变量 |
| M2.2 | 前端 `TurnTraceCard.tsx` | ✅ 新增组件：默认折叠为 1 行摘要（`检索 N 份文档 · 排除 M 份草稿 · 采纳 K 条记忆 · 核验 P/T 通过`），展开后按需拉取详情并展示 4 块（检索与工具步骤 / 已排除资料与原因 / 记忆采纳明细 / 证据核验状态），被拦截项高亮；新增 `TurnTraceCard.test.tsx`（折叠/展开、空态、被拦截项） |
| M2.2 | 行内 `[E1]` 引用高亮直跳 | ✅ `ConversationPanel` 将正文中的 `[E#]` 渲染为可点击引用按钮，点击触发实时核验并携带 `asset_id/version_id/page/sheet/start/end/quote` 打开 `DocumentPreviewModal`；`EvidenceReview` 同步透传偏移量；预览正文按 `quote` 高亮 `<mark>`，定位失效时诚实提示“原文已变更或移出，无法精确高亮” |
| M2.2 | 前端类型与 API | ✅ `types.ts` 新增 `TraceStep/TraceSummary/TurnTraceDetail/ExcludedSource/TraceVerification`、`trace_summary`、`trace_step` 事件类型；`api.ts` 新增 `getMessageTrace` |

---

## 2. 改动 / 新增文件清单与数据库迁移版本

**后端**
- `core/shiyuan/db.py`：`SCHEMA_VERSION = 23`。
- `core/shiyuan/migrations/__init__.py`：新增 `_MIGRATION_0023_SQL` 与 `Migration(version=23, name="0023_pa_turn_traces")`。
- `core/shiyuan/personal_agent/conversation_store.py`：新增 `sanitize_trace_payload`、`persist_turn_trace`、`trace_detail_from_row`、`traces_by_message_ids`、`get_message_trace` 及路径/SQL/密钥清洗。
- `core/shiyuan/personal_agent/conversations.py`：完成轮次后生成/脱敏落库轨迹、推送 `trace_step`、在 `done.message` 附加 `trace_summary`。
- `core/shiyuan/personal_agent/conversation_reverify.py`：`list_messages` 与幂等重放消息附加 `trace_summary`。
- `core/shiyuan/personal_agent/agent_loop.py`：工具步骤补充 `query/docs` 等可读摘要，成功路径追加记忆采纳步骤（`M#` + `recalled/used`）。
- `core/shiyuan/personal_agent/router.py`：新增 `GET .../messages/{message_id}/trace`。
- `core/tests/test_personal_agent_turn_traces.py`（新增）：2 个 `pg` 用例覆盖真实 SSE、落库、列表摘要、详情、幂等重放、旧路径轨迹、404 与敏感信息正则扫描。
- `core/scripts/run_test_pyramid.py`：`PG_CORE_FILES` 纳入 `test_personal_agent_turn_traces.py`。

**前端**
- `desktop/src/personal-agent/TurnTraceCard.tsx`（新增）、`TurnTraceCard.test.tsx`（新增）。
- `desktop/src/personal-agent/ConversationPanel.tsx`：顶部渲染 `TurnTraceCard`；正文 `[E#]` 引用按钮化并触发带偏移的实时核验与预览。
- `desktop/src/personal-agent/ConversationPanel.test.tsx`：新增“过程工作单摘要 + 点击 `[E1]` 带偏移打开原文”用例。
- `desktop/src/personal-agent/EvidenceReview.tsx`：预览目标透传 `asset_id/version_id/start/end/quote`。
- `desktop/src/views/DocumentPreviewModal.tsx`：`PreviewTarget.focus` 扩展偏移/引文字段，提取正文按 `quote` 高亮 `<mark>`，失效时诚实提示。
- `desktop/src/personal-agent/types.ts`、`api.ts`、`workspace.css`：轨迹类型/接口与样式。

**数据库迁移版本：v23（`0023_pa_turn_traces`，仅增量建表与索引，无破坏性改动）**。

---

## 3. 依赖与包体增量声明

- 未新增任何第三方 pip / npm 依赖；未改动 `core/shiyuan-core.spec`。
- 轨迹清洗与持久化均为 Python 标准库实现；前端仅新增 React 组件与 CSS。
- 未引入重型依赖；177 MB 零重依赖红线保持。

---

## 4. 测试矩阵

| 门禁 | 命令 | 退出码 | 通过 / 失败 / 跳过 | 备注 |
| --- | --- | --- | --- | --- |
| 测试金字塔 · 全量 | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | UNIT 25 passed（1007 deselected）；RANKING 110 passed；PG_CORE 114 passed；失败 0 | `CLEANUP_OK: True` |
| 冻结附件（5 份，含 15 项 grounding / 9 项 scope） | 临时目录复制 `docs/fixtures/*.py.txt` 后 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`（`PA_SCOPE_ISOLATED=1`） | 0 | 51 passed | `CLEANUP_OK: True` |
| 前端 Vitest | `npm test -- --run`（`desktop/`） | 0 | 13 个测试文件 / 109 passed | 含 `TurnTraceCard.test.tsx` 3 项与新增 ConversationPanel 用例 |
| 前端类型检查 | `npx tsc --noEmit`（`desktop/`） | 0 | — | 无类型错误 |
| 代码卫生 | `git diff --check` | 0 | — | 仅 LF→CRLF 提示，无空白错误 |
| 临时 PG / 目录清理 | 运行器 `finally` + 临时目录复核 | — | — | `CLEANUP_OK: True`，无 `shiyuan_*` 残留 |

---

## 5. 修前 vs 修后真实返回对比案例

### 案例 1：SSE 事件流与轨迹持久化

问题：`远帆采购第一批的付款顺序和验收要求是什么？`（`execution_mode="direct"`，`SHIYUAN_PA_AGENT_LOOP=on`，Fake Provider）

**修前（M1 结束时）**
- SSE 事件：`started → progress ×2 → evidence ×2 → block ×2 → done`
- 无 `trace_step` 事件；无 `pa_turn_traces` 表与行；`messages` 列表无 `trace_summary`；无 `/trace` 接口。

**修后（M2）**
- SSE 事件名：
  ```json
  ["started","progress","progress","evidence","trace_step","trace_step","trace_step","evidence","block","block","done"]
  ```
- `trace_step` 真实事件（3 条）：
  ```json
  [
    {"kind":"tool","tool":"search_kb","status":"ok","summary":"检索「远帆采购第一批」命中 0 条","hits":0,"elapsed_ms":12,"query":"远帆采购第一批"},
    {"kind":"tool","tool":"read_chunk_window","status":"ok","summary":"读取 E1 原文窗口 54 字","hits":1,"elapsed_ms":1,"docs":["远帆采购第一批正式通知.md"]},
    {"kind":"verification","tool":"verification","status":"passed","summary":"核验通过 1 条","hits":0,"elapsed_ms":0}
  ]
  ```
- `GET .../messages/{message_id}/trace` 真实返回摘要：
  ```json
  {
    "trace_id": "patrace_4c91994f0163",
    "execution_mode": "direct",
    "steps": [ /* 上述 3 步 */ ],
    "excluded_sources": [],
    "verification": {"passed": 1, "blocked": 0, "repair_attempted": false, "issues": []},
    "usage": {
      "calls": 4, "input_tokens": 2098, "output_tokens": 223, "estimated_cost": 0.0,
      "models_used": ["stub-fast-model", "stub-main-model"],
      "by_model": [
        {"model": "stub-fast-model", "tier": "fast", "calls": 1, "input_tokens": 199, "output_tokens": 6},
        {"model": "stub-main-model", "tier": "main", "calls": 3, "input_tokens": 1899, "output_tokens": 217}
      ]
    },
    "trace_summary": {
      "doc_count": 1, "steps_count": 3, "excluded_count": 0, "excluded_draft_count": 0,
      "memory_recalled_count": 0, "memory_used_count": 0,
      "verified_passed": 1, "verified_blocked": 0, "verified_total": 1, "has_blocked": false
    }
  }
  ```
- 幂等重放：同 `request_id` 再次 POST 返回 `replayed=true`，`pa_turn_traces` 行数保持 1。
- 敏感信息扫描：全字段 JSON 未命中 Windows/Unix 绝对路径、SQL、堆栈或 `sk-*` 密钥。

### 案例 2：前端回答顶部工作单与 `[E1]` 行内引用直跳

**修前**
- 回答卡片只有范围徽标与“记住这条”按钮；正文中的 `[E1]` 为不可点击纯文本；打开预览仅传 `page/sheet/snippet`，提取正文无高亮。

**修后（Vitest 实际渲染结果）**
- 回答顶部出现折叠摘要：`检索 1 份文档 · 排除 0 份 · 采纳 0 条记忆 · 核验 1/1 通过`（`TurnTraceCard` 展开后加载四块明细，被拦截项带 `.pa-trace-blocked` 高亮）。
- 正文 `[E1]` 渲染为 `aria-label="跳转到原文引用 [E1]"` 按钮；点击后触发 `POST .../citations/1/review`，随后弹出预览弹窗 `正式通知.md 的预览`，顶部显示 `命中原文 · 第 1 页`，正文摘录高亮；定位失效时显示“原文已变更或移出，无法精确高亮”。
- 新增测试 `TurnTraceCard.test.tsx`（3 passed）与 `ConversationPanel.test.tsx` 第 7 项（通过）。

---

## 6. 未完成项、已知限制与下阶段建议

- **已知限制**
  1. `trace_step` 在模型回路完成后、最终证据/文本块推送前统一发射，尚未逐条在工具执行瞬间流式下发（事件顺序与内容已完整保留）。
  2. 列表接口的 `trace_summary` 只含计数与核验统计；完整步骤需展开时调用 `/trace` 拉取。
  3. 旧单轮路径轨迹的步骤为检索/记忆/核验三类业务摘要，不含工具回路细粒度步骤。
  4. 行内引用仅识别 `[E#]` 形式，旧文本中的 `[1]` 仍由“查看原文”按钮处理，避免破坏既有测试与兼容性。
- **下阶段建议**
  - 按施工单进入 **M3**：Migration v24 四层透明记忆 + 冲突裁剪 + 懒加载 Skills + MemoryPanel 4 标签页。
