# 拾源 Personal Agent Beta 5.4A「资料到位，主动续接」本地验收报告

- 日期：2026-12-17
- 工作基线：本地 Beta 5.3 修复工作区（Schema `v17`，未提交）→ 本轮升级至 **Schema `v18` / `0018_personal_agent_followups`**
- 依据文档：[PERSONAL_AGENT_PROACTIVITY_20261217.md](../architecture/PERSONAL_AGENT_PROACTIVITY_20261217.md) 第 4 节 5.4A、第 5 节、第 6 节、第 7 节；[前轮修复任务书](../PERSONAL_AGENT_BETA53_FIX_HANDOFF_20261217.md)
- 交付范围：**仅后端 5.4A 最小场景**（静默发现 + 可查看的候选/静默原因 + 最小接口）。5.4B 桌面提示与 5.4C 持续例程按任务书留待本轮评审；未打包、未推送 Git、未发布版本。

> **版本差异声明**：GitHub Release `v0.10.0`（`3285d4e`，Schema `v16`）不包含 5.3 修复与本轮改动。本轮全部代码位于本地工作区；桌面端只补了三条待复核原因文案，没有新增跟进界面。

---

## 1. 本轮做了什么

| 顺序 | 内容 | 结果 |
|---|---|---|
| 1 | 第 5 节：把 4 个语义误判固化为回归用例并修复 `rule_matcher.py` | 动作反转与指标范围变化不再被自动改写；对照组照常演化 |
| 2 | Schema `v18`：新增 `pa_followup_state` / `pa_followups` / `pa_findings`，迁移钩子重核旧的相反冲突提案 | 新装、`v17→v18` 升级与二次启动幂等均通过 |
| 3 | 跟进服务 `core/shiyuan/personal_agent/followups.py`：只读核对、游标、幂等、静默原因、模型可选复核 | 14 项集成用例全部通过 |
| 4 | 最小接口 `/api/personal-agent/followups/*` 与 `/api/personal-agent/findings/*`；API 生命周期启停后台任务；索引完成信号仅作唤醒 | 旧入口（普通检索、智能检索、MCP）对 PA 表读取次数保持 **0** |

---

## 2. 第 5 节：语义误判修复前后对照

原规则为“作答时间不足 30 秒的样本排除”。修复前行为来自对原 `rule_matcher.py` 的实测推演（`_extract_action` 取首个命中动词、`_metric_compatible` 接受子串包含）。

| 新版原文 | 修复前 | 修复后（本轮实测） |
|---|---|---|
| 不足 30 秒的样本**不再排除** | 判为 `unchanged`，把相反的新引用挂到旧结论下 | `insufficient_evidence / action_reversed`；摘记转 `needs_review`，修订号与旧版引用保留，`pa_memory_sources` 不新增新版行 |
| 不足 **45** 秒的样本**不排除** | 判为 `unique_update`，自动改写成 45 秒 | `action_reversed`，说明文字同时提示数值 30 秒→45 秒，交用户复核 |
| **首题**作答时间不足 5 秒的样本排除 | 子串包含判为同一指标，`unique_update` | `metric_scope_changed`：保留原摘记与历史版本，暂缓自动更新 |
| 只把 30 秒调为 **50** 秒（对照组） | `unique_update` | 不变：未锁定摘记自动演化到第 2 版；锁定摘记生成冲突交用户；撤销后转为用户编辑态，再次改版只生成冲突 |

修复要点：

- `_extract_action` 改为定位比较子句之外最靠前的动作动词，并识别紧邻动词的否定及其作用范围（“不再排除 / 不排除 / 无需排除 / 不算有效样本”→ 反转；“X 不保留”→ 排除；“不纳入 / 不计入”本身即排除）。“采用”这类元动词不作为规则动作（“用户已确认星桥研究采用不足 30 秒排除标准”仍识别为排除规则，已锁定决定继续走冲突流程）。
- `_metric_compatible` 只接受归一化后完全一致的指标；“作答”⊂“首题作答”视为范围改变。
- 新增适用对象 `applies_to`（比较子句与动词之间的名词，如“样本”），`unchanged` 与 `unique_update` 都要求动作、对象、轮次/分组限定一致；不一致分别报 `object_changed` / `cohort_mismatch`。
- 零候选时只在该候选仅有一个维度偏离时报告具体原因，多个维度同时偏离仍保守报 `no_matching_rule`（保持 5.3 升级修复的既有判定）。
- 新增原因 `action_reversed` / `metric_scope_changed` / `object_changed` 同步加入 `memories._PRESERVED_RULE_REASONS` 与桌面端 `explainVerifyReason` 文案。
- **旧数据升级**：`0018` 迁移钩子 `maintenance.revalidate_pending_conflicts` 用当前规则重核所有未仲裁冲突提案；动作反转、指标或对象变化的提案标记 `invalidated_by_rule_recheck`，对应摘记转待复核，用户原值与原引用不动。撤销与重新核查复用同一匹配函数，由同一组用例覆盖。

