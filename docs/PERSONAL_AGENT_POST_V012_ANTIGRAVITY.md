# 拾源（SourceLoom）Personal Agent Post-v0.12.0 推进施工单（Antigravity → Trae）

> 给 Trae。本施工单基于 `v0.12.0`（commit `3a60ce7`，177 MB 瘦身基线）与当前工作区已验收通过的 v0.13 底座（Track A/B/C/D + 模块拆解）编制，融合 **2026 年 11–12 月国内外主流 Personal Agent 最新工程共识**，供你按里程碑 **M1 → M5** 逐步实现与验收。
>
> **执行原则（过夜连续闯关模式）**：先离线（Mock/Fake Provider + 临时 PostgreSQL 18.7）全绿，**0 次新增真实模型调用**。本单授权从 **M1 一路连续推进至 M5**——**每完成一个里程碑且全部离线门禁全绿、落盘验收报告 `docs/benchmarks/personal_agent_post_v012_m{N}.md`、清理临时资源后，自动进入下一里程碑**。若同一阻塞项修复 2 轮仍未通过门禁，立即止损停在当前里程碑并写明失败现场，禁止带红灯推进下一关。全程**不提交、不打包、不发布、不推送**。

---

## 1. 文档定位、战略共识与硬红线（必读）

### 1.1 背景与战略转向

本阶段不再在“本地小模型 vs 外部强模型泛脱敏”之间内耗，产品负责人已明确拍板：

> **核心路线：外部强模型优先，先把效果与体验拉到一线；安全隔离走“项目级硬边界（`local_only`）+ 最小证据窗外发”，不做毁语义的默认泛脱敏。**

- **为什么不靠默认泛脱敏**：把公司名、人名、项目名、领域术语替换成 `【姓名1】/【公司1】` 会破坏共指消解、行业常识与多文档推理，导致“脱敏后的云端模型比本地模型还差”的语义分歧；真正涉密资料应走 `local_only` 物理不出网，而不是打马赛克硬发云端。
- **为什么仍保留拾源护城河**：大厂云端 Agent 碰不到用户硬盘里不断变动的多版本项目文件，也普遍缺乏严格的适用范围裁决、草案/废止拦截与实时失效重核。我们要把 **「最强外部大脑自由多步查证」×「本地确定性核验与版本治理」** 结合起来。

### 1.2 2026 年 11–12 月国内外对标吸收清单（博采众长）

| 参照对象 | 2026 年 11–12 月关键信号 | 拾源决定吸收的设计 | 对应里程碑 |
| --- | --- | --- | --- |
| **腾讯 WorkBuddy** | 收编单机版 QClaw（2026.12.24 停服），月活破千万；多模型自动路由 + 企业可观测中心 | 放弃“孤立小玩具窗”，做主工作台 + 多模型路由 + 高完成度表格/文档交付 | M1 / M4 |
| **腾讯 ima v2.6.21 / v2.7.0** | 新增 **Copilot 过程文件可见**、`Soul/User/Memory/Agent` 四层记忆、AI 速记 | 每条回答附可折叠 **“过程与核验工作单”**，让用户看见检索源、排除项与核验结果 | M2 / M3 |
| **微信「小微」** | DAU 破 3000 万；WeLM + DeepSeek 大小模型混搭；透明“记忆与隐私”管理页 | `main` / `fast` 大小模型分层路由 + 用户随时可查/可改/可删的记忆面板 | M1 / M3 |
| **Kimi K3.2 Flash / DeepSeek** | Kimi 12.22 发布超低价 1M 上下文 Flash 专攻子 Agent；DeepSeek 试水每轮透明 Token/费用 | 后台巡检/摘要/改写走 `fast` 模型，核心推理与成稿走 `main` 模型；回答底栏轻展示单轮用量与估算费用 | M1 |
| **Hermes Agent / OpenClaw (v2026.11–12)** | **Files-First（Markdown 可读记忆）**、事实记忆与程序性 `Skills` 分离、确定性代码守底线 | 四层透明记忆 + Markdown 视图导出 + 懒加载 `Skills`（把跑通的多步 SOP 沉淀为可复用技能） | M3 |
| ***HarnessTax* & Context Rot 研究** | 臃肿 System Prompt 和几十个工具定义几乎不提成功率却大幅增加 Token 成本；长会话有 Compaction Loss | 反脚手架税：默认只暴露 **5 个精简只读工具**、Skills 按需懒加载、独立不可压缩 `pinned_constraints` | M1 / M3 |
| **Google NotebookLM (12 月)** | 行内引用直跳原文精确段落 + Studio 交互产物 | 点击行内 `[E1]` 直跳并高亮原文页码/sheet/字符偏移；一键导出结构化对比表与核查简报 | M2 / M4 |
| **Anthropic Claude Cowork (11–12 月)** | 并入主对话、不割裂独立入口；高风险动作强审批 | 在同一对话窗内自然具备多步查证、计划确认、记忆与技能调用，不强迫用户切模式 | M1 / M5 |
| **xAI Grok Bot / OpenAI Dots** | 主动跟进被遗忘任务 + 后台默认只读研究模式（Proactive Read-Only Research） | 复用 `watcher.py` + `followups.py` 实现本地只读后台巡检，文件变动即检测冲突与待跟进项 | M4 |
| **Manus 2.0 (12 月)** | 强调端到端交付物的版式美观与即拿即用度 | 对比矩阵 Excel / 自包含核查简报 HTML 做到可直接汇报发给同事 | M4 |

**明确不卷的方向**：生活交易与超级 App 入口（外卖/支付/社交）、每人一台常驻云端 Linux VM、跨 App 暴力 GUI 读屏（风控与合规成本极高）。

### 1.3 六条不可逾越的硬红线

1. **严守 177 MB 零重依赖红线**  
   禁止向基础安装包新增 `pandas`、`duckdb`、`scipy`、`playwright`、`chromium`、`ctranslate2`、`sentencepiece` 等重型依赖。新增后端模块必须为纯 Python（`core/shiyuan-core.spec` 通过 `collect_submodules('shiyuan.personal_agent')` 自动收录）或复用安装包已有的 `PostgreSQL 18.7`、`pgvector 0.8.7`、`openpyxl`、`numpy` 与标准库。
2. **绝不修改冻结基准与附件**  
   以下文件只读、严禁改动：
   - `docs/fixtures/*.py.txt`
   - `docs/benchmarks/personal_agent_v0111_live_run/`
   - `docs/benchmarks/personal_agent_v0111_paired_pilot/`
   - `docs/benchmarks/personal_agent_v0111_answer_grounding_live/`
   - `docs/benchmarks/personal_agent_v0111_eval_cases.json`
   - `core/benchmarks/personal_agent_v0111_eval.py`
   - `core/benchmarks/personal_agent_v0111_guard.py`
