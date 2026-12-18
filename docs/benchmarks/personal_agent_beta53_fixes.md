# SourceLoom Personal Agent Beta 5.3 专项修复验收报告

- 日期：2026-12-17
- 修复基线：`v0.10.0`（`3285d4e`，Schema `v16`）
- 本轮版本：本地工作区修复完成（Schema 升级至 `v17` / `0017_personal_agent_beta53_fixes`，**暂未打包、未推送 Git，未进入 Beta 5.4**）
- 依据文档：[PERSONAL_AGENT_BETA53_FIX_HANDOFF_20261217.md](../PERSONAL_AGENT_BETA53_FIX_HANDOFF_20261217.md)

> **版本差异声明**：GitHub Release 已发布的 `v0.10.0`（`3285d4e`，Schema `v16`）仍为修复前版本，不包含本轮对彻底删除残留清理、多规则精确匹配及 `v17` 升级修复的改动。当前全部修复代码与迁移仅位于本地工作区；如需向用户交付补丁，按第 5 节顺序先打候选安装包并做覆盖升级验证。

---

## 1. 修复前后核心能力对照

| 维度 | 修复前基线（`v0.10.0` / `3285d4e` / `v16`） | 修复后工作区（Schema `v17`） |
|---|---|---|
| Review 探针 (`test_personal_agent_beta53_review.py`) | **4 failed, 1 passed** (`BASELINE_EXIT=1`) | **5 passed, 0 failed** (`EXIT_REV=0`) |
| 彻删派生残留检查（6 处） | 5 处残余：`actions_api`、`actions_storage`、`message_cache`、`assistant_blocks`、`queue`、`suppression` 合计失败列表含 `['actions_api', 'actions_storage', 'message_cache', 'queue', 'suppression']`（且助理消息体同步检出） | **6 处全部 0 残留**；用户原始输入文本保留，跨会话历史 `[M1]` 召回卡片与助理区块同步清洗，重新加载后仍清零 |
| 抑制键防回流 | `pa_memory_events.suppressed_norm_key` 与 `reason` 明文存储被删偏好正文 | 转为 `sha256:v1:<hex>` 不可逆摘要，旧来源事件不得自动重放，仅用户新对话再次明确表达允许新建 |
| 来源改版匹配范围与策略 | 截取新版首个 chunk 前 500 字，`_extract_doc_fact` 命中首个数字规则直接覆写（`second-rule` 被前面 `7 天` 覆盖、`no-match` 与 `ambiguous` 误覆写原值） | `rule_matcher.py` 纯函数按 `ordinal` 枚举全部 `chunks`，还原追踪规则项目、轮次/分组（持久化 `pa_memory_sources.heading_context`）、指标修饰、动作语义、单位量纲与比较方向；歧义 / 无匹配 / 组别变化 / 方向变化 / 单位缺失均保持原值与修订号并标为 `needs_review` |
| 原文精确定位与历史溯源 | 来源引用指向整片前段，旧版被覆盖后易导致新版详情混淆或历史摘录失效污染现行判断 | 按归一化分片文本 `normalize_ws_v1` + `compute_quote_hash` 锚定具体条款 `start/end`；旧修订保留 `is_historical=true`（`superseded`），撤出原件后主动隐藏全部现行与历史摘录及路径 |
| 历史旧库升级（`v16 -> v17`） | 无历史彻删残留清理及误改恢复 | `0017_personal_agent_beta53_fixes`（含 `_migrate_v17_hook`）幂等清洗旧动作/队列/消息缓存/抑制明文，并利用历史版本和现行原件重算受影响 `source_note`（唯一匹配恢复新版、无法唯一确定降级 `needs_review`） |
| 并发与锁冲突防护 | 并发 `resolve`/`undo`/维护写入存在状态竞态或被锁阻断时缺少版本前校验 | 显式行锁 `FOR UPDATE`；已彻删动作撤销/仲裁返回 `409 memory_purged`；人工编辑后撤销/采用返回 `409 revision_conflict`；原件继续升版后旧冲突提案被自动标旧并拒绝应用（`409 source_version_stale`） |

---

## 2. 彻删清理、旧库升级与并发恢复实测

### 2.1 彻删 6 处残留检查计数对照

