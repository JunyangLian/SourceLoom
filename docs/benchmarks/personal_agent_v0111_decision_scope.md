# Personal Agent v0.11.1 · 多批次、多版本资料适用范围修复验收报告

2026 年 12 月 22 日 · 依据 [DECISION_SCOPE](../PERSONAL_AGENT_V0111_DECISION_SCOPE.md) 第 2–5 节执行

## 1. 范围、约束与结论

| 项目 | 本轮记录 |
|---|---|
| 执行范围 | 仅修改 PA 回答核验、范围选择、本地短答、记忆失效清理与回归测试：`core/shiyuan/personal_agent/grounding.py`、`conversations.py`、`memories.py`、`understanding.py`、新增 `core/tests/test_personal_agent_v0111_decision_scope.py` 与本报告 |
| 冻结项 | 未改普通检索、智能检索、评测口径、题库、Schema、版本号、前端、原样 `.py.txt` 附件及历史/配对实测结果 |
| 真实模型外发 | **0 次**；已有账本累计占用 **84 次**（含 2 次历史未知预留）保持不变；M-05、K-01 联网验证未重跑 |
| 修前复现 | 原样 9 项范围补测（独立临时 PostgreSQL 18.7）：**7 failed / 2 passed**（5 个本地组装用例 + 2 个对话 API 用例失败） |
| 修后结果 | 原样 9 项范围补测：**9 passed**；上轮引用核验附件：**15 passed**；三份既有附件：**27 passed**；PA 正式回归 26 个文件去重合计 **295 passed**（2 个冻结评测 CLI 文件内 9 项超时未完，见第 5 节） |
| 原件与格式 | `lineage.json` 全部 7 项冻结/配对文件 SHA-256 一致；`answer_grounding_live/batch.json` SHA-256 前缀 `59bcbcd015d7`；`git diff --check` 退出码 0 |
| 停止状态 | 完成回归与报告后停止；未提交、未打包、未发布；本轮创建的全部临时 PostgreSQL、临时 `SHIYUAN_HOME` 与临时目录均已确认清理（`CLEANUP_OK: True`） |

## 2. 修前复现与根因

独立临时 PostgreSQL 18.7 实例（随机 `127.0.0.1` 端口）运行第 2 节命令（`--noconftest --disable-plugin-autoload -p no:cacheprovider`），修前 **7 failed / 2 passed**：

- `DecisionScope.test_history_only_uses_requested_batch`：`used == {'d1', 'd2'}`，把第二批决定一并标为已采用。
- `DecisionScope.test_other_batch_no_history`：`used == {'d2'}`，无第一批决定时仍采用了第二批决定。
- `DecisionScope.test_other_batch_not_current_rule`：`refs == {2}`，把第二批通知列为第一批现行依据。
- `DecisionScope.test_draft_and_unrelated_rule`：输出含 `"现行规则可参考原文依据：《远帆采购第一批讨论稿.md》（E1）、《远帆采购第二批通知.md》（E2）"`。
- `DecisionScope.test_valid_rule_keeps_source_number`：`refs == {2, 3}`，未排除第二批通知 `E2`。
- `test_api_scope[both]`：`used_memory_ids` 同时包含第一批与第二批两条记忆。
- `test_api_scope[current_only]`：返回 `needs_clarification`（`"未找到对应的可用知识库名称，请确认名称或直接取消单库限定后再试。"`）。

根因：
1. `_decision_delivery_blocks` 直接截取前 3 条已确认决定和前 3 条引用，未按项目、批次/轮次、对象过滤，也未按修订/冲突关系去重。
2. 未区分文档索引版本 `current` 与条文生效状态，讨论稿/未批准/提议/已撤销/过期文件也被当作“现行规则可参考原文依据”输出。
3. 调用处 `decision_handled` 直接跳过 `local_focus_gaps`；同时 `_reverify_and_project_message` 与 `_scrub_assistant_message_memory` 此前仅清理 `suggestion`/`inference` 块，未清理“历史决定存在冲突（待确认）”等含记忆正文的 `notice` 块（本轮回归中捕获并已一并修复）。
4. `_EXPLICIT_LIB_SCOPE_RE` 与 `_parse_turn_scope_restriction` 将“只查远帆采购第一批的现行规定。”误判为不存在的知识库名称限定。

