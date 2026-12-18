# 拾源 Personal Agent Beta 5.4A 复评修复与语义召回验收报告

- 日期：2026-12-17
- 依据：[PERSONAL_AGENT_BETA54A_COMPLETION_REVIEW_20261217.md](../PERSONAL_AGENT_BETA54A_COMPLETION_REVIEW_20261217.md) 与随附补测 [test_personal_agent_beta54a_completion.py.txt](../fixtures/test_personal_agent_beta54a_completion.py.txt)
- 基线：上轮修复报告 [personal_agent_beta54a_fixes.md](personal_agent_beta54a_fixes.md)（Schema `v19`，未提交）；本轮结果：**Schema `v20` / `0020_personal_agent_followup_completion`**
- 模型审计同步更新：[PERSONAL_AGENT_MODEL_AUDIT.md](../architecture/PERSONAL_AGENT_MODEL_AUDIT.md)（第 7、8、11 节）
- 范围：5.4A 后端完善与语义召回验证；**未进入 5.4B，未打包、未推送、未发布**。真实联网大模型未验证（无获授权配置，见审计文档）。

---

## 1. 基线：5 项补测复现

在隔离 PostgreSQL 18.7 中先复跑随附补测：**5 failed / 33.67s**。

| 用例 | 实测输出 |
|---|---|
| `expired_then_valid_quote` | 收到过期 3 万元报价即 `resolved / evidence_found`；后来的有效 4 万元报价 0 条 |
| `unmarked_then_confirmed_round` | 未标轮次的 30 秒简报即 `resolved / evidence_found`；第一轮正式稿 0 条 |
| `wrong_link_then_correct` | 点"关联错了"后跟进仍 `resolved / evidence_found`；新材料 0 条 |
| `continuous_rebind_after_unrelated_edit` | 旧发现 `invalidated / evidence_unavailable`，可用结果 1 → 0 |
| `synonyms_reach_review` | 模型调用 0 次；静默原因 `qualifier_missing:样本,排除`，0 条 |

修复后同一组补测（含合并进长期回归后的版本）：**5 passed / 29.56s**；原 7 项评审补测 7/7，历史 34 项 + 新增 10 项 + 语义 3 项全部通过（见第 5 节）。

---

## 2. 第一阶段：完成判断、错误关联恢复、换版重绑与 v19 兼容

### 2.1 结构化完成判断与阻塞条件（`followups.py`）

- `_evaluate_clause` 把片段分为 `direct`（可直接交付）、`near`（硬性条件通过、仅限定词措辞差异的近似候选）、`blocked`（主体/项目/轮次/未定表述等硬性拦截）。
- `direct` 片段产出 `blockers`：`expired_quote`（报价已过期）、`round_unconfirmed`（要求轮次但原文未标明）、`negated_statement`（否定表述）、`action_mismatch`（处理动作与缺口不同）。`pending_json` 同时保存 `items`（给用户看的条件）与 `blockers`（结构化判断），接口投影出 `blockers` 与 `provisional`。
- **只有 `state=ready` 且无 `blockers` 的发现才是"找到材料"**：一次性事项（`completion.once=true`）此时才 `resolved / evidence_found` 并记录 `resolved_by_finding_id`。带阻塞条件的发现仍可展示（过期提醒、待核实轮次），跟进保持 `active` 继续等待；同批后续版本继续核对（`_process_versions` 仅在完整命中时提前结束）。
- 立即查询（`create_followup`）与后台查询（`run_once`）共用同一判断与停止逻辑。
- 到期 `due_at`：只有存在无阻塞的完整依据才按找到材料结束，否则按 `expired / due` 结束并清理卡片。
- 期限判断补齐无时区日期兼容。

### 2.2 错误关联恢复（`feedback_finding` / `_restore_after_wrong_link`）

