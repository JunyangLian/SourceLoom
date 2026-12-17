# Personal Agent（Beta 2）工程实现与验收报告

- **基线日期**：2026-12-16
- **应用版本**：`0.9.0`（产品版本号保持不变；Beta 阶段里程碑为 Beta 2）
- **数据库迁移**：PostgreSQL Schema `11 -> 12`（`0012_personal_agent_tasks`：`pa_tasks`、`pa_checkpoints`）
- **测试环境**：隔离 PostgreSQL 18.7（`127.0.0.1:56886`，临时目录运行，未接触任何个人生产库）、Python 3.10.1、Node v24.14.0、Vitest 2.1.9、Chromium（内置测试浏览器）

---

## 1. 改动清单与核心接口

### 1.1 后端改动
- [`core/shiyuan/db.py`](../../core/shiyuan/db.py)：`SCHEMA_VERSION` 升级至 `12`。
- [`core/shiyuan/migrations/__init__.py`](../../core/shiyuan/migrations/__init__.py)：追加不可变增量迁移 `Migration(version=12, name="0012_personal_agent_tasks")`，创建 `pa_tasks` 与 `pa_checkpoints`（保留迁移 9–11 不变）。
- [`core/shiyuan/personal_agent/__init__.py`](../../core/shiyuan/personal_agent/__init__.py)：导出 `build_router`。
- [`core/shiyuan/personal_agent/models.py`](../../core/shiyuan/personal_agent/models.py)：严格 Pydantic 输入输出模型（`extra="forbid"`）与结构化 `PaError`。
- [`core/shiyuan/personal_agent/evidence.py`](../../core/shiyuan/personal_agent/evidence.py)：
  - 复用 `task_context.build` 执行只读零模型候选检索，并按 `ws-v1` 折叠文本与 `quote_hash` 唯一锚定摘录（同片段重复短语拒绝猜测首个位置，返回 `ambiguous_match`）。
  - 支持 `focus_asset_id` 针对已变更文件定向查找当前可用版本的新出处。
  - 按 §6.2 四级优先级（`unavailable` → `changed` → `pending` → `current`）在同一库快照内复核引用，严禁跨库替代与失效原文泄露。
- [`core/shiyuan/personal_agent/tasks.py`](../../core/shiyuan/personal_agent/tasks.py)：多任务分页/过滤、检查点不可变追加、`base_revision` 乐观并发行锁、`request_id` + `request_hash` 幂等与冲突拦截、只读复核与级联删除。
- [`core/shiyuan/personal_agent/router.py`](../../core/shiyuan/personal_agent/router.py) & [`core/shiyuan/api.py`](../../core/shiyuan/api.py)：挂载 `/api/personal-agent/*`（仅本机桌面令牌可访问，不扩大 `_EXTERNAL_GET_PATHS` / `_EXTERNAL_POST_PATHS`）。

| HTTP 接口 | 职责 | 关键行为 |
| --- | --- | --- |
| `GET /api/personal-agent/tasks` | 任务列表分页与目标过滤 | `limit=1..100`，按 `(updated_at DESC, task_id ASC)` 稳定排序，仅返回摘要与 `revision` |
| `POST /api/personal-agent/candidates` | 只读候选收集 | 复用 `task_context.build` 与可选 `focus_asset_id`；`0` 模型调用；范围失效返回 `409 scope_unavailable` |
| `POST /api/personal-agent/tasks` | 首次保存（`revision=1`） | 事务写 `pa_tasks` + `pa_checkpoints`，验证 `request_id` 与范围内合法引用 |
| `GET /api/personal-agent/tasks/{task_id}` | 跨重启恢复任务 | 返回 `{task, checkpoint, review}`；库被移除时仍 200 返回笔记与 `scope_issue` |
| `PUT /api/personal-agent/tasks/{task_id}` | 保存新检查点 | `FOR UPDATE` 校验 `base_revision`（冲突 409 `revision_conflict`），范围不可变，新引用重验 |
| `GET /api/personal-agent/tasks/{task_id}/history` | 只读历史检查点 | 按 `revision DESC` 返回历史文本与保存时的引用元数据 |
| `POST /api/personal-agent/review` | 复制前及切回窗口核验 | 只读重验当前选择，返回 `checked_at` 与 `stale_revision` |
| `DELETE /api/personal-agent/tasks/{task_id}` | 删除 Beta 任务 | 校验 `revision`，事务级联删除，不动源文件与旧任务表 |

