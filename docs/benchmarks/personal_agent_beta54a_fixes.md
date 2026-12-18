# 拾源 Personal Agent Beta 5.4A 评审修复与验收报告

- 日期：2026-12-17
- 依据：[PERSONAL_AGENT_BETA54A_REVIEW_20261217.md](../PERSONAL_AGENT_BETA54A_REVIEW_20261217.md)（第 1 节 7 项、第 2 节停止条件、第 3 节复跑）
- 基线：上轮 5.4A 交付（Schema `v18`，本地未提交）；本轮结果：**Schema `v19` / `0019_personal_agent_followup_review`**
- 模型审计另见：[PERSONAL_AGENT_MODEL_AUDIT.md](../architecture/PERSONAL_AGENT_MODEL_AUDIT.md)
- 范围：停止在 5.4A 后端修复与验证；**未进入 5.4B，未打包、未推送、未发布**。上轮报告 [personal_agent_beta54a_followups.md](personal_agent_beta54a_followups.md) 保留为历史记录。

> 模型路径声明：本轮全部自动化都用离线规则引擎 + `knowledge._request` 替身完成，未接真实联网模型。真实联网联调见审计文档第 10 节（未验证，原因：本机无获授权的独立模型配置）。

---

## 1. 总览

| 检查 | 结果 |
|---|---|
| 独立补测 7 项（修复前，隔离 PostgreSQL 18.7） | **7 failed / 29.88s**（逐项输出见第 2 节） |
| 独立补测 7 项（修复后） | **7 passed / 28.91s**，退出码 0 |
| 合入长期回归后的 `test_personal_agent_beta54a_followups.py` | **34 passed**（原 14 项适配后 + 评审 7 项 + 相邻场景 13 项） |
| `test_personal_agent_beta54a_semantics.py` | 3 passed（未改动） |
| 全量后端回归（PA 16 文件 + 旧入口 11 文件 + 复制的 review 探针 7 项） | 收集 266 项 → **`266 passed, 0 failed, 0 skipped`，1652.09s**，`RUN_EXIT=0` |
| 桌面端 Vitest | `Test Files 11 passed (11)`，`Tests 94 passed (94)` |
| 桌面端生产构建 | `tsc --noEmit && vite build` → `✓ built in 2.21s`，退出码 0 |
| `git -c core.safecrlf=false diff --check` | 退出码 0 |

---

## 2. 七项问题：修复前后对照

以下"修复前"输出为在隔离 PostgreSQL 18.7 上复跑随附补测时逐项打印的实测值。

### P0-1 引用与模型选中片段一致（`selected_second_ref`）

| | 实测 |
|---|---|
| 修复前 | 替身选 `C2`，摘要取 C2（45 秒），但 `evidence[0].snippet` 仍是 C1（"不足 30 秒"）——`chosen` 过滤后按数量截取 `refs`，所有证据共用候选 1 的位置元数据 |
| 修复后 | 摘要、`evidence[0].snippet` 均为 45 秒；`evidence` 的长度与所选编号数一致 |

做法（`followups.py`）：
- 调用模型前，每个候选编号绑定自己的 `{cid, clause, ref, excerpt, snippet}`；模型选择后**整体投影**被选中的绑定，摘要取所选第一条，`evidence_json` 逐条写入各自的 `ref/snippet/page/sheet/heading`。
- 新增回归 `test_review_model_selection_projects_bound_references`：C2 单选；`C1+C3` 非连续多选（两条未决说明分属不同标题，`heading` 分别为 `组会纪要 > 第一轮问卷` 与 `组会纪要 > 第二轮问卷 > 补充说明`，`start` 不同，逐条 `verify_references` 的 `snippet` 与各自引用一致）；页码/工作表用 `_evidence_payload` 纯函数校验。
- 模型返回非法编号仍走原 `invalid_model_json` 本地降级（既有用例保持通过）。

### P0-2 跟进任务的生命周期和范围隔离（`deleted_task_stops_scoped_search`）

| | 实测 |
|---|---|
| 修复前 | 限定甲库任务的跟进在任务经 API 删除后，后台仍从乙库送出 1 条发现 |
| 修复后 | 任务删除时关停其跟进（`cancelled / task_deleted`），旧结果全部失效并清除派生正文，后台核对跳过，不发任何网络/模型请求 |