- `wrong_link` 否定自动结束的**唯一依据**后：仅当跟进是 `resolved / evidence_found`、`resolved_by_finding_id` 为空或正是该发现、未过 `due_at`、范围与依赖仍有效、且没有其他完整依据时，恢复为 `active`（`revision+1`，清空 `resolved_at` 与依据关联）。
- 用户已解决（`user_resolved`）、已取消（`user_cancelled`）、已到期、任务删除等终态不会被恢复；重复反馈幂等（状态与 `feedback` 相同直接返回，不重复改状态/修订号）。
- 已取消/已失效卡片上的 `wrong_link` 不再改写状态；被否定的关联保持 `dismissed`，`review_key` 去重保证同一片段不重复提醒。
- 新材料在纠错之前已入库：自动结束时不推进游标（`WHERE status='active'` 未命中），或从旧游标续扫，恢复后能再次发现。

### 2.3 换版重绑（`_handle_existing_review` / `_rebind_finding`）

- 复核身份扩展为「跟进 + 片段文本 + 标题语境」；兼容旧 `review_key`（仅文本）的查表，标题语境变化时允许按新身份重新判断。
- 同一资产、同一片段文本、同一标题语境下原件出新版：把**同一条发现**的引用刷新到新版精确位置（重跑 `verify_references` 确认 `current`），`version_id/asset_id/depends` 更新，`ready` 状态保持；**不新增卡片、不重复调用模型**。
- 失效记录只保留失效原因与身份：不再把片段明文写入 `depends`，改用 `clause_hash` 与 `selected_hashes` 摘要，因此先被列表刷新为 `version_superseded`（清空证据）后，仍能按摘要重绑；撤出导致的 `evidence_unavailable` 不会重绑，保留"撤出后再选择不重推"的旧语义。
- 轮次/标题改变：旧发现按 `version_superseded` 失效，新语境（如"第二轮"）不重绑，按 `cohort_mismatch` 只作候选；否定/限制条件变化时片段文本变化 → 新复核身份重新判断。

### 2.4 存量 v19 兼容（迁移 `0020` / `compat_v19_records`）

- `pa_followups` 新增 `resolved_by_finding_id`；迁移钩子核对 `resolved / evidence_found` 且未记录依据的旧记录：
  - 唯一依据被用户否定（`wrong_link`）且仍在有效期/范围/依赖有效 → 恢复 `active`；
  - 只凭带阻塞条件的发现（从旧 `pending` 文字还原 `blockers` 并回写）自动结束 → 恢复继续等待；
  - 仅一条完整依据 → 补记 `resolved_by_finding_id`；
  - 用户主动结束、取消、到期、删除任务的终态不触碰；无法判断意图或多条并存的记录不自动改状态。
- 迁移钩子按列是否存在决定 SQL，`v18 → v20` 连跳升级不因 `0019` 钩子早于 `0020` 加列而失败。

### 2.5 五类状态对照

| 状态 | 触发 | 跟进 | 发现/卡片 | 后续行为 |
|---|---|---|---|---|
| **已解决** | 完整依据命中（一次性事项）或用户点"已解决" | `resolved`（`evidence_found` / `user_resolved`） | 找到材料：ready 保留；用户解决：卡片 `resolved`、候选 `dismissed` | 终态；`wrong_link` 不恢复；`once=false` 持续关注保持 `active` |
| **暂停** | 用户暂停 | `paused`；复核中的结果失效 `followup_paused` | 详情仅保留失效原因 | 恢复 `active` 后按游标补查；不重推已失效结果 |
| **撤回** | 原件取消选中 / 来源停用 / 资产替换 | 保持 `active`（范围失效则 `cancelled`） | `invalidated / evidence_unavailable`，摘要/摘录/模型说明清空 | 再选入不重推（同一 `review_key` 已有结果）；范围失效则停止检索 |
| **过期** | 原文"有效期至"已过 | `active`（继续等待）；`due_at` 到达且仅有带条件发现才 `expired / due` | `ready` 但 `provisional=true`、`blockers=["expired_quote"]`，附"已过期；原决定保留" | 有效材料到位后才结束一次性跟进 |
| **关联错误** | 用户对卡片点"关联错了" | 若为自动结束的唯一依据且未到期、范围与依赖有效、无其他完整依据 → 恢复 `active`；否则保持终态 | 该卡片 `dismissed / feedback=wrong_link` | 抑制该关联重复提醒；新有效材料到达后重新交付；重复反馈幂等 |

---

## 3. 第二阶段：语义召回增强与评测集