| 检查点 | 修复前（`v0.10.0`） | 修复后（本地 `v17`） | 保护策略与补充验证 |
|---|---:|---:|---|
| `actions_api`（`GET /maintenance/actions`） | 命中残留（1+ 条含被删标记） | **0** | `purge_memory` 标记 `resolution='purged'` 且脱敏历史操作正文，`list_actions` 过滤 `purged` 记录 |
| `actions_storage`（`pa_maintenance_actions` 表列） | 命中残留 | **0** | 原子清空 `summary` / `before_content` / `after_content` / `proposed_json` 并保留审计骨架字段 |
| `message_cache`（`memories_json` / `created_memories_json` / `maintenance_json`） | 命中残留 | **0** | `cleanup_purged_memory_derivatives` 清洗全部会话消息 JSON 引用与 `[M#]` 召回块；`conversations.py` 补充标记 `block_subtype` 并隔离本轮 `maintenance_json` |
| `assistant_blocks`（助理消息 `content` / `blocks_json`） | 视对话构造存在 `[M#]` / 派生提示残留 | **0** | `_scrub_assistant_message_memory` 精准清除 `memory_created` 块与对应 `[M#]` 召回行，**保留 `role='user'` 原始输入文本** |
| `queue`（`pa_maintenance_events.payload_json`） | 命中残留 | **0** | 完成事件调用 `_strip_completed_event_payload` 释放正文字段；彻删时彻底脱敏关联事件负载 |
| `suppression`（`pa_memory_events.suppressed_norm_key` / `reason`） | 命中明文残留 | **0** | 抑制键保存 `sha256:v1:` 摘要，原因字段统一改为无正文固定摘要 |

- **部分轮次与事务失败恢复**：`test_purge_recall_scrub_partial_turn_re_remember_and_rollback` 已验证未完整结束（`error` / 取消）的流式轮次不得进入长期记忆或误清他人记忆；当 `cleanup_purged_memory_derivatives` / `process_pending_events` 注入异常失败时事务完整回滚，恢复后重跑幂等收敛且仅用户在新对话明确再次表达时重新记住（旧抑制摘要不拦截新显式意图）。

### 2.2 Schema `v16 -> v17` 升级修复结果

`test_v16_to_v17_repair_idempotent_and_sql_spy` 在独立临时 PostgreSQL schema 中直接构造成型含残留的 `v16` 历史库（含旧偏好彻删残留、明文抑制键、被 `v0.10.0` 误更新为“7 天上限”的星桥摘记，以及新版已失去唯一匹配的极光摘记）：

1. **残留清零**：升级后 `pa_messages`（仅保留用户输入）、`pa_maintenance_actions`、`pa_maintenance_events`、`pa_memory_events` 中历史标记全部清零。
2. **抑制键哈希化**：历史 `suppressed = TRUE` 的抑制键全部升级为 `sha256:v1:...` 摘要，再次执行 `migrations.apply_all` 返回空列表 `[]`（幂等）。
3. **历史误改修正与保守降级**：
   - 原 `v1`（30 秒排除）→ `v16` 误改 `v2`（7 天上限）的星桥摘记，在新版含 `7 天` + `45 秒` 双规则时自动从 `v1` 语义对齐到 **`v3` (`active`，作答时间不足 45 秒的样本排除)**。
   - 新版缺失原匹配规则（仅剩 `10 天` 回收规则）的极光摘记，保守降级为 **`needs_review`（`verify_reason='no_matching_rule'`）**，等待人工核实。

---

## 3. 规则匹配精确度、原文定位与代码变动

### 3.1 规则对齐与保护边界（`rule_matcher.py` + `maintenance.py`）

- **全分片遍历与重叠去重**：`extract_rules_from_chunks` 按 `ordinal` 扫描已确认版本的全部 `chunks`，跨分片边界连续追踪 `#`/`##` 层级标题并持久化至 `pa_memory_sources.heading_context`（确保 `v1` chunk 在 `v2` 建索引覆盖后仍保留「第一轮/对照组」等轮次分组语义）；仅针对相邻分片全局字符区间重叠且同句同值的片段去重。
- **独立纯函数验证结果**（`test_rule_matcher_precision_cohorts_direction_and_overlaps`）：
  - `> 500` 字（实测 `> 1400` 字跨分片）前段含 `7 天` 回收上限干扰 + 分片重叠重复 `45 秒` 片段：唯一匹配 `unique_update -> 45 秒`。
  - 同项目不同分组（`## 第二轮对照组`）：触发 `insufficient_evidence (cohort_mismatch)`。
  - 比较方向翻转（`不足 -> 超过`）：触发 `insufficient_evidence (direction_changed)`。
  - 单位缺失（`不足 45`）：触发 `insufficient_evidence (unit_missing_or_incompatible)`。
  - 标题与规则粘连（`# 导师组会意见 星桥研究规则：...`）：正确剥离前置标题提取规则主体与项目实名。