做法：
- [tasks.py](../../core/shiyuan/personal_agent/tasks.py) `delete_task` 在同一事务内调用 `followups.handle_task_deleted(conn, task_id)`：把 `task_id` 或 `scope_task_id` 指向该任务的 `active/paused` 跟进改为 `cancelled`，原因 `task_deleted`，其 finding 统一失效。接口返回仍是 `{"deleted": true}`，不改既有响应形状。
- `_resolve_scope` 统一返回 `(source_id, 阻断原因)`：`scope_type=source` 缺 `scope_source_id` → `scope_unspecified`，库不存在/停用 → `source_unavailable`；`scope_type=task` 缺任务 → `scope_unspecified`，任务不存在 → `task_deleted`，绑定库停用 → `source_unavailable`。**缺任务、任务被删或来源失效必须阻断，绝不退化成全部资料**；普通 `scope_type=all` 与既有任务但未限定仍默认跨库。
- 创建时：`scope_type=task` 必须有 `task_id`（否则 422）；`task_id` 不存在 404。
- 后台每轮先核对范围，失效即关停（只计 `stopped`，不检索、不送模型）。
- 幂等键：未显式给出的幂等键把 `scope_type|scope_source_id|task_id` 纳入哈希，同一缺口改范围得到新跟进；显式 `idempotency_key` 在不同范围复用时返回 `409 idempotency_scope_conflict`。
- 删除对话预览新增 `followups: {total, active}`（[memories.py](../../core/shiyuan/personal_agent/memories.py) `preview_conversation_delete`），删除对话仍级联清除跟进与发现。
- Schema v19 迁移钩子 `followups.reconcile_orphans` 校正旧库孤儿：限定任务已删、限定知识库已停用/缺失的 `active/paused` 跟进一并关停。

### P0-3 资料撤出、改版及并发操作（`withdraw_during_review`）

| | 实测 |
|---|---|
| 修复前 | 第二连接在模型返回前撤出原件；运行结果 `ready=1`、库内 `ready=1`；默认列表复核后 0 条，但跟进详情仍带旧摘录（`old_excerpt=True`） |
| 修复后 | 运行结果 `ready=0`（`abandoned=1`），库内 `ready/reviewing=0`，默认列表 0 条，详情无旧摘录，失效记录只留原因 `evidence_unavailable` 与身份 |

做法：
- 模型等待前先提交复核占用的短事务；**等待结束、写入前**在一个短事务内重新检查：跟进仍 `active` 且 `revision` 未变、后台开关仍开、依赖对象（对话/任务/记忆）仍在、范围仍有效、所选引用的 `verify_references` 仍为 `current`。任一不满足则写入 `invalidated`（原因分别 `followup_cancelled / followup_paused / followup_changed / background_disabled / task_deleted / evidence_unavailable` 等），不保存摘要与摘录。
- 统一失效投影 `_invalidate_finding`：清空 `summary`（改为固定原因说明）、`evidence_json`、`pending_json`、`model_json`，记录 `prev_state`；只保留 `finding_id/followup_id/version_id/asset_id/依赖身份/silence_reason`。
- `list_findings`、`get_followup`（详情）、`feedback_finding`（含已关闭/已解决卡片回放）全部走同一 `_refresh_finding`，失效项默认不返回，仅 `include_candidates=true` 时以失效原因与身份出现。
- 关停语义：`resolved`（用户点已解决/找到材料）把 ready 保留为 `resolved`、候选记 `dismissed`；`cancelled / expired / 范围失效 / 后台关闭` 一律失效并清除派生正文。
- 回归：`test_review_withdraw_during_review_discards_result`、`test_review_cancel_pause_version_change_and_background_off_during_review`（复核中取消、暂停、原件被替换为新版本、关闭后台）、`test_review_late_response_after_resolution_and_wrong_link_replay`（用户已解决后的迟到响应、错误关联后同片段新版不重推、已关闭卡片回放清除正文）。

### P1-1 批量扫描游标与漏检（`batch_progress`）