### 3.1 有界近似候选（不再依赖针对个案的关键词）

- 硬性门禁保持不变：显式范围、撤出状态、主体、项目（标题/正文实体冲突）、轮次冲突、未定表述始终拦截，绝不进入模型。
- 主体与硬性条件都通过、只有限定词未字面命中的片段成为**近似候选**：每个版本按部分命中数与是否可解析为规则打分，最多取 `MAX_NEAR_REFS = 3` 条，与严格候选一起分配 `C#` 编号送给已授权模型。
- 模型只返回编号与未决条件：选中近似候选 → 交付并附"同义表述，已由模型复核确认"提示；模型选空/超时/不可用/未配置 → 近似材料只保留为候选（沿用原 `qualifier_missing:…` 静默原因），不误报、不结束跟进；严格候选沿用本地降级。
- 保留：`review_key` 原子占用与去重、`verify_references` 现行核验与短事务终检、脱敏、记账、`MODEL_MAX_CALLS_PER_RUN = 4`（与跟进数量无关；实测 5 条跟进一轮仅 4 次模型调用）。
- 新增 `semantic_recall` 参数仅用于评测时复现旧流程，生产默认开启。

### 3.2 评测集与结果

- 数据集：[core/tests/followup_eval_cases.py](../../core/tests/followup_eval_cases.py)，**40 条**标注样例：星桥 13、租房 8、采购 8、**设备预约 6、投稿规范 5（未参与开发，`held_out=true`）**；覆盖同义改写、条件反转、错误对象、缺失限定、过期材料、明确未定、轮次冲突。
- 执行：[test_personal_agent_beta54a_semantic_eval.py](../../core/tests/test_personal_agent_beta54a_semantic_eval.py)，用例独立 schema；模型为 oracle 替身（按标注选择正确候选或拒绝全部），**只验证链路，不代表真实模型准确率**。

| 指标 | 旧流程（无近似召回） | 新流程（近似候选 + 模型复核） | 新流程·未开发新专题（11 条） |
|---|---:|---:|---:|
| 正确材料进入模型复核候选（覆盖） | 13/23 = 56.5% | 23/23 = 100% | 6/6 = 100% |
| 正确发现数（无阻塞 complete） | 6/16 | 16/16 | 4/4 |
| 带条件发现且跟进保持有效（provisional） | 7/7 | 7/7 | 2/2 |
| 误提醒（负例出现 ready） | 0/17 | 0/17 | 0/5 |
| 提前结束 | 0 | 0 | 0 |
| 模型调用总量 | 14 | 31 | 8 |
| 每条有效发现的模型调用量 | 1.08 | 1.35 | 1.33 |

说明：旧流程完全看不到 10 条同义改写正例（覆盖 13/23）；新流程全部到达复核并交付，调用增量来自负例与近似候选的复核（每轮上限 4 次）。真实外部模型表现单列，未验证。

---

## 4. 模型审计校正

- 设置页 [SettingsView.tsx](../../desktop/src/views/SettingsView.tsx) 与 `AnswerSettingsPayload`（[api.py](../../core/shiyuan/api.py)）当前**均未提供** `reasoning_effort` 与 `max_tokens` 的编辑入口；`knowledge._request` 以显式参数覆盖配置（配置 300 时实测分别传入 800、640，未传时回退 300）。需先明确"配置是默认值还是硬上限"，再决定补 UI 与厂商适配。
- `intelligence.extract_candidates` 确实缺独立预算/记账/脱敏，但静态检索显示目前仅测试直接调用、未接入生产主流程；上线该入口前补齐保护。
- 审计文档已同步：第 7 节配置项表述、第 8 节 M1/M3/M5、第 6 节跟进模型调用上限、新增第 11 节（语义召回与评测结果）。

---

## 5. 回归与交付验证