- **多动作及并发防护**（`test_source_update_chunk2_stale_v2_and_withdrawn_history`）：
  - 同一资产多条不同签名规则并存不错误去重；聊天维护卡片按 `event_id` 严格隔离，跨对话轮次不混入其他来源变更卡片。
  - `v2` 已产生待裁决冲突后再升版至 `v3`，直接请求旧 `v2` 冲突返回 `409 source_version_stale` 并自动保留 `v3` 新冲突提案。
  - 原件取消选中撤出库范围（`selected = 0`）后，现行及 `superseded` 历史来源的 `excerpt` 与 `path` 全部隐藏，`source_note` 状态降为 `needs_review (verify_state='unavailable')`。

### 3.2 改动文件清单

- **后端**：
  - [core/shiyuan/db.py](../../core/shiyuan/db.py)：`SCHEMA_VERSION = 17`
  - [core/shiyuan/migrations/__init__.py](../../core/shiyuan/migrations/__init__.py)：新增 `_MIGRATION_0017_SQL`、`heading_context` 字段、维护索引与 `_migrate_v17_hook`
  - [core/shiyuan/personal_agent/rule_matcher.py](../../core/shiyuan/personal_agent/rule_matcher.py)（新增）：纯函数规则解析、全分片提取、跨分片标题路径还原与追踪对齐
  - [core/shiyuan/personal_agent/memories.py](../../core/shiyuan/personal_agent/memories.py)：`cleanup_purged_memory_derivatives`、`sha256:v1:` 抑制哈希、历史来源投影、预升级兼容 `_has_source_heading_col` 与实名保留原因保护
  - [core/shiyuan/personal_agent/conversations.py](../../core/shiyuan/personal_agent/conversations.py)：消息块子类型标记、历史召回清洗隔离及本轮维护动作作用域隔离
  - [core/shiyuan/personal_agent/maintenance.py](../../core/shiyuan/personal_agent/maintenance.py)：规则对齐改版演化、事件负载释放、行锁并发与陈旧版本冲突拒绝、`run_v17_upgrade_repair`
- **前端**：
  - [desktop/src/personal-agent/types.ts](../../desktop/src/personal-agent/types.ts)、[Workspace.tsx](../../desktop/src/personal-agent/Workspace.tsx)、[ConversationPanel.tsx](../../desktop/src/personal-agent/ConversationPanel.tsx)、[MemoryPanel.tsx](../../desktop/src/personal-agent/MemoryPanel.tsx)：`memoryRevisionTick` 跨对话失效刷新、待复核解释提示、`历史版本来源` 标记、新版核实入口与原文高亮 `focus.snippet` 透传
- **测试与证据**：
  - [core/tests/test_personal_agent_beta53_fixes.py](../../core/tests/test_personal_agent_beta53_fixes.py)（新增 4 项全面回归）
  - [desktop/src/personal-agent/MemoryPanel.test.tsx](../../desktop/src/personal-agent/MemoryPanel.test.tsx)（新增 Beta 5.3 修复交互单测）
  - [docs/assets/personal-agent-beta53-fixes/](../assets/personal-agent-beta53-fixes/)（3 张联调截图）

---

## 4. 自动化回归命令、实际结果与模型路径

> **使用模型路径声明**：本轮全部自动化测试与真实浏览器端联调均在**离线本地模式（规则确定性管线与内置 `model-stub`）**下执行，**未使用外部联网商业大模型**。真实外部商业模型多轮追问、记忆纠正及一周个人试用将在第 5 节后续阶段单独验证，此处不将本地替身表现计作联网模型实测成绩。

以下所有通过结论均在**最后一次代码编辑完成之后**实测运行取得（临时隔离 PostgreSQL 18.7，端口 `56898`）：