3. **绝不放松 fail-closed 核验与隐私边界**  
   任何外部模型输出都必须经过 `core/shiyuan/personal_agent/verification.py` 核验；命中 `local_only` 项目或资产时严禁向云端发送任何片段。不得为了让模型“看起来回复了”而放宽数字、单位、引文或状态升级（草案/提议→现行）检查。
4. **保持向后兼容**  
   现有 `/api/personal-agent/*` 路由契约、SSE 基础事件（兼容性）、`app_settings` 旧 JSON 字段必须保持可用；所有新增数据库迁移只做增量兼容（新表或带默认值的可空/默认列），不做破坏性删改列。
5. **离线验证优先，严控真实模型调用**  
   本施工单默认 **0 次新增真实模型调用**。所有新功能必须先用 Mock/Fake Provider 在隔离临时 PG 18.7 上完整跑通。M-05、K-01 联网验证已完成，禁止重跑。
6. **连续闯关 + 严格过关门禁（过关自动进下一关，不过关即止损）**  
   本单允许无人值守从 M1 连续跑到 M5，但每一关都必须跑通对应离线回归（测试金字塔 + 受影响冻结附件 + 前端测试/`tsc` + `git diff --check` + 临时 PG/目录清理）并输出 `docs/benchmarks/personal_agent_post_v012_m{N}.md` 后，才可自动进入下一关；若同一问题修复 2 轮仍未过关，必须立即停在当前里程碑并如实记录日志。M5 全部完成后，额外输出汇总总报告 `docs/benchmarks/personal_agent_post_v012_summary.md` 并停止。**全程不 commit、不打包、不发布、不推送。**

---

## 2. 当前代码基线盘点（Trae 勿重复建设）

工作区已完成 v0.13 架构瘦身与基础设施建设（当前 `git diff --check` 干净，所有测试已离线通过）。**直接复用以下现成资产，不要另起炉灶：**

### 2.1 数据库与迁移
- 当前版本：`SCHEMA_VERSION = 22`（`core/shiyuan/db.py`）
- 最新迁移：`0022_pgvector_dual_read`（`core/shiyuan/migrations/__init__.py`，`SAVEPOINT` 保护的 `pgvector 0.8.7` `halfvec` 列与 HNSW 索引）
- **后续新迁移编号**：依次从 **v23** 起编（M2=`v23`、M3=`v24`、M4=`v25`）。
- 已有 `pa_*` 表清单（18 张）：  
  `pa_tasks`、`pa_checkpoints`、`pa_decisions`、`pa_conversations`、`pa_turn_requests`、`pa_messages`、`pa_message_citations`、`pa_memories`、`pa_memory_versions`、`pa_memory_sources`、`pa_memory_events`、`pa_memory_relations`、`pa_maintenance_settings`、`pa_maintenance_events`、`pa_maintenance_actions`、`pa_followup_state`、`pa_followups`、`pa_findings`。

### 2.2 核验契约与共享语义基元
- `core/shiyuan/personal_agent/verification.py`（纯函数、零 DB/`pa_*` 耦合）：  
  提供 `EvidenceWindow`、`VerificationIssue`、`StructuredClaim`、`normalize`、`quantities`、`numbers`、`compact`、`extract_quotes`、`check_literal_support`、`check_document_status_upgrade`、`verify_citation_windows`、`parse_structured_claims`、`verify_structured_claims`。
- `core/shiyuan/fact_checks.py`：兼容外观，已委派给 `personal_agent.verification`。
- `core/shiyuan/personal_agent/semantics.py`：零内部依赖的共享语义基元（批次、实体、文档状态 `valid_current` / `draft_or_unconfirmed` / `revoked`、未定/未确认提示词）。

### 2.3 已拆分的 Personal Agent 核心模块
| 领域 | 现有模块 | 备注 |
| --- | --- | --- |
| 对话主流程 | `conversations.py` (941L)、`conversation_store.py`、`conversation_retrieval.py`、`conversation_delivery.py`、`conversation_reverify.py`、`conversation_models.py` | `conversation_delivery.py:_synthesize_conversation_model` 已接入可选 `claims` fail-closed 核验 |
| 依据与范围核验 | `grounding.py`、`grounding_claims.py`、`grounding_scope.py` | 负责批次/轮次/适用范围与主张核验 |
| 主动跟进 | `followups.py`、`followup_rules.py`、`followup_review.py`、`followup_store.py` | 已有游标扫描、退避重试、去重队列与失效撤回 |
| 记忆与维护 | `memories.py`、`memory_models.py`、`maintenance.py` | 已有版本历史、来源绑定、`locked`、`user_confirmed`、归档/恢复 |
| 模型调用与预算 | `resume_model.py`（`ResumeBudget`、`authorize_resume_model`、`_invoke_json_model`、`_safe_commit_usage`） | 所有新增模型调用必须沿用该预算与记账入口 |
| 向量与检索 | `core/shiyuan/embeddings.py` | `pgvector 0.8.7` `halfvec` HNSW 双读 + `warm_cache()` 自动回填，已按 `current_schema()` 隔离缓存 |
| 路由 | `core/shiyuan/personal_agent/router.py` | 统一前缀 `/api/personal-agent` |

### 2.4 全局配置、隐私与账本
- `core/shiyuan/model_settings.py`：`SETTINGS_KEY = "answer"`，`PROVIDERS = {"extractive", "openai", "ollama"}`，目前**仅单一全局模型槽位**，且 `is_local_url()` 仅识别 `127.0.0.1 / localhost / ::1`。
- `core/shiyuan/intelligence.py`：`mode()`、`resolve(conn, task, project_id=...)`、`capabilities()`、`health_check()`、`status()`。
- `core/shiyuan/privacy_gate.py`：`DEFAULT_CLOUD_REDACTION = {"enabled": False}`、`authorize_model()`（存在断点：全局配了外部模型时无法回退备用本地/内网 Ollama）、`redact_batch_for_cloud()`、`restore_from_cloud()`。
- `core/shiyuan/redaction.py`：默认 `detectors` 含 `name: True`（需在 M5.3 分级，本阶段先不动默认行为）。
- `core/shiyuan/usage_ledger.py`：`record()`、`daily_summary()`、`check_budget()`、`estimate_tokens()`，表为 `cognitive_usage_ledger`。
- `core/shiyuan/watcher.py` & `core/shiyuan/sprite.py`：本地文件监控与桌面小精灵。