| | 实测 |
|---|---|
| 修复前 | 先导入 21 份无关文件再导入目标；连续 4 轮 `checked_until` 不变，目标命中 0 次（每轮回退 15 分钟取最早 20 项，填满后一直处理同一前缀） |
| 修复后 | 有限批次持续推进，4 轮内目标命中 1 次（探针中 `checked_until` 打印相同是因为同秒创建，实际复合游标 `cursor_json` 按版本 ID/位置 ID 在同一时间戳内翻页） |

做法：
- Schema v19：`pa_followups` 增加 `cursor_json`（`{at, version_id, location_id}`）与 `lookback_at`；`checked_until` 保留为兼容展示字段。
- 前向查询使用复合游标 `(available_at, version_id, location_id) > (?,?,?)`，推进到最后一项；查询里直接用 `EXISTS` 做主体预筛。
- 回看补查单独一轮：从 `lookback_at`（默认游标前 24 小时）到游标位置之间取最近 `LOOKBACK_BATCH=10` 项，与正向批次分开计数；延迟确认的版本由回看命中。
- 建立跟进时的现状查询：从最早可用版本起取 `INITIAL_BATCH=200` 项（经主体预筛），头部已处理完；游标停在第 200 项而不是"现在"，其余由后台继续，不再丢掉 201 项之后且早于回看窗口的版本。
- 回归：`test_review_batch_progress_with_composite_cursor`（探针原样）、`test_review_forward_cursor_passes_initial_batch_and_lookback_catches_late_confirmation`（210 份主体词相关文件占满首批 → 后台推进命中；`pending` 版本确认后由回看命中；撤出后再选入不重推已失效结果）。

### P1-2 模型调用幂等与重复计费（`disagreement_charged_once`）

| | 实测 |
|---|---|
| 修复前 | 同一资料替身始终选空：3 次 `run` → 3 次模型调用、3 条 `cognitive_usage_ledger` 记录（候选去重键含静默原因、预检用缺省原因，永远匹配不上） |
| 修复后 | 同一输入只调用并记账 1 次，写 1 条 `candidate / model_rule_disagreement`，后续 `run` 记 `duplicate` |

做法：
- Schema v19：`pa_findings` 增加 `review_key`、`claimed_at`、`prev_state`、新状态 `reviewing`；唯一索引 `(followup_id, review_key) WHERE review_key IS NOT NULL`；静态候选去重索引改为 `(followup_id, dedup_key) WHERE review_key IS NULL`，两类行互不冲突。
- `review_key = sha256(跟进 ID, 排序后的直接候选片段集合)`：与内容哈希、静默原因无关，状态与原因作为结果写在**同一行**。
- 调用模型前用一条 `INSERT ... ON CONFLICT DO UPDATE ... WHERE state='reviewing' AND claimed_at < 10 分钟前 RETURNING` 原子占用；并发/手动与后台重叠时后者直接跳过；崩溃遗留的 `reviewing` 超时可重占，不会永久卡住。
- 账本按实际请求记录：占用先提交，模型调用后 `resume_model._invoke_json_model` 记账一次，**不删账本行去重**。
- 回归：`test_review_disagreement_is_charged_once_across_reruns_restart_and_copies`（3 轮 + 新连接重启 + 同内容副本入库 + 重解析，始终 1 次调用 1 条账本）、`test_review_concurrent_runs_claim_the_review_once`（两连接并发，1 次调用 1 条账本 1 条 ready）。

### P1-3 研究轮次、适用对象与"只提到未给出答案"（`inline_round`、`gap_is_not_answer`）

| | 实测 |
|---|---|
| 修复前 | 跟进第一轮，正文写"星桥研究第二轮问卷：…" → 出卡并提示"原文未标明适用轮次"；"星桥研究的样本排除标准尚未确定，等待导师确认" → 出卡当作依据 |
| 修复后 | 正文明确"第二轮"→ `candidate / cohort_mismatch:第二轮`，0 条 ready；"尚未确定"→ `candidate / answer_not_settled`，0 条 ready |