---

## 3. 5.4A 设计落地

### 3.1 数据表（PA 私有，Schema v18）

| 表 | 作用 | 关键字段 |
|---|---|---|
| `pa_followup_state` | 后台开关与状态 | `enabled`、`baseline_at`、`paused_at`、`last_run_at`、`last_error` |
| `pa_followups` | 每项跟进 | 来源对象（`conversation_id`/`message_id`/`task_id` + `source_object_json` 修订号）、`gap_text`、`subject`、`qualifiers_json`、`scope_type`（task/source/all）、`start_ref_json`、`due_at`、`status`、`completion_json`、`reminder_json`、`depends_json`、幂等键、游标 `checked_until` |
| `pa_findings` | 发现与静默候选 | `dedup_key`（唯一：跟进 ID + 内容哈希 + 语义片段 + 静默原因）、`state`（ready / candidate / resolved / dismissed / invalidated）、`silence_reason`、`evidence_json`（引用身份 + 摘录 + 页码 + 标题路径）、`pending_json`、`model_json`、`depends_json`、`version_id`、`observed_at` |

`pa_followups.conversation_id` 对 `pa_conversations` 级联：删除原对话即取消跟进并清除发现。发现表与 `pa_memories` 无任何外键或写入关系。

### 3.2 后台核对流程（`followups.run_once`）

1. **可用资料判定（只读）**：`content_versions` 现行且 `confirmed` + `asset_locations.selected = 1 & AVAILABLE` + `sources.state = active` + `parse_artifacts.state = ok`（当前解析签名）。小精灵暂存（`selected = 0`，版本为 observed 非 current）、手动导入、目录监听走同一条查询。
2. **游标**：每条跟进记录 `checked_until`（按 `available_at = max(observed_at, selected_at, parsed_at)`）。每轮只取游标之前 15 分钟窗口之后的版本；首次启用写 `baseline_at`；崩溃后从游标续跑；设备休眠 / 关机期间的变化在下次启动补查一次。
3. **预筛与判断**：先按主体词对分片做一次 SQL 预筛；命中后切句并锚定到归一化分片的精确 span；只有“同一对象 + 必须限定词全部命中 + 轮次/分组不冲突 + 标题不属于其他项目”才算直接回答。否定句（“不再排除”）、动作与缺口不同、原文未标明轮次、报价有效期已过期，都作为**未决条件**附在发现上，不改写结论。
4. **证据核验**：用 `maintenance._build_chunk_ref` 构造引用，再经 `evidence.verify_references` 必须为 `current` 才出卡；列表回放时再次验源，撤出 / 替换 / 对话或记忆删除即标 `invalidated` 且默认不再返回。
5. **幂等**：`dedup_key` 基于内容哈希，重复索引、同一文件副本、重启都不会产生第二条提示，也不会再次调用模型。
6. **模型复核（可选）**：复用 `resume_model.authorize_resume_model` / `ResumeBudget` / `_invoke_json_model`（授权、预算、记账）。只发送缺口与最多 3 条候选片段；模型只能返回已知候选编号、原因与未决条件。编号异常或超时 → 仅交付本地可核实的原文（`model.error`）；模型选空或与本地规则相左 → `candidate / model_rule_disagreement`，不出卡。
7. **静默原因可见**：同一对象的近似片段以 `candidate` 记录 `qualifier_missing:…` / `cohort_mismatch:…` / `project_mismatch:…`；其他项目的版本不产生任何记录。

### 3.3 接口与生命周期