### 2.5 测试金字塔与前端目录
- 测试金字塔脚本：`core/scripts/run_test_pyramid.py`（`--tier unit | ranking | pg_core | all`）
- `core/pyproject.toml` 已注册 marker：`unit`、`pg`、`ranking_gate`、`slow_eval`
- `core/tests/conftest.py`：纯单测自动跳过 PG `DROP SCHEMA`；PG 测试使用 `SHIYUAN_DATABASE_URL` + 按测试隔离 schema
- 前端 PA 目录：`desktop/src/personal-agent/`（`Workspace.tsx`、`ConversationPanel.tsx`、`MemoryPanel.tsx`、`FollowupsPanel.tsx`、`EvidenceReview.tsx`、`DecisionPanel.tsx`、`Comparison.tsx`、`api.ts`、`types.ts`、`workspace.css` 及对应 `*.test.tsx`）
- 前端文档预览与模型配置：`desktop/src/views/DocumentPreviewModal.tsx`、`desktop/src/modelConfig.ts`

### 2.6 最新基线离线验证成绩（供对照）
- `TIER_UNIT`: 24/24 passed
- `TIER_RANKING`: 110/110 passed
- `TIER_PG_CORE`: 106/106 passed
- `PA_FOLLOWUPS_UNDERSTANDING_LIVE`（`-m "not slow_eval"`）：96/96 passed（2 deselected）
- `V0111_FIXTURES`（5 份附件，`PA_SCOPE_ISOLATED=1`）：51/51 passed

---

## 3. Milestone 1（P0 — 智商与性价比跃迁）：双外部模型路由 + 费用透明 + 反 Harness Tax 的受控 `tools-in-a-loop`

**目标**：把 Personal Agent 从“固定单轮检索 + 280 字截断喂模板”升级为“双模型分层路由 + 受控多步只读工具循环 + 回路内自检修正 + 复杂任务先规划后执行”，同时把单轮 Token/费用完全透明化。

### M1.1 双外部模型槽位与可选本地/内网兜底

**涉及文件**：
- `core/shiyuan/model_settings.py`
- `core/shiyuan/intelligence.py`
- `core/shiyuan/privacy_gate.py`
- `core/shiyuan/api.py`（模型设置 GET/PUT 路由，保持旧字段兼容）
- `desktop/src/modelConfig.ts`（同步类型与设置表单字段）

**数据结构设计（在 `model_settings.DEFAULT_SETTINGS` 向后兼容新增）**：
- 保留现有 `provider / base_url / model / api_key / allow_cloud / top_k / reasoning_effort / max_tokens` 作为 **`main` 主模型槽位**（绝不重命名或删字段）。
- 新增 **`fast` 快速子模型槽位**（未启用时自动回退到 `main`）：
  - `fast_enabled: bool = False`
  - `fast_provider: str = "openai"`（允许 `openai` | `ollama`）
  - `fast_base_url: str = ""`
  - `fast_model: str = ""`
  - `fast_api_key: str = ""`（必须经 `secrets_store.protect` / `unprotect` 加解密，`public_settings` 只暴露 `fast_has_key: bool`）
- 新增 **`local_fallback` 私有兜底槽位**（解决当前 `privacy_gate.py:134-144` 配了外部模型后 `local_only` 无法回退本地/实验室局域网私有模型的断点）：
  - `local_fallback_enabled: bool = False`
  - `local_fallback_base_url: str = ""`
  - `local_fallback_model: str = ""`
  - `allow_lan_local: bool = False`
- 扩展 `is_local_url(base_url: str | None, *, allow_lan: bool = False) -> bool`：
  - 默认 `allow_lan=False` 仅放行回环地址（`127.0.0.1`、`localhost`、`::1`），保持安全默认不变；
  - 当 `allow_lan=True` 时，额外识别 RFC1918 私网 IP（`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`，使用标准库 `ipaddress` 解析，禁止正则手写）。

**路由策略**：
- `intelligence.resolve(conn, task, *, project_id=None, tier="main")` 新增可选参数 `tier: Literal["main", "fast"] = "main"`（默认 `"main"`，兼容全部旧调用方）。
- 推荐默认分配：
  - `tier="fast"`：查询改写（`plan_queries`）、记忆摘要/冲突裁剪、后台只读巡检（M4.1）
  - `tier="main"`：多步工具循环规划与终稿综合（`agent_loop` / `_synthesize_conversation_model`）
- 当 `local_only` 拦截云端外发时，`privacy_gate.authorize_model()` 按优先级检查：
  1. 若 `local_fallback_enabled` 且 `local_fallback_model` 非空且（`local_fallback_base_url` 为空或满足 `is_local_url(..., allow_lan=allow_lan_local)`）→ 返回 `provider="local"`、`reason="project_local_only_fallback_slot"`，并携带对应槽位配置；
  2. 否则沿用现有逻辑：若主配置 `provider == "ollama"` 且有 `model` → 回退本地；
  3. 否则返回 `allowed=False, provider="none", reason="project_local_only"`。
- **注意**：`fast` 槽位同样受 `local_only` 硬拦截约束，严禁绕过 `privacy_gate`。

### M1.2 单轮 Token 与费用透明化

**涉及文件**：
- `core/shiyuan/usage_ledger.py`（按需增加轻量 `estimate_cost(model, input_tokens, output_tokens)` 默认价目表，用户未配置时返回 `0.0` 或标注估算，不依赖外网拉价格）
- `core/shiyuan/personal_agent/resume_model.py`（确保每次调用将精确/估算 usage 记入预算对象）
- `core/shiyuan/personal_agent/conversation_delivery.py` & `conversations.py`
- `desktop/src/personal-agent/ConversationPanel.tsx` & `types.ts`

**实现要求**：
- 在单轮 `ResumeBudget` 或汇总结构中累计当轮全部模型调用（主模型 + Fast 子模型 + 回路内重试），生成 `usage_summary`：
  ```json
  {
    "calls": 2,
    "input_tokens": 1840,
    "output_tokens": 410,
    "estimated_cost": 0.0023,
    "models_used": ["deepseek-chat", "kimi-k3.2-flash"],
    "by_model": [
      {"model": "kimi-k3.2-flash", "tier": "fast", "calls": 1, "input_tokens": 620, "output_tokens": 90, "estimated_cost": 0.0002},
      {"model": "deepseek-chat", "tier": "main", "calls": 1, "input_tokens": 1220, "output_tokens": 320, "estimated_cost": 0.0021}
    ]
  }
  ```
- 随 SSE `done` 事件下发，并持久化进消息 metadata（或 M2 的 `pa_turn_traces.usage_json`）。
- 前端 `ConversationPanel.tsx` 在回答底栏用克制的一行小字展示（如 `2 次调用 · 2,250 tokens · ≈¥0.002`），点击展开分项；纯本地确定性回答不显示费用噪音。

### M1.3 反 Harness Tax 的受控 `tools-in-a-loop` 引擎

**新增纯 Python 模块**：`core/shiyuan/personal_agent/agent_loop.py`  
**改动模块**：`conversation_models.py`、`conversation_delivery.py`、`conversations.py`、`router.py`