做法（`judge_clause` / `extract_clauses`）：
- 轮次与分组从"标题 + 正文"联合提取（`cohorts = 标题 ∪ 正文`），不再只看标题路径；正文写明其他轮次即进候选。
- 项目实体同时检查标题与正文：标题或正文抽到其他项目（如标题"极光研究规范"而正文写"星桥…"）→ `project_mismatch`，只记待核实候选。
- 适用对象/限定词走 `_must` 全字面命中：缺口写"受试者排除标准"而原文只写"样本排除"→ `qualifier_missing:受试者`。
- 新增未定表述判定 `_UNSETTLED_RE` + 疑问句结尾：命中 `尚未/还未/未确定/待批复/等待/拟…讨论/下次组会/待定/是否/…？` 等 → `answer_not_settled`，只记候选不出卡。**已确定的否定结论（"不再排除"）仍交付**，并附"否定表述"未决条件；带执行日期的确定表述照常交付；采购过期报价仍带"已过期；原决定保留"提示。
- 回归：参数化 `test_review_inline_round_and_object_mismatch_are_candidates`、`test_review_unsettled_mentions_are_not_answers`（4 种未定表述）、`test_review_settled_statements_still_deliver`（否定结论、带执行日期）、`test_review_expired_quote_still_delivers_with_note`。

---

## 3. 第 2 节：停止条件

| 停止条件 | 实现 |
|---|---|
| 找到材料（一次性事项） | `completion.once` 默认 `true`：写入 `ready` 后同一事务把跟进置 `resolved`，`stopped_reason=evidence_found`，之后不再扫描该跟进；持续关注传 `completion={"once": false}` 保持 `active`，后续新版本继续出卡 |
| 用户已解决 | finding 反馈 `resolved`：一次性事项随之 `resolved / user_resolved`；`once=false` 保持 `active`；`wrong_link` 只关该卡片 |
| 关闭整项跟进 | `DELETE /followups/{id}` → `cancelled / user_cancelled`，所有 ready/candidate/reviewing 失效并清除派生正文 |
| 期限 | `due_at` 到达：已有依据按 `resolved / evidence_found` 保留 ready；仍无依据按 `expired / due` 结束并停止检索。建立时已过期的跟进立即结束；无时区的期限按本地时间解析 |
| 暂停与后台开关 | 恢复后从游标补查；复核等待期间暂停/关停后台 → 迟到结果标记 `followup_paused / background_disabled` 并失效 |
| 一次性事项送达后停止重复提醒 | 同一 `review_key` 已存在结果时不再复核；即使重启或副本入库也只有一条 |

新增回归 `test_stop_conditions_due_once_and_user_resolution` 覆盖以上路径。

---

## 4. Schema v18 → v19 迁移验证

新装与升级均在独立 schema 中执行（`test_v18_to_v19_migration_keeps_rows_and_reconciles_orphans`）：

- 在 `v18` 结构中预置：`active` 的孤儿任务跟进（`patask_gone`）、正常 `all` 跟进、一条旧 `ready` 发现；
- `migrations.apply_all` 返回 `[19]`，再次调用返回 `[]`（幂等）；
- 孤儿任务跟进 → `cancelled / task_deleted`，`cursor_json` 默认 `{}`；正常跟进保持 `active`；
- 旧发现保持 `ready`、`summary` 不变、`review_key IS NULL`；
- 新约束可写：`expired` 状态、`reviewing` 状态与 `review_key`；
- `followups.reconcile_orphans` 二次执行返回全 0。

> 提醒：`0019` 把 `pa_findings` 的静态去重唯一索引改为 `WHERE review_key IS NULL` 并新增 review 唯一索引；`pa_followups.status` 约束增加 `expired`。均为增量约束变更，不删除既有行。

---

## 5. 改动文件

- 后端：
  - [core/shiyuan/personal_agent/followups.py](../../core/shiyuan/personal_agent/followups.py)：重写核对流程（候选绑定、稳定复核身份与原子占用、短事务最终复核、统一失效投影、复合游标与回看补查、停止条件、未定表述/轮次/对象判定、孤儿校正、对话删除计数）
  - [core/shiyuan/personal_agent/tasks.py](../../core/shiyuan/personal_agent/tasks.py)：`delete_task` 同事务关停跟进
  - [core/shiyuan/personal_agent/memories.py](../../core/shiyuan/personal_agent/memories.py)：删除对话预览增加受影响跟进数
  - [core/shiyuan/migrations/__init__.py](../../core/shiyuan/migrations/__init__.py)：`0019_personal_agent_followup_review` 与 `_migrate_v19_hook`
  - [core/shiyuan/db.py](../../core/shiyuan/db.py)：`SCHEMA_VERSION = 19`