1. **Review 探针（5/5 全过，修复前基线 1/5）**
   ```powershell
   $env:SHIYUAN_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:56898/postgres'
   $env:SHIYUAN_HOME = 'D:\Temp\pa53fix-home'
   $env:SHIYUAN_WATCH = '0'
   $env:PYTHONPATH = "$PWD\core"
   python -B -m pytest -q -s D:\Temp\pa53fix-probe\test_personal_agent_beta53_review.py --tb=short
   ```
   结果：`5 passed, 1 warning in 20.43s`（`EXIT_REV=0`）。`single-control`、`second-rule` 均演进为 `2 active 星桥研究规则：作答时间不足 45 秒的样本排除`；`no-match`、`ambiguous` 保持 `1 needs_review 星桥研究规则：作答时间不足 30 秒的样本排除`。

2. **双库作用域基线**
   ```powershell
   python -B -m pytest -q -s D:\Temp\pa53fix-probe\test_scope_baseline.py --tb=short
   ```
   结果：`1 passed, 1 warning in 5.68s`（`EXIT_SB=0`）。

3. **全套 Personal Agent（14 个文件，含新增 `test_personal_agent_beta53_fixes.py`）与旧入口回归（11 个文件）**
   ```powershell
   Push-Location core
   $pa = @(Get-ChildItem -Path 'tests/test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
   $legacy = @(
       'tests/test_agent.py', 'tests/test_task_context.py', 'tests/test_smart_search.py',
       'tests/test_smart_search_eval.py', 'tests/test_knowledge.py', 'tests/test_knowledge_atoms.py',
       'tests/test_knowledge_governance.py', 'tests/test_mcp.py', 'tests/test_selection_versions.py',
       'tests/test_api_auth.py', 'tests/test_v0_8_1_foundation.py'
   )
   python -B -m pytest --collect-only -q @pa @legacy
   python -B -m pytest -q @pa @legacy --tb=short
   ```
   结果：**收集数量 `222 tests collected in 6.59s`**，实际执行 **`222 passed, 1 warning in 751.45s (0:12:31)`**（`COL_EXIT=0 ALL_EXIT=0`，0 失败、0 跳过）。其中 `test_v16_to_v17_repair_idempotent_and_sql_spy` 与 `test_d1_d2_maintenance_sql_spy_and_v15_to_v16_migration` 的 SQL Spy 均校验通过：普通检索（`/api/search`）、智能检索（`/api/smart-search`）与 MCP 检索对 `pa_*` 表读取次数为 **0**，且原件排序完全一致。

4. **桌面端 Vitest 与生产构建**
   ```powershell
   Push-Location desktop
   npm.cmd run test -- --silent --reporter=dot
   npm.cmd run build
   ```
   结果（在无后台 `pytest` CPU 争抢的独立运行中）：
   - `Test Files 11 passed (11), Tests 94 passed (94)`（Duration `46.34s`；注：此前曾与后端 `pytest` 并发争抢 CPU 时触发 `ConversationPanel.test.tsx` 与 `DecisionPanel.test.tsx` 各 1 例 5000ms 超时，停止并发后重跑全部 94/94 通过）。
   - `tsc --noEmit && vite build`：**`✓ built in 2.10s`**（退出码 `0`）。

5. **代码格式与只读基线检查**
   ```powershell
   git -c core.safecrlf=false diff --check
   ```
   结果：退出码 `0`（无行尾或空白错误），且 [docs/fixtures/test_personal_agent_beta53_review.py.txt](../fixtures/test_personal_agent_beta53_review.py.txt) 与 [docs/benchmarks/personal_agent_beta5_resume.md](personal_agent_beta5_resume.md) 保持未修改状态。

---

## 5. 真实浏览器端全链路联调清单与截图

联调环境：隔离 PostgreSQL 18.7 schema `beta53_fix_e2e`（`127.0.0.1:56898`）+ Uvicorn（`127.0.0.1:8737`，`SHIYUAN_API_AUTH=1`）+ Vite（`127.0.0.1:1420`）。全链路控制台报错 **0**、HTTP `>= 400` 失败请求 **0**（首跳初始页面加载 Playwright 10 秒 settle 曾超时但页面正常渲染完成，无资源报错）。