**架构要点**：
1. **有界循环与三重护栏**：
   - 硬上限 `max_turns = 4`（受 `ResumeBudget` 总耗时、总模型调用数、总 Token 上限共同约束）。
   - 任何一次模型异常、JSON 非法、预算耗尽、工具越界都必须**优雅降级到现有本地确定性交付**，不得让对话 500 崩溃。
2. **反 Harness Tax 原则 — 默认仅注入 5 个极简只读工具**：
   - 严禁一次性把十几个工具的冗长 JSON Schema 塞进 System Prompt。默认仅注册以下 5 个精简只读工具（总 Schema 控制在合理紧凑体积内）：
     1. `search_kb(query, scope_mode?, source_id?, ext?, top_k=6)`  
        复用 `conversation_retrieval.py` + `pgvector` 双读；严守当前会话 `scope` 与 `local_only` 边界，禁止模型通过传参逃逸出用户限定库。
     2. `read_chunk_window(chunk_id, before_chars=400, after_chars=400)`  
        **彻底解决当前 `conversation_delivery.py:463` 固定截断 `snippet[:280]` 导致丢失条款前提/批次修饰的痛点**；只允许读取本轮已授权可见范围内的 `chunk_id`（校验权限与 `is_current`/可用性）。
     3. `compare_versions(asset_ids, focus?)`  
        复用 `compare.py`，用于跨版本/跨批次条文差异对比。
     4. `recall_memory(query, layer?, limit=5)`  
        按层按需读取深层记忆正文（配合 M3 渐进披露索引）。
     5. `verify_draft_claims(claims)`  
        回路内直接调用 `verification.py:verify_structured_claims`！若返回 `VerificationIssue`（如 `numeric_mismatch`、`unit_mismatch`、`status_upgrade`、`quote_not_found`、`invalid_source_id`），将**精确失败原因与对应编号**回传模型，允许**当轮自修最多 1 次**；二次仍失败则 fail-closed 回退本地交付，并把被拦截内容隔离，绝不绕回为已采用答案。
3. **协议兼容性设计**：
   - 由于不同外部 OpenAI-compatible 网关对原生 `tools` / `function_calling` 的支持程度不一，在 `agent_loop.py` 内部将“动作解析”抽象为统一 `ToolCall` / `FinalAnswer` 结构：
     - **先实现稳定通用的 JSON-Action 协议**（通过既有 `resume_model._invoke_json_model` 返回 `{"action_type": "tool", "tool": "...", "args": {...}}` 或 `{"action_type": "final", ...}`），保证对 DeepSeek / Kimi / Qwen / Ollama / Mock Provider 100% 兼容、零额外 SDK 依赖；
     - 预留可选适配器接口，若用户明确配置支持原生 `tool_calls` 的端点再扩展。
4. **抗 Context Rot 与 Compaction Loss**：
   - 维护独立不可压缩的 `pinned_constraints: list[str]`，提取并固定保存：用户本轮显式范围限定（库/项目/批次/轮次）、“只查现行 / 不附历史 / 只给原文”等负向约束、用户指定输出格式；每一轮循环都把 `pinned_constraints` 钉在固定位置，绝不被中间工具输出挤掉或摘要压缩丢失。
   - 工具返回的长文本按 `chunk_id` 去重缓存，避免重复塞入历史上下文。
5. **双模式协作（直出 vs 规划确认）**：
   - 扩展 `conversation_models.py:TurnRequest` 增加可选字段：
     ```python
     execution_mode: Literal["auto", "direct", "plan_first"] = "auto"
     ```
   - 当 `execution_mode == "plan_first"`，或 `execution_mode == "auto"` 且命中高复杂度意图（如多文档对比、全库风险审阅、跨批次变更梳理）时：
     - 先返回 SSE 事件 `plan_preview`（包含 `plan_id`、拟执行步骤清单、拟检索范围标签、预计模型调用次数、是否涉及云端模型），暂停在待确认状态；
     - 新增路由：`POST /api/personal-agent/conversations/{conversation_id}/turns/{request_id}/confirm`（请求体支持 `confirmed: bool`、可选 `override_scope`、`override_mode: "direct" | "cancel"`），确认后继续执行并返回完整流式结果；
     - 普通简单问题在 `auto` 模式下直接执行，不打扰用户。
6. **渐进切换开关**：
   - 增加环境变量 `SHIYUAN_PA_AGENT_LOOP`（值：`auto | on | off`，默认先设 `auto` 或由配置开关控制；确保既有 v0.11.1 测试在旧链路及新链路下均不发生回归）。
   - **特别注意**：旧的单轮路径保留作为回退路径，直到真实授权评测验证新回路稳定通过率 >= 90%。

**M1 验收测试与报告**：
- 新增 `core/tests/test_personal_agent_loop.py`（分别打标 `@pytest.mark.unit` 与 `@pytest.mark.pg`），用 Fake/Mock Provider 覆盖：
  1. 多跳检索：第 1 轮查词命中线索，第 2 轮换词补搜拿到目标批次正式条款；
  2. 扩窗读取：`read_chunk_window` 读到超过 280 字的完整约束条件，禁止越权读范围外 `chunk_id`；
  3. 回路内一次自修：`verify_draft_claims` 拦截 `status_upgrade`（把草稿说成现行）或 `numeric_mismatch` → 回传问题 → 模型修正一次后通过；
  4. 二次失败 fail-closed：连续两次核验失败 → 安全回退本地确定性短答，被拦截错误内容不绕回答案与记忆采用列表；
  5. `local_only` 硬阻断 + `local_fallback` 槽位路由（含 `allow_lan_local=False` 拒绝 `192.168.x.x`、`True` 放行）；
  6. `pinned_constraints` 抗遗忘（多轮工具输出后仍保留用户“只查第一批”硬约束）；
  7. `plan_first` → `plan_preview` SSE → `/confirm` 确认执行与取消；
  8. `usage_summary` 多模型汇总正确、前端 `ConversationPanel` 展示正常。
- 产出验收报告：`docs/benchmarks/personal_agent_post_v012_m1.md`。

---

## 4. Milestone 2（P0 — 过程透明与极致溯源）：过程与核验工作单 + 原文高亮直跳

**目标**：让用户亲眼看到拾源后台干的“10 分硬活”（搜了哪些文件、排除了哪些旧版/讨论稿、采用了哪条记忆、核验通过了几条主张），并补齐 NotebookLM 级行内引用直跳原文高亮体验。

### M2.1 过程与核验轨迹持久化（Migration v23）

**涉及文件**：
- `core/shiyuan/db.py`：`SCHEMA_VERSION = 23`
- `core/shiyuan/migrations/__init__.py`：新增 `0023_pa_turn_traces`
- `core/shiyuan/personal_agent/agent_loop.py`、`conversation_delivery.py`、`conversations.py`、`conversation_store.py`

