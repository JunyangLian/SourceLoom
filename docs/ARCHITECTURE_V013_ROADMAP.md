# SourceLoom（拾源）v0.13 架构收敛与可扩展性路线图

> 基于 `v0.12.0` 基线及本轮 Stage 1（安全/排序收口）与 Stage 2（Personal Agent 架构瘦身）落地结果编写。所有数据、文件路径、模块行数及环境依赖均来自当前工作区实测。

---

## 1. 已交付基线（Stage 1–2）

### 1.1 Stage 1：低风险隐患与排序回归收口
| 项目 | 文件 | 变更摘要 |
| --- | --- | --- |
| `_strip_locative` O(n²) 修复 | `core/shiyuan/query.py`、`mcp_server.py`、`api.py` | 改为 O(n) 右向左指针扫描；为 `search_knowledge.query` 与 `GET /api/search?q=` 增加 `maxLength=2000` 上限。 |
| `smart_intent._strip` 同构 O(n²) 修复 | `core/shiyuan/smart_intent.py` | 移除 `_PREFIX` 锚点 `^`，改用零拷贝指针扫描 `_PREFIX.match(text, pos, end)`；在 `core/tests/test_smart_search.py` 补齐等价性与 `"的"*32000` / `"只"*32000` 线性耗时回归测试。 |
| 文件名独立主题词排序回归 | `core/shiyuan/retrieval.py`、`core/shiyuan/search.py` | 为 `PathMatch` 增加 `name_phrases`（仅计 `phrase=True` 且非泛词/纯数字的文件名命中），更新 `shared_name_hits` 与正文命中配合的文件名主题加分；修复 `test_filename_subject_outranks_dense_content` 且保持 `test_short_gram_in_filename_does_not_hijack_topic_query` 通过。 |

### 1.2 Stage 2：Personal Agent 纯重构瘦身（零行为变更）
1. **抽取共享语义基元** `core/shiyuan/personal_agent/semantics.py`（248–256 行），集中维护：
   - 批次/轮次/分组：`COHORT_RE`、`normalize_cohort`、`extract_cohorts`
   - 项目/范围实体：`PROJ_ENTITY_RE`、`SCOPE_TRIGGER_PREFIX_RE`、`SCOPE_PROJECT_RE`、`extract_project`、`extract_scope_project`
   - 文档生效/草案/废止状态：`REVOKED_DOC_RE`、`DRAFT_DOC_CUE_RE`、`DRAFT_NAME_RE`、`EXPLICIT_EFFECTIVE_RE`、`EXPLICIT_EFFECTIVE_NEG_RE`、`LEADING_HEADING_STRIP_RE`、`EXPIRY_RE`、`strip_doc_ext`、`extract_relevant_snippet_scope`、`classify_rule_document_status`
   - 未确认/未决/提议：`UNCONFIRMED_CUE_RE`、`UNCONFIRMED_SNIP_RE`、`UNSETTLED_CUE_RE`、`PROPOSAL_CUE_RE`
   - 已接入 `rule_matcher.py`（843 行）、`grounding.py`（1,552 行）、`understanding.py`（774 行）、`followups.py`（2,908 行）及 `conversation_retrieval.py`，并保留原模块兼容别名。
2. **拆分 `conversations.py`（3,439 行 → 5 个无环模块）**：
   - `conversation_store.py`（628 行）：会话 CRUD、活动轮次锁、消息持久化、幂等重放与取消
   - `conversation_retrieval.py`（448 行）：单轮范围解析、查询抽取、跨库只读检索、主题切换与边界推断
   - `conversation_delivery.py`（615 行）：记忆行格式化、历史决定/现行规则分两问组装与受控模型合成核验
   - `conversation_reverify.py`（622 行）：消息/引用/记忆实时失效复核、`list_messages`、`review_citation` 与历史上下文加载
   - `conversations.py`（1,266 行）：公共门面再导出 + `run_turn_events` / `stream_prepared_turn` 流式协调器