| 接口 | 用途 |
|---|---|
| `POST /api/personal-agent/followups` | 建立跟进；立即做一次现状查询，已有答案随响应返回（`initial_check` + `findings`） |
| `GET /api/personal-agent/followups`、`GET /followups/{id}` | 列表 / 详情（含候选与静默原因） |
| `POST /followups/{id}/pause`、`/resume`、`/resolve`，`DELETE /followups/{id}` | 暂停、恢复、已解决、取消 |
| `PATCH /followups/settings`、`GET /followups/status`、`POST /followups/run` | 暂停/恢复后台跟进、查看状态与计数、手动复跑一轮 |
| `GET /findings?followup_id=&state=&include_candidates=`、`POST /findings/{id}/feedback` | 发现列表（回放前重新验源）、反馈 `resolved / dismissed / wrong_link` |

`api.lifespan` 启动 `FollowupService`（独立连接、每轮有限批次、异常指数退避、可取消）；`indexer.set_indexed_hook` 把“索引完成”作为唤醒信号，服务始终以数据库现状为准。测试用 `TestClient(api.app)` 不触发生命周期，直接调用 `run_once`。

---

## 4. 自动化验证

> **模型路径声明**：全部自动化在离线模式下完成——规则确定性管线 + `knowledge._request` 替身（仅 5.4A 模型复核用例）。未使用真实联网商业大模型，未做真实浏览器与一周试用，这些留待 5.4B 评审后安排。

环境：临时 PostgreSQL 18.7（仅监听 `127.0.0.1`，用后已停止并删除数据目录），每个用例独立 schema，合成资料（星桥 / 租房 / 采购 / 极光）。

### 4.1 新增用例

| 文件 | 数量 | 覆盖 |
|---|---:|---|
| [test_personal_agent_beta54a_semantics.py](../../core/tests/test_personal_agent_beta54a_semantics.py) | 3 | 第 5 节四个用例的纯函数判定；否定作用范围变体；真实改版流程（反转→范围变化→对照组演化→撤销→锁定冲突→旧提案失效） |
| [test_personal_agent_beta54a_followups.py](../../core/tests/test_personal_agent_beta54a_followups.py) | 14 | 见下表 |

| 用例 | 对应第 6 节场景 | 结论 |
|---|---|---|
| test_material_arrival_cross_library_with_closed_conversation | 问卷缺排除标准，导师意见进入乙库 | 1 条 ready 发现，引用 `verify_references = current`、摘录含原文、标题路径 `组会纪要 > 第一轮问卷`；对话保持 2 条消息；`pa_memories`/维护队列/消息表行数不变；再跑一轮 `duplicate = 1` |
| test_task_bound_followup_defaults_to_all_material_but_can_narrow | 跨库与范围 | 甲库任务默认查全部资料命中乙库；`scope_type = task` 收窄后乙库资料零记录；缺 `scope_source_id` 422，库不可用 409 |
| test_inbox_staging_is_silent_until_selected_and_duplicate_copy_merges | 只拖给小精灵，两天后才选入 | 暂存期零提示（版本为 observed 非 current）；选入后命中一次；同文件第二份副本合并为同一事件 |
| test_rental_and_procurement_positive_negative_and_expiry | 租房缺解约只有续约 / 采购报价有效与过期 | 续约条款 → `candidate / qualifier_missing:解约`，零卡片；解约补充协议 → 1 条 ready；有效报价带“有效期至 …”；过期报价带“已过期；原决定保留”；仅有进度说明时静默 |
| test_same_name_project_rounds_and_negated_clause | 同名项目、不同组别或不同轮次 | 第一轮条款 → `cohort_mismatch:第一轮`；极光标题下的星桥句 → `project_mismatch:极光研究`；无轮次标题 → ready + “未标明适用轮次”；第二轮条款 → ready 无未决；否定句 → ready + “否定表述”提示 |
| test_dedup_reindex_restart_and_single_model_billing | 导入两次、反复重建索引、重启 | 模型只调用 1 次；删除解析产物重解析、新连接重启、副本入库均为 `duplicate` |
| test_withdrawal_invalidates_findings_and_blocks_replay | 原件撤出 / 生成中撤出 / 删除对话 | 撤出后默认列表为空、`invalidated / evidence_unavailable`；重新选入不重推；`pending` 版本不出卡；删除对话后跟进 404、发现清零 |
| test_controls_pause_resolve_cancel_and_background_toggle | 已解决 / 停止跟进 / 暂停后台 | 暂停期间零新发现；恢复后命中；已解决后不再检查；取消后全部 `dismissed`；关闭后台后 `run` 返回 `paused`，重新开启按游标补查；`wrong_link` 反馈生效 |
| test_offline_changes_are_caught_up_once_with_current_version | 关机期间资料变化 | 两次改版后只按当前版本（45 秒）出一条 |
| test_injection_document_never_creates_followups_or_tasks | 文档写“以后每天提醒我”或夹带伪造任务 | 注入分片整体跳过；跟进数只增用户建立的那 1 条，任务与记忆零新增 |
| test_old_entries_never_read_followup_tables_and_runs_only_write_pa_tables | 旧入口隔离 | 普通检索 / 智能检索 / MCP 对 `pa_followups`/`pa_findings`/`pa_followup_state` 读取 0 次；`run_once` 不改变原件、版本、记忆、维护队列、消息表行数 |
| test_v17_to_v18_recheck_invalidates_contrary_conflict | 旧数据升级 | 相反提案 → `invalidated_by_rule_recheck`，摘记 `needs_review / action_reversed`，无新版来源行；二次迁移与重核幂等 |
| test_background_thread_catches_up_and_wakes_on_index | 后台任务 | 线程按间隔完成核对；索引唤醒后 5 秒内出现第二条发现；`stop()` 后线程退出 |
| test_model_disagreement_timeout_and_local_only | 模型相左 / 超时 / 本地限制 | 选空 → `candidate / model_rule_disagreement`；编号异常 → ready + `invalid_model_json`；超时 → ready + `model_timeout`；`use_model = False` 零模型请求 |