**Schema 设计（增量只增表）**：
```sql
CREATE TABLE IF NOT EXISTS pa_turn_traces (
    trace_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    message_id TEXT,
    request_id TEXT NOT NULL,
    execution_mode TEXT NOT NULL DEFAULT 'direct',
    steps_json TEXT NOT NULL DEFAULT '[]',
    excluded_sources_json TEXT NOT NULL DEFAULT '[]',
    verification_json TEXT NOT NULL DEFAULT '{}',
    usage_json TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_pa_turn_traces_conv_msg
    ON pa_turn_traces (conversation_id, message_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_turn_traces_req
    ON pa_turn_traces (conversation_id, request_id);
```

**字段安全脱敏铁律**：
- `steps_json` / `excluded_sources_json` 只允许记录可读业务摘要：检索关键词、命中条数、文档名、版本状态（`current` / `draft` / `revoked` / `other_batch`）、排除原因、命中记忆编号 `M#` 与状态（`recalled` / `used` / `skipped`）、核验通过/拦截统计。
- **严禁写入或透出**：完整磁盘绝对路径、SQL 语句、异常堆栈、API Key、内部环境变量。
- **SSE 事件**：执行期间实时推送 `trace_step` 事件（向后兼容，旧客户端可忽略未知事件）；在 `GET /api/personal-agent/conversations/{conversation_id}/messages` 中按需附带轻量 `trace_summary`（并提供 `GET /api/personal-agent/conversations/{conversation_id}/messages/{message_id}/trace` 拉取完整明细，避免列表接口膨胀）。

### M2.2 前端工作单与 NotebookLM 级原文高亮直跳

**新增/修改文件**：
- 新增 `desktop/src/personal-agent/TurnTraceCard.tsx`（及 `TurnTraceCard.test.tsx`）
- 修改 `desktop/src/personal-agent/ConversationPanel.tsx`（及 `ConversationPanel.test.tsx`）
- 修改 `desktop/src/personal-agent/EvidenceReview.tsx`
- 修改 `desktop/src/views/DocumentPreviewModal.tsx`
- 修改 `desktop/src/personal-agent/api.ts`、`types.ts`、`workspace.css`

**UI/UX 细节**：
- 每条 Assistant 回答顶部放置 `TurnTraceCard`，**默认折叠为 1 行摘要**，例如：  
  `检索 3 份文档 · 排除 1 份草稿 · 采纳 1 条记忆 · 核验 4/4 通过 ▾`
- 展开后按 4 个小块清晰呈现：
  1. 检索与工具步骤（含每步耗时与命中数）
  2. 已排除资料与原因（如“《采购讨论稿_v1.docx》— 尚未批准讨论稿，不作为现行依据”）
  3. 记忆采纳明细（区分“已召回”与“已采用”）
  4. 证据核验状态（逐条主张通过/拦截原因）
- **行内引用高亮直跳**：点击正文中的 `[E1]` / `[E2]` 标签时，通过 `ConversationPanel.tsx` → `EvidenceReview.tsx` → `DocumentPreviewModal.tsx` 传入 `{ asset_id, version_id, page, sheet, start, end, quote }`，自动打开预览并滚动/高亮对应段落或表格页签（复用 `pa_message_citations` 已有偏移量字段；若定位失效则诚实提示“原文已变更或移出，无法精确高亮”）。

**M2 验收测试与报告**：
- 后端：测试真实 SSE 推送 `trace_step`、`pa_turn_traces` 持久化、历史消息回放含 `trace_summary`、重放同 `request_id` 不重复插行、全字段正则扫描确认无绝对路径/SQL/Key 泄漏。
- 前端：Vitest `TurnTraceCard.test.tsx`（折叠/展开、空态、被拦截项高亮）+ `ConversationPanel.test.tsx`（点击 `[E1]` 触发带偏移定位回调）。
- 产出验收报告：`docs/benchmarks/personal_agent_post_v012_m2.md`。

---

## 5. Milestone 3（P1 — 越用越懂你与经验复利）：四层透明记忆 + 冲突裁剪 + 懒加载 Skills

**目标**：对标 Hermes Agent / OpenClaw v2026.11–12 与腾讯 ima v2.7，把扁平记忆升级为**人类可读的四层记忆 + 自动冲突裁剪**，并引入“经验复利”的 **懒加载 Skills**（严防 Harness Tax）。

### M3.1 四层记忆模型与冲突裁剪（Migration v24）

**涉及文件**：
- `core/shiyuan/db.py`：`SCHEMA_VERSION = 24`
- `core/shiyuan/migrations/__init__.py`：新增 `0024_pa_memory_layers_and_skills`
- `core/shiyuan/personal_agent/memories.py`、`memory_models.py`、`maintenance.py`、`conversation_delivery.py`、`router.py`

**四层职责边界**：
1. **`SOUL`（不可篡改系统铁律）**：写死在代码与 `verification.py` / System Prompt 固定模板里，**永不入库、永不由 Agent 或记忆接口修改**。
2. **`user`（长期用户偏好与档案）**：回答风格、专业背景、默认汇报口径、单位习惯。
3. **`project_memory`（动态项目决定与适用范围）**：绑 `task_id` / `topic` / `version_id` 的关键决定与事实笔记（兼容现有全部 `pa_memories` 历史行，设为默认层级）。
4. **`procedural`（技能/SOP，独立存 `pa_skills`）**：把“记住一个事实”与“记住一套可复用操作流程”彻底解耦。

**Schema 变更（向后兼容增量）**：
- `pa_memories` 新增列：
  - `memory_layer TEXT NOT NULL DEFAULT 'project_memory'`
  - `superseded_by TEXT`（指向覆盖它的新 `memory_id`，非空时默认不进入活跃召回，保留完整审计链）
  - `last_recalled_at TIMESTAMPTZ`
- 新增 `pa_skills` 表：
  ```sql
  CREATE TABLE IF NOT EXISTS pa_skills (
      skill_id TEXT PRIMARY KEY,
      slug TEXT NOT NULL UNIQUE,
      name TEXT NOT NULL,
      description TEXT NOT NULL DEFAULT '',
      trigger_keywords_json TEXT NOT NULL DEFAULT '[]',
      prompt_template TEXT NOT NULL,
      allowed_tools_json TEXT NOT NULL DEFAULT '[]',
      scope_type TEXT NOT NULL DEFAULT 'global',
      scope_task_id TEXT,
      is_builtin BOOLEAN NOT NULL DEFAULT FALSE,
      enabled BOOLEAN NOT NULL DEFAULT TRUE,
      usage_count INTEGER NOT NULL DEFAULT 0,
      created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
  );
  ```