### 1.3 离线回归验证结果（隔离临时 PostgreSQL 18.7，零真实模型调用）
- Stage 1 检索与 MCP 套件（`test_recall.py`、`test_query_constraints.py`、`test_retrieval_benchmark.py`、`test_smart_search.py`、`test_smart_search_eval.py`、`test_mcp.py`）：**111 passed + 补测 `_strip` 2 passed = 113/113 通过**
- 5 份 v0.11.1 验收补测夹具（`decision_scope` 9、`decision_grounding` 15、`grounding`/`relevance`/`review` 27，`PA_SCOPE_ISOLATED=1`）：**51/51 通过**（13.66s）
- 26 份 `core/tests/test_personal_agent*.py` 回归套件：**301 passed**；排除 2 项已知超时的冻结评测 CLI 子进程用例（`test_cli_guard_stop_exit_code_and_partial_output`、`test_live_endpoint_policy_strict_and_zero_send`）；另 1 项未改动的冻结评测测试 `test_live_cli_wiring_and_error_degrades_without_crash` 因硬编码端口 `55432` 而未匹配临时 PG 端口。
- 全部临时 PostgreSQL 实例与目录已自动清理（`CLEANUP_OK: True`）。

---

## 2. Track A：双栈 QA 与核验层收敛（✅ 已落地，归并入 Personal Agent）

**已交付实现**：
1. **`core/shiyuan/personal_agent/semantics.py` 零内部依赖化**：内置纯标准库 `normalize_text()`（NFKC / 负号 / 千分位 / 百分号归一化），断开对 `fact_checks.py` 的反向依赖，彻底避免循环引用。
2. **新增 `core/shiyuan/personal_agent/verification.py`（纯函数、零 DB、零 `pa_*` 表访问）**：
   - 统一输入契约 `EvidenceWindow(n, text, name, source_id, page, sheet, doc_status)`
   - 统一输出契约 `VerificationIssue(kind, detail, severity, source_ids, clause)`（含 `invalid_reference` / `number` / `unit` / `quote` / `status_upgrade`）
   - 下沉 `normalize` / `numbers` / `quantities` / `compact` / `extract_quotes(min_len=...)`、`check_literal_support`、`check_document_status_upgrade` 与 `verify_citation_windows`
3. **双层收敛**：
   - `core/shiyuan/fact_checks.py` 收敛为薄兼容门面，委托 `personal_agent.verification.verify_citation_windows(..., check_doc_status=True)`，普通 `/api/agent/query` 无感获得草案/废止升级拦截能力且保持零 `pa_*` 表耦合。
   - `core/shiyuan/personal_agent/grounding.py` 改用 `verification.*`，消除重复引用与字面核验依赖。
4. **测试覆盖**：新增 `core/tests/test_personal_agent_verification.py`（3/3 通过），`test_agent.py`、`test_evaluation_integrity.py`、`test_qa_foundation_hardening.py` 与全部 5 份 v0.11.1 补测夹具（51/51）全部通过。

---

## 3. Track B：重划确定性规则 vs 结构化证据绑定边界（✅ 已落地可选契约）

**已交付实现**：
1. **结构化主张契约与确定性核验器**（`core/shiyuan/personal_agent/verification.py`，同步再导出至 `fact_checks.py`）：
   - `StructuredClaim(claim_text, kind, source_ids, memory_ids, supporting_quote)`（`kind` 支持 `fact | decision | inference | gap`，单轮上限 12 条）
   - `parse_structured_claims(raw_claims)`：严格校验结构、长度与 `kind`
   - `verify_structured_claims(claims, evidence_windows, recalled_memories)`：确定性 fail-closed 核验 `invalid_reference` / `invalid_memory_reference`、`missing_evidence_source` / `missing_quote`、`missing_decision_source`、`quote_mismatch`（归一化子串包含）、数值与单位字面核验、`cohort_mismatch` 与 `status_upgrade`（讨论稿/废止不得升级为现行规定）
2. **对话合成层接入**（`core/shiyuan/personal_agent/conversation_delivery.py`）：
   - 在 Step 2 `_synthesize_conversation_model` 提示词中增加可选 `"claims"` 字段，100% 兼容旧版纯 `action` 响应。
   - 若模型返回 `claims`：执行结构化安全审查与 `verify_structured_claims`；出现非法编号或全部非 `gap` 主张被拒时严格 fail-closed 回退本地，绝不绕过到未验证的 `action`；纯结构化输出（`action` 为空）自动基于已通过核验的主张组装 `action` / `inference` 并透出 `verified_claims`。