### 1.2 前端与文档改动
- [`desktop/src/api.ts`](../../desktop/src/api.ts)：薄导出 `request` 与保留状态码及 `code/currentRevision` 的 `ApiError`。
- [`desktop/src/personal-agent/`](../../desktop/src/personal-agent/)：新增 `types.ts`、`api.ts`、`TaskPicker.tsx`、`EvidenceReview.tsx`、`History.tsx`；扩展 `brief.ts`、`Workspace.tsx`、`workspace.css`，保留兼容旧草稿键 `sourceloom.personal-agent.draft.v1`。
- 测试：新增 [`core/tests/test_personal_agent.py`](../../core/tests/test_personal_agent.py)、[`core/tests/test_personal_agent_evidence.py`](../../core/tests/test_personal_agent_evidence.py)、[`desktop/src/personal-agent/Workspace.beta2.test.tsx`](../../desktop/src/personal-agent/Workspace.beta2.test.tsx)；更新 [`core/tests/test_task_context.py`](../../core/tests/test_task_context.py)（断言 `[10, 11, 12]`）、[`desktop/src/personal-agent/Workspace.test.tsx`](../../desktop/src/personal-agent/Workspace.test.tsx) 及 [`desktop/src/App.test.tsx`](../../desktop/src/App.test.tsx)。

---

## 2. 数据库升级与事务回滚验证

- **11 → 12 增量迁移**（`test_migration_from_11_preserves_data_and_is_idempotent`）：先在 schema 11 下写入光源、旧 `task_contexts / task_decisions` 及 `smart_search_sessions`，再执行 `migrations.apply_all(conn)`，返回 `[12]`；二次调用返回 `[]`，既有光源、旧任务与智能检索会话完整可读。
- **失败事务回滚**（`test_transaction_rollback_leaves_no_half_records`）：模拟写 `pa_checkpoints` 抛出异常后，确认 `pa_tasks` 与 `pa_checkpoints` 记录数均为 `0`，无半条写入。
- **API 鉴权隔离**（`test_personal_agent_auth_rejects_anonymous_and_external_tokens`）：开启 `SHIYUAN_API_AUTH=on` 时，无令牌返回 `401`，外部 Agent 令牌返回 `403`，本机桌面令牌返回 `200/201`。

---

## 3. PA01–PA16 验收结果总表

测试数据来源：[`docs/fixtures/personal_agent_beta2_cases.json`](../fixtures/personal_agent_beta2_cases.json)（16 个隔离样例）。每条测试均在独立 PG Schema 下断言零 `BETA_SCOPE_CANARY_42` 跨库泄露、零 `task_contexts / task_decisions / smart_search_sessions` 写入及零模型调用。