**三项核心工程机制**：
1. **渐进披露索引（目标：单轮 Prompt 记忆 Token 下降 ≥ 50%）**：  
   - 改造 `conversation_delivery.py`（新回路下）：Prompt 默认**只注入紧凑索引**（如 `[M1] (项目决定·已确认·第一批) 付款顺序 — 先验收后付款`），不再一次性塞入多条 500–2000 字完整正文；需要细读某条记忆的依据与细节时，由 `agent_loop` 调用 `recall_memory(query, layer?)` 按需拉取。
   - 旧单轮路径及现有冻结回归保持原有行为，避免破坏既有离线测试预期。
2. **记忆冲突裁剪（Anti-Context-Rot）**：  
   - 在 `memories.py` / `maintenance.py` 增加冲突归并检查：同一 `scope` + 高度重叠主体/批次下，当用户**显式确认**一条新决定时，若发现旧未锁定决定与之冲突，将旧决定标记 `superseded_by = new_memory_id` 并写一条 `pa_memory_events` 审计记录。
   - **保护规则**：`locked = 1` 的记忆绝不允许自动覆盖或标记失效，只能产生待用户确认的冲突提示。
3. **透明 Markdown 视图导出**：  
   - 新增接口 `GET /api/personal-agent/memories/markdown-view`（可选 `?task_id=` / `?layer=`），按 `USER.md` / `MEMORY.md` 风格实时渲染人类可读、可复制/导出的 Markdown 总览（附每条 `memory_id`、来源状态与修订号）。

### M3.2 懒加载 Skills 系统（Procedural Memory）

**新增模块**：`core/shiyuan/personal_agent/skills.py`  
**新增路由（`router.py`）**：
- `GET /api/personal-agent/skills`
- `POST /api/personal-agent/skills`
- `PATCH /api/personal-agent/skills/{skill_id}`
- `DELETE /api/personal-agent/skills/{skill_id}`（内置 Skill 仅允许停用，不允许删除）
- `POST /api/personal-agent/conversations/{conversation_id}/messages/{message_id}/save-as-skill`（把一次满意的分析流程一键提炼保存为个人 Skill）

**Skill Mediation（反 Harness Tax 懒加载）**：
- 每轮只根据用户输入是否包含显式 `/skill-slug`（或 `@Skill名`）以及 `trigger_keywords` / 标题关键词匹配度，**最多动态激活 1–2 个 Skill** 注入当前任务指令；绝不全量拼接所有 Skill。
- Skill 的 `allowed_tools_json` 只能是 `agent_loop` 已注册的只读工具子集，**无权绕过 `local_only` 或 `verification.py`**。
- 内置 3 个开箱即用只读模板 Skill（首次查询时幂等播种，纯中文实用）：
  1. `version-diff-audit`（`多版本差异核查`）：按条款对比新旧版本，输出变更表与生效状态；
  2. `batch-scope-check`（`跨批次适用范围审计`）：逐条区分不同批次/轮次/日期的适用边界，标注讨论稿与未定项；
  3. `evidence-inventory`（`资料证据清单汇总`）：按主题汇总关键事实、数值、出处页码与缺失依据。

### M3.3 前端记忆与技能管理抽屉

**修改文件**：
- `desktop/src/personal-agent/MemoryPanel.tsx`（及 `MemoryPanel.test.tsx`）
- `desktop/src/personal-agent/ConversationPanel.tsx`（输入框输入 `/` 弹出启用中的 Skill 快捷列表；消息操作栏增加“存为 Skill”）
- `desktop/src/personal-agent/api.ts`、`types.ts`

- 将 `MemoryPanel.tsx` 升级为清晰的 4 个标签页：**用户偏好 / 项目记忆 / 技能库 / Markdown 预览**。
- 明确展示被替代的旧决定（默认折叠为“已替代历史”），支持单条直改、锁定、停用与一键复制 Markdown。

**M3 验收测试与报告**：
- 新增 `core/tests/test_personal_agent_memory_layers_skills.py`（覆盖：渐进披露索引 Token 降幅 >= 50%、冲突决定自动 `superseded_by` 裁剪、`locked=1` 不可自动覆盖、Skill 最多激活 2 个、`/slug` 显式调用、越权工具名拒绝、内置 Skill 幂等播种、Markdown 视图导出）。
- 前端：`MemoryPanel.test.tsx` 覆盖 4 标签切换与编辑交互。
- 产出验收报告：`docs/benchmarks/personal_agent_post_v012_m3.md`。

---

## 6. Milestone 4（P1 — 主动管家感与专业成品交付）：只读后台守护 + 零重依赖表格计算 + Studio 成品导出

**目标**：在不加云端 VM、不加 1 字节重型依赖的前提下，打出“它会替我盯着新文件变更与冲突”的主动管家感，并让输出直接达到可汇报的表格与简报水准。

### M4.1 本地只读主动守护（Routines）

**涉及文件**：
- `core/shiyuan/db.py`：`SCHEMA_VERSION = 25`（若需扩列）
- `core/shiyuan/migrations/__init__.py`：`0025_pa_routines_extension`（为 `pa_followups` 增量添加 `routine_kind TEXT`、`schedule_cron TEXT`、`last_digest_at TIMESTAMPTZ`）
- `core/shiyuan/personal_agent/followups.py`、`followup_review.py`、`followup_rules.py`、`followup_store.py`
- `core/shiyuan/watcher.py`、`core/shiyuan/sprite.py`
- `desktop/src/personal-agent/FollowupsPanel.tsx`

**设计红线与特性**：
- **默认只读 + 走 `fast` 槽位**：后台巡检只允许读库与生成候选提醒卡片，绝不自动改写用户文件或自动覆盖已确认记忆；若启用模型增强，优先路由 `tier="fast"`，且必须经过 `usage_ledger.check_budget` 日上限校验；命中 `local_only` 且无本地槽位时自动退回纯规则比对。
- **内置 3 类零噪声 Routine 模板**：
  1. **新文件入库冲突巡检**：`watcher.py` 检测到任务/项目目录新增或更新文档并完成索引后，触发一次轻量增量检查，若发现新条款与已确认 `project_memory` 或决定冲突，生成带真实引用编号的提醒卡；
  2. **期限/待办条件到期巡检**：复用现有 `followups` 条件评估，提示已满足核查条件的事项；
  3. **每周项目资料变更简报**：汇总本周新增/更新/撤出文件与未决缺口，输出结构化卡片。
- **保持失效实时撤回护城河**：一旦提醒依赖的源文件撤出或换版，沿用现有 `followup_review.py` 逻辑自动重核撤回或标旧。
- **克制打扰**：桌面端只在 `FollowupsPanel` 角标与 `sprite` 做低干扰提示，不弹强制模态框。

### M4.2 零重依赖本地表格计算工具（`table_calc.py`，0 MB 增量）