| 检查 | 结果 |
|---|---|
| 新增 5 项补测（修复前基线） | **5 failed / 33.67s** |
| 新增 5 项补测（修复后，独立复制运行） | **5 passed / 29.56s** |
| 原 7 项评审补测（独立复制运行） | **7 passed**（均含在全量回归的 282 项内） |
| `test_personal_agent_beta54a_followups.py` | **44 passed**（历史 34 + 本轮新增 10） |
| `test_personal_agent_beta54a_semantics.py` | 3 passed |
| `test_personal_agent_beta54a_semantic_eval.py` | 1 passed（40 条 × 旧/新两流程；指标与第 3.2 节一致，最终全量中复现） |
| 全量后端回归（PA 17 文件 + 旧入口 11 文件 + 2 个独立探针文件 12 项） | 收集 **282 项** → **`282 passed, 0 failed, 0 skipped`，2042.76s (34:02)**，`RUN_EXIT=0` |
| 桌面端 Vitest | 首跑 `DecisionPanel` DA01 出现一次 5s 超时（耗时 7.16s，旧已知 CPU 抖动，非本轮改动）；立即重跑 **`Test Files 11 passed (11)` / `Tests 94 passed (94)`，27.13s** |
| 桌面端生产构建 | `tsc --noEmit && vite build` → `✓ built in 2.58s`，退出码 0 |
| `git -c core.safecrlf=false diff --check` | 退出码 0 |
| 真实联网模型 | **未验证**（无获授权配置；见审计文档） |

### 5.1 复跑命令

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先配置隔离测试库和独立应用目录' }
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    # 本轮新增：完成判断/错误关联/重绑/兼容 + 语义评测
    python -B -m pytest -q tests/test_personal_agent_beta54a_followups.py tests/test_personal_agent_beta54a_semantics.py --tb=short
    python -B -m pytest -q -s tests/test_personal_agent_beta54a_semantic_eval.py --tb=short
    # 独立补测（原 7 项 + 新增 5 项）
    $review = Join-Path $env:TEMP ('pa54-review-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $review | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $review
    Copy-Item -LiteralPath tests/test_personal_agent_beta54a_followups.py -Destination $review
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta54a_review.py.txt -Destination (Join-Path $review 'test_personal_agent_beta54a_review.py')
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta54a_completion.py.txt -Destination (Join-Path $review 'test_personal_agent_beta54a_completion.py')
    python -B -m pytest -q -s $review --tb=short
    # 全套 PA 与旧入口
    $pa = @(Get-ChildItem -Path 'tests/test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    $legacy = @('tests/test_agent.py','tests/test_task_context.py','tests/test_smart_search.py','tests/test_smart_search_eval.py','tests/test_knowledge.py','tests/test_knowledge_atoms.py','tests/test_knowledge_governance.py','tests/test_mcp.py','tests/test_selection_versions.py','tests/test_api_auth.py','tests/test_v0_8_1_foundation.py')
    python -B -m pytest -q @pa $legacy --tb=short
} finally { Pop-Location }
Push-Location desktop
try { npm.cmd run test -- --silent --reporter=dot; npm.cmd run build } finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

---

## 6. 改动文件

- 后端：[followups.py](../../core/shiyuan/personal_agent/followups.py)（完成判断/阻塞条件、近似候选召回、错误关联恢复、换版重绑、v19 兼容、预算固定）、[migrations/__init__.py](../../core/shiyuan/migrations/__init__.py)（`0020`）、[db.py](../../core/shiyuan/db.py)（Schema 20）
- 测试：[test_personal_agent_beta54a_followups.py](../../core/tests/test_personal_agent_beta54a_followups.py)（+10 项完成/恢复/重绑/兼容/预算/同义用例）、[followup_eval_cases.py](../../core/tests/followup_eval_cases.py)（40 条标注集）、[test_personal_agent_beta54a_semantic_eval.py](../../core/tests/test_personal_agent_beta54a_semantic_eval.py)（新旧流程对比）
- 文档：[PERSONAL_AGENT_MODEL_AUDIT.md](../architecture/PERSONAL_AGENT_MODEL_AUDIT.md)（校正与第 11 节）、本报告

## 7. 回退

1. 保存工作区快照；本轮与 5.3、5.4A 共享未提交文件。
2. 回退 `followups.py`、`migrations/__init__.py`、`db.py`（Schema 19）与新增测试/评测/文档。
3. 已升级到 v20 的隔离库需还原升级前备份或重建 schema（v20 新增列与索引，`compat_v19_records` 会改写旧自动结束记录状态，不可自动反推）。