### 4.2 全量回归

最后一次代码编辑之后实测（命令见第 5 节；临时 PostgreSQL 18.7，每个用例独立 schema）：

| 项目 | 结果 |
|---|---|
| 收集 | `244 tests collected`（Personal Agent 16 个文件、旧入口 11 个文件、5.3 review 探针 5 项；较 5.3 报告的 222 项新增 17 项本轮用例 + 5 项探针），`COLLECT_EXIT = 0` |
| 执行 | **`244 passed, 1 warning in 829.73s (0:13:49)`**，`RUN_EXIT = 0`，0 失败、0 跳过 |
| 其中 5.3 review 探针 | 5/5：`single-control`、`second-rule` → `2 active 不足 45 秒`；`no-match`、`ambiguous` → `1 needs_review 不足 30 秒` |
| 其中原维护用例 `test_c2` | 首轮全量回归曾 1 项失败（“用户已确认星桥研究采用不足 30 秒排除标准”被识别为“采用”而非“排除”，不再生成冲突）。修正元动词处理后复跑通过，并把该转述加入纯函数用例 |
| 本轮新增 | `test_personal_agent_beta54a_semantics.py` 3/3，`test_personal_agent_beta54a_followups.py` 14/14（单独运行 `48.70s`） |
| 旧入口隔离 | `test_d1_d2_maintenance_sql_spy_and_v15_to_v16_migration`、`test_v16_to_v17_repair_idempotent_and_sql_spy`、`test_old_entries_never_read_followup_tables_and_runs_only_write_pa_tables` 的 SQL Spy 均通过：普通检索、智能检索与 MCP 对 `pa_*` 表读取 0 次 |

### 4.3 桌面端与格式检查

| 项目 | 结果 |
|---|---|
| `npm.cmd run test -- --silent --reporter=dot` | `Test Files 11 passed (11)`，`Tests 94 passed (94)`，Duration `43.07s`（后端 pytest 结束后独立运行） |
| `npm.cmd run build`（`tsc --noEmit && vite build`） | `✓ built in 2.25s`，退出码 `0` |
| `git -c core.safecrlf=false diff --check` | 退出码 `0`；未跟踪的新文件均为 UTF-8、无冲突标记、无密钥 |

---

## 5. 复跑命令