**新增模块**：`core/shiyuan/personal_agent/table_calc.py`  
**集成**：作为按需工具注册到 `agent_loop.py`（仅在上下文出现 CSV/XLSX/表格类问题或用户显式询问计算/汇总/均值/同比时注入 Schema，贯彻 Anti-Harness-Tax）。

**技术边界（严守 177 MB 瘦身红线）**：
- **允许使用**：PostgreSQL 18 只读临时表、Python 标准库（`csv`、`decimal`、`statistics`、`math`）、安装包已内置的 `openpyxl` / `numpy`。
- **明确禁止**：`import pandas`、`import duckdb`、`import scipy`、`eval()`、`exec()`、任何网络请求或任意子进程。
- **暴露两个受控函数**：
  - `inspect_table(asset_id, sheet?, limit_rows=20)`：返回表头列名、数据类型推断、总行数与样本行区间；
  - `aggregate_table(asset_id, sheet?, op, column, group_by?, filters?)`：白名单操作（`sum`、`avg`、`min`、`max`、`count`、`median`、`diff`、`ratio`），金额/高精度计算强制用 `Decimal`。
- **强护栏与可核验溯源**：
  - 单次执行硬超时 **10 秒**，限制最大读取行数/内存；
  - 返回值必须携带 `{ asset_id, doc_name, sheet, row_range, expression, expression_hash, value, sample_rows }`，并接入 `verification.py` 让模型不得篡改计算结果数字。

### M4.3 Studio 结构化成品交付物（Artifacts）

**新增模块**：`core/shiyuan/personal_agent/artifacts.py`  
**新增路由（`router.py`）**：  
`POST /api/personal-agent/conversations/{conversation_id}/messages/{message_id}/export-artifact`  
支持格式：`comparison_xlsx`、`comparison_md`、`timeline_md`、`brief_html`。

- **`comparison_xlsx`**：使用已有 `openpyxl` 生成带样式的专业表格（冻结首行、自动列宽、状态列颜色区分“现行有效 / 讨论稿 / 待核实 / 已撤销”、附出处文件名与页码列、末尾附生成时间与核验摘要 Sheet）。
- **`comparison_md` / `timeline_md`**：干净的 Markdown 对比矩阵与决策演进时间线（保留 `E#`/`M#` 引用与出处对照表）。
- **`brief_html`**：**完全自包含单文件 HTML/CSS**（零外链 CDN、零 JS 风险脚本，转义所有不可信文本防 XSS），含核心结论、版本适用范围表、未决缺口、可折叠原文引用与页码索引，可直接双击打开或发给同事。
- **前端**：新增 `desktop/src/personal-agent/ArtifactDrawer.tsx`，在 `ConversationPanel.tsx` 每条有效回答操作栏增加“导出成品”入口（支持预览 Markdown/表格结构 + 一键导出保存）。

**M4 验收测试与报告**：
- 新增 `core/tests/test_personal_agent_table_calc_and_artifacts.py`：
  - `Decimal` 精确汇总/均值/差值验证、非法 `op`/超大表保护、10s 超时模拟、静态检查确认模块内无 `pandas`/`duckdb`/`scipy`/`eval`/`exec`；
  - `comparison_xlsx` 生成后用 `openpyxl.load_workbook` 读回校验工作表与单元格内容；
  - `brief_html` 包含 `<script>` 注入样本时验证已做 HTML 转义、无 `http://`/`https://` 外链 CDN；
  - Routine 新文件冲突巡检、依赖文件撤出后自动失效撤回、`local_only` 下不走云端 `fast` 模型。
- 产出验收报告：`docs/benchmarks/personal_agent_post_v012_m4.md`。

---

## 7. Milestone 5（P2 — 生态扩展与后期安全精修，后置）

> 当 M4 全部离线门禁通过并落盘 `docs/benchmarks/personal_agent_post_v012_m4.md` 后，自动进入 M5。**过夜无人值守边界**：M5.1（`mcp_client.py`）与 M5.2（`ApprovalCard` HITL 门禁）严格保持**纯离线 / Mock 验证**（注册表 + Schema + 策略门禁 + 审批流 + 单测/API/前端测试），**禁止连接外部真实服务、禁止安装第三方 MCP Server、禁止修改测试临时目录以外的真实用户文件**。

### M5.1 受控 MCP Client 注册表
- 拾源目前是 MCP Server；本阶段新增轻量 `core/shiyuan/personal_agent/mcp_client.py` 注册表（不往主安装包塞任何重型插件，用户按需连接外部可选 MCP Server，如 Zotero、Notion、飞书、外部浏览器自动化）。
- 每个挂载工具必须显式声明：`read_only: bool`、`allow_cloud: bool`、`requires_approval: bool`、`timeout_s: int`。默认全部 `requires_approval=True`（除非显式标记 `read_only=True`）。

### M5.2 统一写操作 HITL `ApprovalCard` 门禁
- 任何具有副作用的动作（写入外部日历/笔记、发邮件、修改/覆盖本地项目文件、调用计费外部工具）必须通过统一 `ApprovalCard` 暂停等待用户明确点击批准。
- 凭证隔离对齐 Sentinel 原则：API Key / Token 仅存于 `secrets_store`，在工具执行边界注入，**永不进入模型 Prompt 或工具回显文本**。

### M5.3 隐私脱敏精准分级（解决泛脱敏毁语义）
- 升级 `core/shiyuan/redaction.py` 与 `privacy_gate.py`，显式提供两档预设：
  - **`strict_pii`（零语义损推荐档）**：仅脱敏身份证号、银行卡号、手机号、邮箱、统一社会信用代码、护照、API Key/密码/令牌、本机绝对路径（`C:\Users\...` / `/Users/...`）。绝不碰人名、公司名、项目名、专业术语。
  - **`full_entity`（高敏分享档）**：包含人名识别与用户自定义词库，仅用于对外导出分享或用户发前预览弹窗手动勾选。
- 保持 `DEFAULT_CLOUD_REDACTION = {"enabled": False}` 不变；当用户主动打开云端脱敏时默认选中 `strict_pii` 并明确提示区别。

**M5 验收测试与报告**：
- 新增 `core/tests/test_personal_agent_mcp_hitl_redaction.py`（全离线 Mock 验证）：
  - `mcp_client.py` 工具注册、默认值校验（未标记 `read_only=True` 时强制 `requires_approval=True`）、`allow_cloud=False` 在 `local_only` 下硬拦截与超时保护；
  - `ApprovalCard` 门禁：未批准前任何写操作/副作用动作阻断（0 次执行），批准后才放行，且凭据（`secrets_store`）永不出现在模型上下文或工具回显文本中；
  - `redaction.py` 分级校验：`strict_pii` 准确脱敏证件/银行卡/手机/邮箱/统一社会信用代码/护照/API Key/绝对路径且保留公司名、人名、项目名与业务术语；`full_entity` 覆盖人名与自定义词库；`DEFAULT_CLOUD_REDACTION["enabled"]` 仍为 `False`。