| 路径 | 执行操作与界面实测结论 | 截图与核验状态 |
|---|---|---|
| **路径 1：自动记住 → 跨会话召回 → 彻底删除 → 重载页面** | 对话 1 发送 `以后每次科研测试总结都标注 BETA53FIX_TAG` 并自动记住；新建对话 2 问 `帮我整理科研测试总结进展` 触发 `[M1]` 召回；在「我的记忆」移入回收站并彻底删除；确认「最近自动变更与冲突」清除该条；返回对话确认对话 1 保留用户原提问而派生记住提示已清除、对话 2 `[M1]` 召回卡片与正文已清除；整页刷新重载后复核以上状态均保持清零 | [01-purge-after-reload.png](../assets/personal-agent-beta53-fixes/01-purge-after-reload.png)（画面展示重载后「我的记忆 · 回收站为空」，最近自动变更与冲突区域已随清零消失） |
| **路径 2a：多规则 `>1400` 字改版定位 45 秒规则与来源对比** | 询问 `星桥研究的排除规则是什么？` 自动生成 `30 秒` 摘记；后台将 `导师意见.md` 改版为头部干扰规则 `问卷回收时间上限 7 天` + `>1400` 字填充 + 第二分片 `作答时间不足 45 秒的样本排除` 并重索引；点击「检查来源更新」后自动演进为第 2 版 `不足 45 秒`（未受 `7 天` 误导），版本差异明确展示 `- 不足 30 秒` / `+ 不足 45 秒`，旧版来源标注「历史版本来源」；浏览器代理点击「查看原文」实测打开 `导师意见.md 的预览` 弹窗且「命中原文」含 `不足 45 秒` | [02-source-update-45s-preview.png](../assets/personal-agent-beta53-fixes/02-source-update-45s-preview.png)（注：此截图捕获到了「第 2 版 45 秒 + 版本差异 + 历史版本来源」详情界面而非叠层弹窗画面；「命中原文」含 `45 秒` 高亮锚定同时由后端 `verify_references` 与前端 `MemoryPanel.test.tsx` 验证） |
| **路径 2b：歧义规则 (`45 秒` + `60 秒`) → `needs_review` 与新版核实入口** | 原件追加 `作答时间不足 60 秒的样本排除` 与 `45 秒` 并存并重索引；点击「检查来源更新」后，条目停留在第 2 版 `作答时间不足 45 秒的样本排除`，状态徽标变为「待复核」，显示原因提示「核验提示：新版原件同一条件下出现多条候选数值规则，系统已保持原值待你复核。」，来源卡片标记「原件已改版」并提供「打开新版核实」按钮（实测可正常打开新版 `v3` 原件核实） | [03-ambiguous-needs-review.png](../assets/personal-agent-beta53-fixes/03-ambiguous-needs-review.png) |

---

## 6. 已知边界与回退说明

### 6.1 当前已知限制与待推进项（对应第 5 节）

1. **未做真实联网商业模型实测与一周个人试用**：当前仅验证本地确定性规则引擎、PostgreSQL 迁移/并发及交互联调，尚未接入真实外部商业大模型验证多轮语义改写与一周真实任务试用。
2. **规则追踪边界**：跨页/跨分片规则对齐面向具有明确比较算子与量纲单位的量化或结构化条款（含可由上下文标题补全的轮次/分组信息）；无结构化单位与比较语义的纯自然语言散文规则改版时将保守保持原值并进入 `needs_review` 等待用户人工复核。
3. **尚未打补丁包**：需按第 5 节第 1 步先在候选安装包环境下验证由已发布 `v0.10.0` 覆盖升级并重启复跑路径 1/2 后，再安排补丁发布。

### 6.2 临时服务清理与回退步骤

- **临时资源已清理**：`manage_task(Action="list")` 确认后台任务数为 0；已关闭隔离 Uvicorn（`8737`）、Vite（`1420`）与临时 PostgreSQL 18.7（`56898`），并移除 `D:\Temp\pa53fix-*` 全部临时目录。
- **代码回退步骤**：如需丢弃工作区修改，可在确认无其他待保留本地改动后针对本轮改动路径执行：
  ```powershell
  git checkout -- core/shiyuan/db.py core/shiyuan/migrations/__init__.py core/shiyuan/personal_agent/ desktop/src/personal-agent/
  Remove-Item -Force core/shiyuan/personal_agent/rule_matcher.py, core/tests/test_personal_agent_beta53_fixes.py, docs/benchmarks/personal_agent_beta53_fixes.md
  Remove-Item -Recurse -Force docs/assets/personal-agent-beta53-fixes/
  ```
- **数据库版本回退**：若独立环境已执行到 Schema `v17`，回退代码前需还原升级前备份或重建对应库 schema（因 `0017_personal_agent_beta53_fixes` 对历史彻删明文做了不可逆脱敏清洗与抑制键 `sha256:v1:` 哈希化，不可反推回旧明文）。