## 3. 修复摘要（P0 / P1）

### 3.1 P0 适用范围、冲突与生效状态核验

- `core/shiyuan/personal_agent/grounding.py`：
  - 新增 `extract_scope_profile`、`classify_scope_match`、`extract_relevant_snippet_scope`、`classify_rule_document_status`、`memories_conflict`，复用既有轮次/批组（`rule_matcher._extract_cohorts`）、对象标签、概念覆盖、状态标记与过期日期提取逻辑，不写死项目名、题号或顺序。
  - `_clause_supported` 增加现行规则升级防护：当主张声称“现行规定/现行规则”且不含缺口/否定/未定措辞时，若对应局部证据状态为 `draft_or_unconfirmed` 或 `revoked`，拒绝放行。
  - 同一文档混含多批条款时，`extract_relevant_snippet_scope` 按目标批次切句并继承标题/前句批次，避免第二批生效条款覆盖第一批未批准讨论稿状态。
- `core/shiyuan/personal_agent/conversations.py`：
  - 扩展 `_CURRENT_RULE_QUESTION_RE` 覆盖“的/规范”；重写 `_decision_delivery_blocks`：扫描全部候选记忆与全部候选引用（不再先截前 3 条），保留真实 `E{n}` / `M{k}` 编号。
  - 历史决定：排除其他项目/批次/对象/无关主题；未注明批次记忆标注“归属待核实”且不采用；同批次存在可靠修订链（`supersedes_memory_id` / `superseded_by` / 同 `memory_id` 高修订号）时保留新版；同批次多条无修订关系的冲突记录提示冲突并要求确认，不标采用、不反复称“你上次决定”；用户明确要求比较两批时分批标明并保留各自编号。
  - 现行规定：排除其他批次原文；明确区分 `valid_current`、`draft_or_unconfirmed`（保留真实编号仅说明尚未批准，不写“现行规则可参考原文依据”）、`revoked`（已撤销/已作废/已过期）与 `unattributed`（未写明适用批次，待核实）；无任何决定时避免无指代“这项决定”。
  - 调用处：传入 `task_id` / `task_goal`；将 `decision_gaps` 并入 `msg["gaps"]`；不再因 `decision_handled` 整体跳过 `local_focus_gaps`，仅剔除已被分问短答明确说明的缺失批次，保留未答属性/概念缺口；避免在现行规则缺失或仅问现行规则时由 `discover_associations` / `preference_order_block` 补入不相关历史建议。
  - 失效清理：`_reverify_and_project_message`（以及 `memories.py` 的 `_scrub_assistant_message_memory`）在记忆变更/删除/范围收紧/彻删时，同步移除“历史决定存在冲突（待确认）”及“未注明批次”记忆提示块，并置 `mode='local'`。
- `core/shiyuan/personal_agent/understanding.py`：
  - `_pending_block` 增加批次/轮次兼容性检查，防止跨批次记忆借待确认提示被拉入或标为已采用。

### 3.2 P1 “只查”歧义处理

- `core/shiyuan/personal_agent/conversations.py` 新增 `_classify_scope_clause` 与 `_strip_explicit_scope_prefix`：
  - 明确匹配单一活跃库名（如“只看甲库”）时保持单库限定，且不影响下一轮。
  - 包含未知库（如“只查不存在的丙库”）、多个库名（如“只查甲库和乙库”）、重名库、容器词（`知识库/目录/数据源/库`）或无法归属为查询对象的裸目标时，仍返回 `needs_clarification`（`ambiguous_scope`），绝不悄悄扩库。
  - 无容器词且含批次/轮次或查询对象词（如“只查远帆采购第一批的现行规定。”、“只查第一批”）时按普通问题处理，不触发知识库澄清；检索词清理时仅剥离“只查/仅查”触发词，保留查询主体。
  - 任务歧义判断改用 `turn_source_id is None`。

## 4. 修前与修后同题对照

环境：离线合成材料（两条已确认决定：第一批先验收再付款、第二批先付款再验收；文档：`远帆采购第一批讨论稿.md` 尚未批准、`远帆采购第二批通知.md` 现行规定先付款再验收；外部模型禁用）。