- 产出里程碑报告 `docs/benchmarks/personal_agent_post_v012_m5.md`，并在 M1–M5 全部通过后产出总报告 `docs/benchmarks/personal_agent_post_v012_summary.md`（汇总迁移链 `v22 → v25`、改动文件清单、最终测试矩阵、包体零重依赖核对及明早待人工决策项）。

---

## 8. Trae 执行规范、测试金字塔命令与止损（Re-plan）清单

### 8.1 Windows PowerShell 5.1 环境注意事项
- 当前 Shell 是 **Windows PowerShell 5.1**：**禁止使用 `&&` 或 `||`**，改用 `;` 并显式检查 `$LASTEXITCODE`。
- 环境变量名必须是 **`SHIYUAN_DATABASE_URL`**（不是 `SHIYUAN_PG_URL`）。
- 在 Windows 下用 Python 启动临时 `pg_ctl.exe start` 时，**必须**传 `stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL`（传 `stderr=PIPE` 会因为子进程 `postgres.exe` 继承句柄而永久挂死）。
- 测试完成后务必停止临时 PG 实例并删除所有 `shiyuan_*` 临时目录，确认无残留进程。

### 8.2 标准回归与验证命令

```powershell
# 1. 快速纯单测门禁（无需 PG）
python -B core/scripts/run_test_pyramid.py --tier unit

# 2. 完整四层测试金字塔（自动起停并清理临时 PG 18.7）
python -B core/scripts/run_test_pyramid.py --tier all

# 3. 前端类型检查与 Vitest 单测（有改动前端时必跑）
Push-Location desktop
npm test -- --run
npx tsc --noEmit
Pop-Location

# 4. 代码卫生与依赖红线检查
git diff --check
git status --short
```

**冻结附件回归（M1/M2/M3 涉及 `conversations` / `grounding` / `delivery` 时必跑）**：
- 使用本机 PG 18.7 二进制创建独立临时实例，设置：
  ```powershell
  $env:SHIYUAN_WATCH = '0'
  $env:SHIYUAN_API_AUTH = '0'
  $env:PA_SCOPE_ISOLATED = '1'
  $env:PYTHONPATH = (Resolve-Path 'core').Path
  ```
- 将 `docs/fixtures/*.py.txt` **复制到临时目录**（绝不修改原件）后用 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider` 运行，确保 5 份附件（含 15 项 grounding 与 9 项 scope）**51/51 全绿**。

### 8.3 里程碑验收报告模板

每完成一个里程碑，输出 `docs/benchmarks/personal_agent_post_v012_m{N}.md`，必须包含：
1. 本里程碑目标与已完成项清单；
2. 改动/新增文件清单与数据库迁移版本（如无迁移写明“无”）；
3. 依赖与包体增量声明（确认无新增重型 pip 依赖）；
4. 测试矩阵表（命令、退出码、通过/失败/跳过数、临时 PG 清理结果 `CLEANUP_OK`）；
5. 至少 2 个**修前 vs 修后真实返回对比案例**（正文、调用次数/Token、轨迹工作单、核验状态）；
6. 未完成项、已知限制与下阶段建议。

### 8.4 必须停下汇报的止损条件（Re-plan if）

出现以下任一情况时，**Trae 必须立即停止尝试绕过或硬改，如实汇报并等待决策**：
1. 某一步骤需要引入新的第三方重型依赖，或预估导致基础安装包体积增长 > **5 MB**；
2. 任意改动导致 `v0.11.1` 冻结附件（15 项 grounding / 9 项 scope）或 `local_only` 红队用例失败，且无法在不放宽核验的前提下修复；
3. 数据库迁移需要对现有 `pa_*` 表做破坏性改动（删列、改类型、加无默认值的 `NOT NULL` 列）；
4. 发现 `agent_loop` 的 JSON-Action 协议在典型复杂场景下频繁出现解析失败，需要决定是否引入原生 provider `tool_calls` 适配器；
5. 涉及需要真实外发大模型 API 消耗额度的验证（必须先获用户明确授权并限定调用上限）；
6. 前端或后端改动波及冻结目录、打包脚本（`core/shiyuan-core.spec`）或非 Personal Agent 核心业务模块；
7. 同一里程碑内的回归/构建错误经过 **2 轮定位修复** 仍未通过门禁时，立即止损停在当前里程碑，把完整失败日志、已改文件清单与恢复建议写入当前 `docs/benchmarks/personal_agent_post_v012_m{N}.md`，**禁止带着红灯强行进入下一里程碑**。

---

## 9. 推荐开工顺序总览

```text
M1 (P0): 双外部模型路由 + 费用透明 + 受控 tools-in-a-loop + 双模式规划确认
   └─ 门禁全绿自动放行 → docs/benchmarks/personal_agent_post_v012_m1.md
M2 (P0): Migration v23 + 过程与核验工作单 (TurnTraceCard) + 原文高亮直跳
   └─ 门禁全绿自动放行 → docs/benchmarks/personal_agent_post_v012_m2.md
M3 (P1): Migration v24 + 四层透明记忆 + 冲突裁剪 + 懒加载 Skills
   └─ 门禁全绿自动放行 → docs/benchmarks/personal_agent_post_v012_m3.md
M4 (P1): Migration v25 + 只读主动守护 (Routines) + 零重依赖表格计算 + Studio 导出
   └─ 门禁全绿自动放行 → docs/benchmarks/personal_agent_post_v012_m4.md
M5 (P2): 受控 MCP Client + HITL ApprovalCard + strict_pii 脱敏分级（纯离线 Mock 验证）
   └─ 门禁全绿收口 → docs/benchmarks/personal_agent_post_v012_m5.md
                    → docs/benchmarks/personal_agent_post_v012_summary.md
                    → 全部完成停止，等待明早审查
```

> **给 Trae 的过夜全程连续推进（M1 → M5）启动提示**：请完整读取 `docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md`，严格遵守 6 条硬红线与第 8 节止损条件，按 **M1 → M2 → M3 → M4 → M5** 顺序无人值守连续推进。每完成一个里程碑，必须跑通该关全部离线门禁（测试金字塔 + 受影响冻结附件 + 前端测试/`tsc` + `git diff --check` + 临时 PG/目录清理）并写入 `docs/benchmarks/personal_agent_post_v012_m{N}.md` 后再自动进入下一关；若同一问题修复 2 轮仍未过关，立即止损停在当前里程碑并写清失败日志与恢复建议，绝不带红灯进入下一关。M5 全部完成后输出 `docs/benchmarks/personal_agent_post_v012_summary.md` 并停止。全程 **0 次真实模型调用**，不连接外部服务、不安装第三方重依赖、不提交、不打包、不发布。