3. **测试覆盖**：在 `core/tests/test_personal_agent_verification.py` 新增合法绑定、7 类违规拦截及 `_synthesize_conversation_model` 端到端单测（免 DB / 免真实模型）。

**职责切分原则**：确定性代码守住 ID、引文包含、数值/单位、批次与文档状态等客观不变量；同义改写、顺序与跨文档综合交由结构化模型输出 + 轻量验证，逐步减少新增中文启发式正则。

---

## 4. Track C：向量检索可扩展性（✅ 已落地 `pgvector 0.8.7` 双读接入）

**关键发现**：当前嵌入式 PostgreSQL 18.7 安装包（`C:\ProgramData\ShiyuanPG\installation\18.7.0\share\extension`）**已内置 `pgvector 0.8.7`**（`vector.control`：`comment = 'vector data type and ivfflat and hnsw access methods'`，`default_version = '0.8.7'`）。

**已交付实现**：
1. **增量迁移 v22（`0022_pgvector_dual_read`）**：`core/shiyuan/db.py` 升至 `SCHEMA_VERSION = 22`；`core/shiyuan/migrations/__init__.py` 新增 savepoint 保护的 `_migrate_v22_hook`，尝试 `CREATE EXTENSION IF NOT EXISTS vector SCHEMA public` 并新增 `chunk_embeddings.embedding halfvec` 列（无扩展或无权限的外部 PG 自动回滚 savepoint 并保持兼容）。
2. **双写 + 部分 HNSW 索引 + 渐进回填**（`core/shiyuan/embeddings.py`）：
   - `pgvector_available` / `pgvector_status` / `ensure_pgvector_index` / `backfill_pgvector`
   - `index_pending` 在扩展可用且维度 `<= 4000` 时同步写入 `BYTEA vector` 与 `halfvec embedding`，并幂等建立部分 HNSW 索引（`idx_ce_hnsw_*`，`halfvec_cosine_ops`）。
   - `backfill_pgvector` 支持从旧 `BYTEA` 列分批补填，未回填完前自动回退至旧路径避免漏召回。
3. **双读 + 作用域下推 + 优雅降级**：
   - `semantic_chunks` 优先走 `_pgvector_scores`（支持 `SHIYUAN_PGVECTOR=off` 一键关闭），将 `source_id`、`ext`、`mtime_ns`、`allowed_assets`、`excluded_assets` 直接下推 SQL，并在支持时启用 `hnsw.iterative_scan = relaxed_order`；未启用/未回填/运行期异常时无缝回退至 `int8` 缓存 / `BYTEA` 扫描。
   - **顺带修复潜在缓存隔离 bug**：为 `_VECTOR_CACHE` 键补上 `current_schema()`，防止 PostgreSQL 多 schema 下回退路径串缓存。
4. **测试覆盖**：新增 `core/tests/test_pgvector_dual_read.py`（3/3 通过，覆盖双写建索引、ON/OFF 召回一致性与作用域下推、旧行回退与回填、无扩展降级），全部临时 PG 清理正常。
5. **50k × 384 维实测基准与自动回填（已完成）**：
   - `embeddings.warm_cache()` 已接入 `pgvector` 启动自动回填（最多 10 批 × 2,000 行）并在 `pending_backfill == 0` 时直接跳过常驻 `int8` 内存矩阵；另提供 `backfill_pgvector_async()`。
   - 基准脚本 `core/scripts/bench_pgvector_vs_int8.py`（隔离 PG 18.7，50,000 条 384 维聚类归一化向量，30 查询，Top-10，HNSW `m=16, ef_construction=64` 建索引 **8.66s / 56 MB**）：

   | 方案 | Recall@10（vs 精确 float32） | p50 | p95 | 冷启动 / 建索引 | Python 常驻内存 |
   | --- | :---: | :---: | :---: | :---: | :---: |
   | `pgvector` HNSW `ef=64` | **98.00%** | **2.24 ms** | **3.35 ms** | 8.66 s（持久化） | **0.0 MB** |
   | `pgvector` HNSW `ef=100` | **99.00%** | **2.53 ms** | **3.87 ms** | 8.66 s（持久化） | **0.0 MB** |
   | `pgvector` HNSW `ef=200` | **99.33%** | **2.90 ms** | **3.93 ms** | 8.66 s（持久化） | **0.0 MB** |
   | 旧 `int8` 矩阵缓存 | 24.67% * | 27.27 ms | 33.27 ms | 4.35 s（每次重启） | 18.69 MB |

   > *说明：在高聚集 384 维向量簇内，`int8` 单向量峰值量化对微小余弦差值的排序损失显著高于 `halfvec`（float16）；`pgvector` 延迟快 **9–12×** 且 Python 零常驻矩阵内存。