| 用户问题 | 修前实测 | 修后实测（隔离 PG，干净 schema） | 实际采用记忆与引用用途 |
|---|---|---|---|
| `远帆采购第一批的现行规定是什么？我之前怎么决定的？` | 并列采用第一批与第二批决定（`test_api_scope[both]` 中 `used_memory_ids` 含两条）；正文写 `"现行规则可参考原文依据：《远帆采购第一批讨论稿.md》（E1）、《远帆采购第二批通知.md》（E2）"` | `mode=local`，`status=completed`。回答块（`suggestion`，标签 `历史决定（来自个人记忆）`）：`"你上次决定远帆采购第一批先验收，再付款（M1）。\n目前找到的第一批文件（《远帆采购第一批讨论稿.md》（E1））为尚未批准的讨论稿/提议，还不能确认已生效的现行规定。"` `gaps` 同步记录该讨论稿缺口。 | `used_memory_ids=[M1]`；M1 `used=true`，M2 `used=false`（仅召回展示）；回答块 `citations=[1]`（`E1` 仅用于说明讨论稿未批准状态，不作生效依据）；`E2` 仅在原文依据卡片 `fact` 中保留可核验候选，未进入回答或现行规则依据 |
| `只查远帆采购第一批的现行规定。` | `status=needs_clarification`、`clarification.kind=ambiguous_scope`，正文：`"未找到对应的可用知识库名称，请确认名称或直接取消单库限定后再试。"` | `status=completed`，`mode=local`，`scope=全部知识库`。回答块（`notice`，标签 `现行规则说明`）：`"目前找到的第一批文件（《远帆采购第一批讨论稿.md》（E1））为尚未批准的讨论稿/提议，还不能确认已生效的现行规定。"` | `used_memory_ids=[]`（M1、M2 均为 `used=false`，不主动附加历史决定）；回答块 `citations=[1]`（仅说明讨论稿未批准状态）；`E2` 未进入回答 |

另在正式回归 `test_api_three_modes_local_intercepted_and_valid_model` 中固定同一输入验证了三种模式：纯本地、模型返回错误批次（M2 + 讨论稿升级现行规定）被拦截后本地回退（SSE/落库/重放/下一轮 `conversation_context` 均无被拦截的 M2 模型措辞或 `[M2]` 标记）、合法模型答复（`mode=assisted`，`used_memory_ids=[M1]`）。

## 5. 全量离线回归记录（按批次去重）

均在新建隔离临时 PostgreSQL 18.7 实例（随机 `127.0.0.1` 端口）及独立 `SHIYUAN_HOME`、`basetemp` 上运行，真实模型外发 **0 次**。

### 5.1 原样附件（未修改原件）

| 批次 | 命令 | 退出码 | 结果 |
|---|---|---:|---|
| 范围补测 9 项（第 2 节命令） | `python -B -m pytest --noconftest --disable-plugin-autoload -p no:cacheprovider -o tmp_path_retention_policy=none --basetemp <trial>/pytest_tmp/s9 -q <trial>/probe/test_scope.py --tb=short` | 0 | **9 passed**（7.28s） |
| 引用核验 15 项 | `python -B docs/fixtures/test_personal_agent_v0111_decision_grounding.py.txt -v` | 0 | **15 passed**（0.489s） |
| 既有三份附件（`grounding`/`relevance`/`review`） | 复制 `.py.txt` 到 `<trial>/fixtures3` 后 `python -B -m pytest -q <trial>/fixtures3` | 0 | **27 passed**（4.51s） |
| **附件小计** | — | — | **51 passed** |

### 5.2 `core/tests/test_personal_agent*.py` 26 个文件（去重口径）