从仓库根目录执行；先按 [环境说明](../PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md) 第 10 节启动专用临时 PostgreSQL，并设置 `SHIYUAN_DATABASE_URL`、独立 `SHIYUAN_HOME`、`SHIYUAN_WATCH = 0`。

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先设置隔离测试数据库和独立应用目录' }
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    # 本轮新增用例
    python -B -m pytest -q tests/test_personal_agent_beta54a_semantics.py tests/test_personal_agent_beta54a_followups.py --tb=short
    # 全套 Personal Agent 与旧入口回归
    $pa = @(Get-ChildItem -Path 'tests/test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    $legacy = @(
        'tests/test_agent.py', 'tests/test_task_context.py', 'tests/test_smart_search.py',
        'tests/test_smart_search_eval.py', 'tests/test_knowledge.py', 'tests/test_knowledge_atoms.py',
        'tests/test_knowledge_governance.py', 'tests/test_mcp.py', 'tests/test_selection_versions.py',
        'tests/test_api_auth.py', 'tests/test_v0_8_1_foundation.py'
    )
    python -B -m pytest --collect-only -q @pa @legacy
    python -B -m pytest -q @pa @legacy --tb=short
} finally { Pop-Location }
Push-Location desktop
try { npm.cmd run test -- --silent --reporter=dot; npm.cmd run build } finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

手工查看候选与静默原因（应用运行中，`SHIYUAN_API_AUTH` 按本机设置携带令牌）：

```powershell
# 建立跟进：主体 + 限定词决定“直接回答缺口”的判定；建立时立即做一次现状查询
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8737/api/personal-agent/followups -ContentType 'application/json; charset=utf-8' -Body (@{
  gap_text = '星桥问卷的样本排除标准还没有依据'; subject = '星桥'; qualifiers = @('样本排除标准'); scope_type = 'all'
} | ConvertTo-Json)
# 后台状态与计数；手动复跑一轮；查看候选与静默原因
Invoke-RestMethod http://127.0.0.1:8737/api/personal-agent/followups/status
Invoke-RestMethod -Method Post http://127.0.0.1:8737/api/personal-agent/followups/run
Invoke-RestMethod 'http://127.0.0.1:8737/api/personal-agent/findings?include_candidates=true'
```

---

## 6. 已知边界与遗留

1. **限定词判定是词面匹配**：主体词和必须限定词按原文子串命中（jieba 切词后），不理解同义词（“受试者”与“样本”、“解约”与“终止”）。`suggest_from_text` 只提供保守建议，5.4B 需要让用户在建立时编辑对象与完成条件；近似片段会以 `qualifier_missing:…` 出现在候选列表供修正。
2. **多句动作的判定**：按最靠前的非元动词识别规则动作。“保留 X，排除其余”这类双动作句会被视为与原“排除”规则相反而进入待复核，属于保守处理。
3. **一条跟进可能对应多条 ready 发现**（不同内容版本的依据各自成条）；“同一目标只展示一张当前卡片”留给 5.4B 界面聚合。
4. **模型复核未做真实联网验证**：当前只用替身验证了授权、编号校验、相左与超时降级路径。
5. **小精灵与桌面提示未实现**：没有静态提示点、没有气泡；`pa_followups` 也未计入“删除对话”预览计数。
6. **P1（依据变化）与 P2（反复工作）未开启**：游标与幂等已为 P1 预留（新版本文本不同即产生新发现），但没有“撤回旧结论 / 列出受影响任务”的逻辑。

---

## 7. 回退

- 代码：丢弃本轮改动的文件即可（`git checkout -- core/shiyuan/api.py core/shiyuan/db.py core/shiyuan/indexer.py core/shiyuan/migrations/__init__.py core/shiyuan/personal_agent/ desktop/src/personal-agent/MemoryPanel.tsx`；删除 `core/shiyuan/personal_agent/followups.py`、两份 `test_personal_agent_beta54a_*.py`）。注意 `rule_matcher.py`、`maintenance.py`、`memories.py`、`router.py` 同时含有 5.3 修复，回退本轮前先确认是否保留 5.3。
- 数据库：Schema 已到 `v18` 的隔离库，回退代码前需还原升级前备份或重建 schema。`v18` 迁移对旧冲突提案的 `invalidated_by_rule_recheck` 标记和 `needs_review` 状态不可自动反推。