- 测试：
  - [core/tests/test_personal_agent_beta54a_followups.py](../../core/tests/test_personal_agent_beta54a_followups.py)：原 14 项按新停止语义适配（一次性事项找到即 `resolved`、持续关注用例传 `once=false`、失效项不再保留摘录），并合入评审 7 项 + 相邻场景与迁移验证，共 34 项
- 文档：本文件、[PERSONAL_AGENT_MODEL_AUDIT.md](../architecture/PERSONAL_AGENT_MODEL_AUDIT.md)

---

## 6. 复跑命令

先准备专用临时 PostgreSQL（见[环境说明](../PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md) 第 10 节）并设置 `SHIYUAN_DATABASE_URL`、独立 `SHIYUAN_HOME`、`SHIYUAN_WATCH=0`。

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先配置隔离测试数据库和独立应用目录' }
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    # 1) 原专项（17 项：语义 3 + 跟进 14 已适配并扩充为 34）
    python -B -m pytest -q tests/test_personal_agent_beta54a_semantics.py tests/test_personal_agent_beta54a_followups.py --tb=short
    # 2) 独立补测（7 项，复制到同目录以复用 fixture）
    $review = Join-Path $env:TEMP ('pa54-review-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $review | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $review
    Copy-Item -LiteralPath tests/test_personal_agent_beta54a_followups.py -Destination $review
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta54a_review.py.txt -Destination (Join-Path $review 'test_personal_agent_beta54a_review.py')
    python -B -m pytest -q -s (Join-Path $review 'test_personal_agent_beta54a_review.py') --tb=short
    # 3) 全套 PA 与旧入口
    $pa = @(Get-ChildItem -Path 'tests/test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    $legacy = @(
        'tests/test_agent.py', 'tests/test_task_context.py', 'tests/test_smart_search.py',
        'tests/test_smart_search_eval.py', 'tests/test_knowledge.py', 'tests/test_knowledge_atoms.py',
        'tests/test_knowledge_governance.py', 'tests/test_mcp.py', 'tests/test_selection_versions.py',
        'tests/test_api_auth.py', 'tests/test_v0_8_1_foundation.py'
    )
    python -B -m pytest -q @pa $legacy --tb=short
} finally { Pop-Location }
Push-Location desktop
try { npm.cmd run test -- --silent --reporter=dot; npm.cmd run build } finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

---

## 7. 回归实测汇总

| 套件 | 数量 | 结果 |
|---|---:|---|
| `test_personal_agent_beta54a_followups.py` | 34 | 全部通过（含 7 项评审补测合入 + 相邻场景 + v18→v19 迁移） |
| 独立补测 `test_personal_agent_beta54a_review.py`（复制运行） | 7 | 7 passed |
| 全套 PA 16 文件 + 旧入口 11 文件（含上表 34 项与探针 7 项） | 收集 266 | **266 passed**，0 失败 0 跳过，1652.09s |
| 桌面端 Vitest | 94 | 94 passed |
| 桌面端构建 | — | `✓ built in 2.21s` |
| `git diff --check` | — | 退出码 0 |

离线模型链路实测：模型复核同一输入调用 1 次 / 账本 1 条（含重启、副本、并发两连接）；相左、编号异常、超时、本地限制降级的调用次数与账本一致性均由用例断言。

---

## 8. 回退

1. 先保存工作区快照（本轮与 5.3、5.4A 共享多处未提交文件）。
2. 代码回退到 v18 工作区状态：恢复 `followups.py`/`tasks.py`/`memories.py`/`migrations/__init__.py`/`db.py` 与测试文件到本轮修改前版本。
3. 数据库：已升级到 v19 的隔离库需还原升级前备份或重建 schema（v19 新增列、新状态约束与两个部分唯一索引，不可自动降回）。