| 编号 | 操作 | 预期 | 实际 | 证据 | 结论 |
| --- | --- | --- | --- | --- | --- |
| PA01 | 在 A 库保存任务并选中合同（72 小时）与方案（交付清单），重开任务 | 两引用为 `current`，无变更提示，列表与重开不改 `revision` | `state=["current","current"]`，进度与下一步完整恢复，`revision=1` 与 `updated_at` 不变，原件哈希不变；浏览器刷新重开一致 | `test_pa01_reopen_unchanged_preserves_state_and_zero_writes`；E2E Step C | 通过 |
| PA02 | 向 A 库新增 12 份同主题文档把原合同挤出候选前 8 名，重开任务 | 原引用仍独立核验为 `current`，不受候选排名影响 | 候选 `evidence` 已不含原 `chunk_id`，重开仍正确核验 `a1/a2` 为 `current` | `test_pa02_candidate_rank_shift_still_verifies_saved_ref_as_current` | 通过 |
| PA03 | 在 `version_candidates` 构造同 source/asset `pending` 候选且保持旧版可用 | `a1` 为 `pending`、`a2` 为 `current`，不自动采纳新版、默认不附带正文 | `a1.state="pending"`，交接稿放入「待复核」且不附带原文，用户显式勾选确认后才附带 | `test_pa03_pending_update_keeps_old_version_usable_without_auto_attaching`；`Workspace.test.tsx` | 通过 |
| PA04 | 合同替换为 v2（96 小时）后重开，再查找新版替换保存，查历史 | 原 `a1` 标 `changed` 且不显示 72h；替换并保存第 2 次后含 96h，第 1 次历史仍指旧版 | 受控覆写与真实 `selection_mode` 覆写均转 `changed`；E2E 完成替换并保存第 2 次，历史第 1 次仍为 `ver_a7053347496e` | `test_pa04_adopted_version_change_controlled_and_explicit_replacement`、`test_pa04_real_selection_mode_overwrite_and_adopt_workflow`；`evidence-changed.png`、`handoff-preview.png` | 通过 |
| PA05 | 保持 `location_id` 不变，将其 `asset_id` 改绑到另一资产 | `a1` 标 `unavailable`，禁止按路径/文件名自动改绑 | `state="unavailable"`，`reason="asset_replaced"`，`snippet=None`、`path=None` | `test_pa05_location_reassigned_to_different_asset_is_unavailable` | 通过 |
| PA06 | 将合同 `asset_locations.selected` 置为 `0` 取消入库 | `a1` 标 `unavailable` 且不返回路径与正文，`a2` 保持正常 | `a1.state="unavailable"`、`path=None`、`snippet=None`、`a2.state="current"` | `test_pa06_unselected_location_hides_path_and_text` | 通过 |
| PA07 | 先停用 A 库、再 `remove_source` 移除 A 库（保留同名 B 库） | 标 `unavailable`、`scope_issue` 提示、不跨库查 `BETA_SCOPE_CANARY_42`、笔记可读 | 返回 200 与 `scope_issue`，`POST /candidates` 拒绝 409，无金丝雀字符串，可仅复制笔记；E2E Step G 验证通过 | `test_pa07_paused_and_removed_source_keep_notes_without_cross_library_fallback`；E2E Step G | 通过 |
| PA08 | 两独立 PG 连接同时基于 `revision=1` 并发保存（含同 `request_id` 重试与 `PUT/DELETE` 抢占） | 仅一方成功，另一方 409，无半条检查点，前端 409 保留本地文字 | Barrier 并发仅 1 次成功、`revision=2`，另一连接 409 `revision_conflict`；前端测试验证 3 项恢复按钮与本地草稿保留 | `test_pa08_real_concurrent_updates_allow_at_most_one_winner`、`test_concurrent_same_request_id_and_put_vs_delete_race`；`Workspace.beta2.test.tsx` | 通过 |
| PA09 | 新建/更新传入 B 库引用或篡改 `quote_hash`；`POST /review` 传 B 引用 | 保存 409 整次拒绝且不泄露 B 内容；`review` 仅标 `scope_mismatch` | 保存返回 409 `reference_changed`，`revision=1` 与历史不变，响应无金丝雀；`review` 标 `unavailable/scope_mismatch` | `test_pa09_rejects_foreign_or_forged_refs_without_leaking` | 通过 |
| PA10 | 以空引用列表新建、重开、更新并复制纯文字任务 | 正常保存、重开、历史与复制，不生成虚构出处 | `references=[]` 正常升版至第 2 次并可纯文字交接；E2E 完成 Task 2 纯文字保存与删除 | `test_pa10_text_only_crud_list_history_and_readonly_invariants`；E2E Step B & F | 通过 |
| PA11 | 从旧 `sourceloom.personal-agent.draft.v1` 载入，模拟首次保存失败与成功 | 失败保留旧草稿，成功后清除且同 `request_id` 重试不建重复任务 | 失败后 `localStorage` 键仍在，恢复网络点击保存沿用原 `request_id` 完成后清除旧键 | `Workspace.beta2.test.tsx`（「PA11: 旧草稿首次保存失败时保留…」） | 通过 |
| PA12 | 删除 Beta 任务后检查原文件、`task_contexts/decisions`、`smart_search` 与 MCP | 仅删对应 Beta 任务，原文件、索引、旧任务与 MCP 均不受影响 | `task_contexts/decisions` 与 `smart_search` 列表均无 Beta 记录，MCP 按 ID 拒访且删除后原文档哈希不变 | `test_pa12_beta_and_legacy_tasks_smart_search_mcp_stay_isolated`；E2E Step F | 通过 |
| PA13 | 同一 chunk 构造两个不同摘录点，仅选后者；另测同 chunk 重复短语 | 重开精确回显后者，不误选前者；重复短语拒绝猜测首个位置 | 后者 `quote_hash/start/end` 精准恢复；`locate_snippet` 对重复短语返回 `(None, "ambiguous_match")` | `test_pa13_same_chunk_distinct_excerpts_and_ambiguous_phrase_guard` | 通过 |
| PA14 | 打开任务后令 `a1` 失效，请求复制或预览交接稿 | 复制前重验提示变化并暂停复制，允许改仅复制笔记 | 后端 `POST /review` 检出 `unavailable`；前端检测到降级后阻断 `clipboard.writeText`、刷新预览并提供仅复制笔记 | `test_pa14_pre_copy_review_detects_invalidation_after_open`；`Workspace.beta2.test.tsx` | 通过 |
| PA15 | 显式以 `source_id=null` 建跨库任务，选 A/B 引用后停用 A 库 | A 引用 `unavailable`，B 引用 `current`，任务仍保持全部知识库 | `task.source_id is None`，`items` 分别为 `["unavailable","current"]` 并保留 B 的 `120 小时` 正文 | `test_pa15_global_scope_task_verifies_each_ref_by_own_source` | 通过 |
| PA16 | A 库查询「海上试验」；另在 `max_chars=200` 查多篇长文 | 明确区分 `no_match` 与 `budget`，不声称整库绝对不存在 | 分别返回 `{"topic":"海上试验","reason":"no_match"}` 与 `reason="budget"`，文案限定「本次未找到 / 受篇幅限制未收录」 | `test_pa16_distinguishes_no_match_and_budget_limits` | 通过 |