6. **Personal Agent 剩余大块拆解（已完成，零新增依赖，守住 v0.12.0 177 MB 包体红线）**：
   - `grounding.py`（1,571 行 → 3 个无环模块）：`grounding_claims.py`（777+ 行）、`grounding_scope.py`（469+ 行）、`grounding.py`（414+ 行门面）
   - `followups.py`（2,955 行 → 4 个无环模块）：`followup_rules.py`（~715 行）、`followup_review.py`（~1,179 行）、`followup_store.py`（~974 行）、`followups.py`（~287 行门面）
   - `conversations.py`（1,266 行 → 941 行）：提取 `_handle_explicit_memory_command` 与 `_assemble_turn_blocks` 至 `conversation_delivery.py`
   - 7 个新拆分模块全部通过 `symtable` 全局符号完整性检查（`missing=[]`），`shiyuan-core.spec` 的 `collect_submodules('shiyuan.personal_agent')` 自动收录纯 Python 子模块，包体增量 ≈ 0 MB。

---

## 5. Track D：测试金字塔与回归门禁（✅ 已落地分层与门禁运行器）

**已交付实现**：
1. **零 PG 清理快路径**（`core/tests/conftest.py`）：追踪 `db.connect` 是否被实际调用，纯单元测试跳过连接 PostgreSQL 执行 `DROP SCHEMA`（并补充 `connect_timeout=2`）。
2. **四级 pytest 标记**（`core/pyproject.toml`）：注册 `unit`、`pg`、`ranking_gate`、`slow_eval`；已标记 `test_personal_agent_verification.py`、`test_evaluation_integrity.py`、`test_pgvector_dual_read.py`、`test_recall.py`、`test_retrieval_benchmark.py` 及 `test_smart_search.py` 核心纯单测。
3. **分层门禁脚本**（`core/scripts/run_test_pyramid.py`）：
   - `python core/scripts/run_test_pyramid.py --tier unit`：免 PostgreSQL 启动，秒跑纯单元测试
   - `python core/scripts/run_test_pyramid.py --tier ranking`：独立临时 PG 18.7 跑 `test_recall.py`、`test_retrieval_benchmark.py`、`test_query_constraints.py`、`test_smart_search.py`、`test_mcp.py` 排序回归门禁
   - `python core/scripts/run_test_pyramid.py --tier pg_core`：跑核心 RAG / PA / `pgvector` 集成回归
   - `python core/scripts/run_test_pyramid.py --tier all`：一键跑完三层并自动清理临时实例
4. **最终验证结果（隔离临时 PostgreSQL 18.7，零真实模型调用，零新增依赖，守住 v0.12.0 177 MB 包体红线）**：
   - `TIER_UNIT`：**24 passed, 1000 deselected**（16.95s，无 PG 启动）
   - `TIER_RANKING`：**110 passed**（228.84s）
   - `TIER_PG_CORE`：**105 passed** + 修复测试内重复 monkeypatch 后重跑 `test_pgvector_dual_read.py` **4/4 passed**（`106/106`）
   - `PA_FOLLOWUPS_UNDERSTANDING_LIVE`（含 `beta54a_followups`、`v0111_understanding`、`v0111_live_prep`、`v0111_live_guard`，排除 2 项 `@pytest.mark.slow_eval`）：**96 passed, 2 deselected**（270.21s）
   - `V0111_FIXTURES`（5 份补测夹具，`PA_SCOPE_ISOLATED=1`）：**51 passed**（11.49s）
   - 下一代演进战略见 [PERSONAL_AGENT_NEXT_GEN_STRATEGY.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/PERSONAL_AGENT_NEXT_GEN_STRATEGY.md)。
5. **后续维护**：2 项冻结评测 CLI 慢用例已标记 `@pytest.mark.slow_eval`，硬编码端口 `55432` 已全部改为优先读取 `SHIYUAN_DATABASE_URL`。