| 批次 | 文件 | 退出码 | 去重通过 | 未完成 / 说明 |
|---|---|---:|---:|---|
| Batch C1 | `test_personal_agent_v0111_decision_scope.py` | 0 | 6 | —（新增正式回归：冲突/修订/未注明批次、第 4 条正式规定、撤销/过期/单文档多批、科研轮次、显式比较、三模式 API、P1 歧义与重名/未知库） |
| Batch B | `test_personal_agent_v0111_answer_grounding.py` | 0 | 17 | —（Batch A 中曾发现冲突 `notice` 残留 1 失败，修复后 Batch B 重跑 17/17 通过） |
| Batch A | `test_personal_agent_v0111_understanding.py`、`relevance.py`、`review_fixes.py` | — | 59 | —（Batch A 四文件合跑 76 项中 75 passed + 上述 `answer_grounding` 1 失败；扣除 `answer_grounding` 17 项后此 3 文件 59/59 通过） |
| Batch B (`pa_core_1`) | `test_personal_agent.py`、`conversations.py`、`memories.py`、`decisions.py` | 0 | 25 | — |
| Batch B (`pa_core_2`) | `test_personal_agent_evidence.py`、`maintenance.py`、`resume.py`、`resume_review.py`、`resume_x7.py` | 0 | 46 | — |
| Batch C1 | `test_personal_agent_beta32.py` | 0 | 3 | — |
| Batch C1 | `test_personal_agent_beta41.py` | 0 | 10 | — |
| Batch C1 | `test_personal_agent_beta53_fixes.py` | 0 | 4 | — |
| Batch C1 | `test_personal_agent_compare.py` | 0 | 4 | — |
| Batch C1 | `test_personal_agent_compare_audit.py` | 0 | 3 | — |
| Batch C2 | `test_personal_agent_beta54a_followups.py` | 0 | 44 | — |
| Batch C2 | `test_personal_agent_beta54a_semantics.py` | 0 | 3 | — |
| Batch C2 | `test_personal_agent_beta54a_semantic_eval.py` | 0 | 1 | —（输出：新流程近似候选+模型复核 40 条覆盖率 1.0，误报 0） |
| Batch C2 | `test_personal_agent_beta54b_followups.py` | 0 | 36 | — |
| Batch D | `test_personal_agent_v0111_live_gate.py` | 0 | 12 | — |
| Batch D | `test_personal_agent_v0111_live_guard.py` | 超时 (240s) | 14 | 1 项超时：`test_cli_guard_stop_exit_code_and_partial_output`（冻结评测 CLI 子进程测试，本轮未改评测工具） |
| Batch D | `test_personal_agent_v0111_live_prep.py` | 超时 (240s) | 8 | 8 项未完（在 `test_live_endpoint_policy_strict_and_zero_send` 处超时，后续 7 项未执行：reserve/phase/restart/unknown/parseable/first_failure/cli_wiring；本轮未改评测工具） |
| **PA 26 文件去重合计** | — | — | **295 passed** | **9 项未完/超时（均位于未修改的冻结评测 CLI 测试）** |

说明：前轮中止的扩展 PA 批次（`beta32`/`beta41`/`beta53_fixes`/`beta54a_*`/`beta54b_followups`/`compare`/`compare_audit`）本轮已全部补跑通过，无中止相加计数。

## 6. 原件校验、遗留限制与停止

- SHA-256 校验全部一致：`historical_batch` (`9d4c3baf0222...`)、`dataset_original` (`f91b76c67961...`)、`eval.py` (`c1b5078d45a6...`)、`guard.py` (`e22c37264225...`)、`paired_pilot/batch.json` (`5cb64dcaf695...`)、`result_M-05.json` (`8133c5885711...`)、`result_K-01.json` (`c87b599a367f...`)。
- `git diff --check` 退出码 0（仅既有 LF/CRLF 行尾提示）。未修改前端代码，按第 5 节无需重做前端构建。
- 遗留限制：
  1. 本轮 `live_guard`（1 项）与 `live_prep`（8 项）在离线 240s 超时下未完成，均属冻结评测工具 CLI/端点策略用例；本轮未修改 `personal_agent_v0111_eval.py` / `guard.py`。
  2. `D:\cargo-target\tmp` 中存在历史遗留的 `pa-audit-*` / `pa-beta2-*` / `pa-ui-*` 目录（非本轮创建，未擅自删除）；本轮创建的 5 个 `pa-scope-*` 临时目录及对应临时 PostgreSQL 进程均已停止并删除（全部返回 `CLEANUP_OK: True`）。
  3. 仅在离线合成材料与隔离数据库上验收；真实模型外发 **0 次**，不改变累计账本 84 次。
- 本轮完成，未提交、未打包、未发布，就此停止。