---

## 4. 关键界面实测截图

1. **多任务列表与范围区分**（[task-list.png](../assets/personal-agent-beta2/task-list.png)）
   ![我的任务列表](../assets/personal-agent-beta2/task-list.png)
2. **合同换版后「需要复核（版本已变）」与「已选依据（版本未变）」分离提示**（[evidence-changed.png](../assets/personal-agent-beta2/evidence-changed.png)）
   ![依据变更复核](../assets/personal-agent-beta2/evidence-changed.png)
3. **显式替换新版（96 小时）保存第 2 次检查点与交接稿 Markdown 预览**（[handoff-preview.png](../assets/personal-agent-beta2/handoff-preview.png)）
   ![交接稿预览](../assets/personal-agent-beta2/handoff-preview.png)

---

## 5. 回归对比与性能样本

### 5.1 基线与最终回归（第 10.3 节命令）

| 检查项 | 变更前基线 | Beta 2 最终结果 | 退出码 |
| --- | --- | --- | --- |
| 既有后端 9 组回归（`test_task_context.py` 等 9 个文件） | `101 passed`（238.87s） | `101 passed`（252.23s） | `0` |
| Beta 2 后端测试（`test_personal_agent.py` + `test_personal_agent_evidence.py`） | 未创建 | `21 passed`（52.54s） | `0` |
| 前端 Vitest（5 个测试文件） | `48 passed`（4 文件） | `54 passed`（5 文件，27.98s） | `0` |
| 前端 `tsc --noEmit && vite build` | `0`（`Workspace` 独立 chunk） | `0`（`Workspace-KhNwW9mv.js` 36.62 kB 懒加载） | `0` |
| `git -c core.safecrlf=false diff --check` | 未运行 | 无格式/冲突错误 | `0` |

### 5.2 性能采样（100 项合成任务 & 单任务 8 条引用，隔离 PostgreSQL 18.7，0 LLM 调用）

| 测量项 | 冷启动（ms） | 热运行 12 次中位数 P50（ms） | P95（ms） | 最小值 / 最大值（ms） | 模型调用次数 |
| --- | --- | --- | --- | --- | --- |
| 100 项任务列表首屏（`GET /tasks?limit=20&offset=0`） | `7.48` | `6.29` | `7.21` | `5.69 / 8.02` | `0` |
| 单任务 8 引用重开复核（`GET /tasks/{id}`） | `9.68` | `9.23` | `10.15` | `8.09 / 13.36` | `0` |
| 单任务 8 引用复制前复核（`POST /review`） | `9.67` | `9.27` | `10.18` | `8.96 / 10.41` | `0` |
| 单任务候选收集与首卡构建（`POST /candidates`） | `29.12` | `17.78` | `25.68` | `16.59 / 26.11` | `0` |

---

## 6. 缺陷发现、已知限制与未测范围

1. **联调过程中发现并修复的问题**：
   - **重开保存 422 校验失败**：`GET /tasks/{id}` 回传的 `review.items[].ref` 携带展示元信息（`name/page/sheet`），在替换为新版后点击「保存进度」时被直接回传给带 `extra="forbid"` 的 `RefInput`；已在 `desktop/src/personal-agent/api.ts` 新增 `pickRefInput` 剥离展示字段并补充回归断言。
   - **加载慢时无法切换其他任务与弃稿脏状态滞留**：`Workspace.tsx` 原在 `busy` 期间禁用「我的任务」按钮且 `confirmDirtyAction("discard")` 在异步加载完成前未先清本地状态；已改为仅在 `saving` 时锁定并先清空被放弃草稿，确保后发切换可抢占且乱序响应不覆盖当前视图。
2. **已知限制与未测范围**：
   - **已实现并验证**：Schema 12 迁移与回滚、8 个 HTTP 接口、PA01–PA16 全部 16 项案例、前端交互/冲突恢复/降级测试、隔离 PG + Uvicorn（`SHIYUAN_API_AUTH=on`）+ Chromium E2E 全流程（含 960×640 响应与三张实测截图）。
   - **未测范围**：未重新打包与安装原生 Windows x64 NSIS 安装包（`SourceLoom_0.9.0_x64-setup.exe`）；未在万级以上真实个人生产文档库规模下测算长期延迟。
   - **明确未推进项（留待 Beta 3+）**：不自动对比跨文档数值分歧（Beta 3）、不主动生成决策建议（Beta 4）、不开放 Beta 任务到外部 MCP 连接（Beta 5）、不设后台定时主动提醒（Beta 6）。
