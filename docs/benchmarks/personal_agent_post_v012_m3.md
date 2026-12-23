# Personal Agent Post-v0.12.0 · M3 验收报告（四层透明记忆 + 冲突裁剪 + 懒加载 Skills）

> 日期：2026-12-23  
> 范围：`docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md` 第 5 节 M3.1 / M3.2 / M3.3  
> 离线验证：0 次真实模型调用（Fake Provider + 隔离临时 PostgreSQL 18.7）  
> 迁移版本：**v24**（`SCHEMA_VERSION = 24`，`pa_memories` 增量列 + 新增 `pa_skills`）

---

## 1. 本里程碑目标与已完成项

| 编号 | 目标 | 完成情况 |
| --- | --- | --- |
| M3.1 | Migration v24 四层记忆字段 | ✅ `pa_memories` 增量添加 `memory_layer TEXT NOT NULL DEFAULT 'project_memory'`、`superseded_by TEXT`、`last_recalled_at TIMESTAMPTZ` 与 `idx_pa_memories_layer`；`SOUL` 铁律保持在代码与核验模板中，不入库、不可改；`procedural` 独立存 `pa_skills` |
| M3.1 | 记忆分层读写与召回过滤 | ✅ `CreateMemoryRequest/UpdateMemoryRequest` 支持 `memory_layer: user|project_memory`；`list_memories` 支持 `layer` 过滤；`recall_memories` 排除 `superseded_by` 非空的旧决定；召回投影携带 `memory_layer` |
| M3.1 | 渐进披露索引（Token 降幅 ≥ 50%） | ✅ `memories.compact_memory_index/compact_memory_line` 输出一行紧凑索引（`[M#] (层级·确认态·范围) 标题 — 短摘要`）；`agent_loop._memory_index` 仅注入紧凑索引，完整正文由 `recall_memory` 按需拉取；单测验证长度降幅 > 50% |
| M3.1 | 冲突裁剪与锁定保护 | ✅ 新确认 `task_decision` 与同范围旧未锁定决定重叠 ≥ 2 词时，旧决定写 `superseded_by = new_memory_id` 并记 `superseded` 审计事件；`locked=1` 旧决定永不自动覆盖，仅在新记忆写 `conflict_pending` 冲突提示 |
| M3.1 | Markdown 透明视图 | ✅ `GET /api/personal-agent/memories/markdown-view`（可选 `task_id/layer`）实时渲染 `USER.md` / `MEMORY.md` 风格总览（含 `memory_id`、状态、确认态、修订号、来源与已替代历史） |
| M3.2 | 懒加载 Skills 模块与路由 | ✅ 新增 `core/shiyuan/personal_agent/skills.py`：`GET/POST /api/personal-agent/skills`、`PATCH/DELETE /api/personal-agent/skills/{skill_id}`、`POST /api/personal-agent/conversations/{id}/messages/{message_id}/save-as-skill` |
| M3.2 | Skill Mediation（反 Harness Tax） | ✅ `activate_skills` 按显式 `/slug`、`@名称` 与 `trigger_keywords` 匹配，**最多激活 2 个**；`allowed_tools` 仅允许 `agent_loop.TOOL_NAMES` 子集，越权工具名 400 拒绝；内置 `version-diff-audit` / `batch-scope-check` / `evidence-inventory` 幂等播种；内置 Skill 删除仅停用 |
| M3.3 | 前端记忆与技能管理抽屉 | ✅ `MemoryPanel.tsx` 升级为 4 标签页（用户偏好 / 项目记忆 / 技能库 / Markdown 预览），支持技能启停、内置停用、Markdown 复制；`ConversationPanel.tsx` 输入 `/` 懒加载启用技能快捷列表，回答操作栏新增“存为 Skill”；新增 `MemoryPanel.test.tsx` 第 5 项覆盖 4 标签切换与技能停用 |

---

## 2. 改动 / 新增文件清单与数据库迁移版本

**后端**
- `core/shiyuan/db.py`：`SCHEMA_VERSION = 24`。
- `core/shiyuan/migrations/__init__.py`：新增 `_MIGRATION_0024_SQL` 与 `Migration(version=24, name="0024_pa_memory_layers_and_skills")`。
- `core/shiyuan/personal_agent/memory_models.py`：`MemoryLayer` 类型，创建/更新请求支持 `memory_layer`。
- `core/shiyuan/personal_agent/memories.py`：分层读写、召回过滤、`compact_memory_index`、`render_memories_markdown`、`_trim_superseded_decisions` 与锁定冲突保护。
- `core/shiyuan/personal_agent/skills.py`（新增）：内置 Skill 播种、CRUD、工具白名单校验、最多 2 个激活、`save_as_skill`。
- `core/shiyuan/personal_agent/agent_loop.py`：注入紧凑记忆索引与激活 Skill 指令，记录 `skill` 步骤；不绕过 `local_only` 与 `verification.py`。
- `core/shiyuan/personal_agent/router.py`：`/memories` 增加 `layer` 参数、新增 `/memories/markdown-view`（在 `{memory_id}` 之前注册）与 `/skills*`、`save-as-skill` 路由。
- `core/tests/test_personal_agent_memory_layers_skills.py`（新增）：1 个 `unit` + 2 个 `pg` 用例。
- `core/scripts/run_test_pyramid.py`：`PG_CORE_FILES` 纳入新测试文件。

**前端**
- `desktop/src/personal-agent/types.ts`、`api.ts`：记忆分层字段、`SkillSummary/SkillListResponse/MemoryMarkdownView` 与技能/Markdown API。
- `desktop/src/personal-agent/MemoryPanel.tsx`、`MemoryPanel.test.tsx`：4 标签页、技能库列表启停、Markdown 预览与复制、新测试用例。
- `desktop/src/personal-agent/ConversationPanel.tsx`：`/` 快捷技能列表（懒加载）、回答操作栏“存为 Skill”。
- `desktop/src/personal-agent/workspace.css`：标签栏、技能库、Markdown 预览与快捷列表样式。

**数据库迁移版本：v24（`0024_pa_memory_layers_and_skills`，仅增量列/新表/索引，无破坏性改动）**。

---

## 3. 依赖与包体增量声明

- 未新增任何第三方 pip / npm 依赖；未改动 `core/shiyuan-core.spec`。
- 新增 `skills.py`、Markdown 渲染、冲突裁剪均为纯 Python 标准库实现。
- 未引入重型依赖；177 MB 零重依赖红线保持。

---

## 4. 测试矩阵

| 门禁 | 命令 | 退出码 | 通过 / 失败 / 跳过 | 备注 |
| --- | --- | --- | --- | --- |
| 测试金字塔 · 全量 | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | UNIT 26 passed（1009 deselected）；RANKING 110 passed；PG_CORE 117 passed；失败 0 | `CLEANUP_OK: True` |
| 冻结附件（5 份） | 临时目录复制 `docs/fixtures/*.py.txt` 后 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`（`PA_SCOPE_ISOLATED=1`） | 0 | 51 passed | `CLEANUP_OK: True` |
| 前端 Vitest | `npm test -- --run`（`desktop/`） | 0 | 13 个测试文件 / 110 passed | 首次运行因 ConversationPanel 挂载即请求 `/skills` 导致 `Workspace.handoff.test.tsx` 2 项严格 mock 失败；已改为输入 `/` 懒加载后全绿 |
| 前端类型检查 | `npx tsc --noEmit`（`desktop/`） | 0 | — | 无类型错误 |
| 代码卫生 | `git diff --check` | 0 | — | 仅 LF→CRLF 提示，无空白错误 |
| 临时 PG / 目录清理 | 运行器 `finally` + 临时目录复核 | — | — | `CLEANUP_OK: True`，无 `shiyuan_*` 残留 |

---

## 5. 修前 vs 修后真实返回对比案例

### 案例 1：同范围冲突决定的自动裁剪与召回排除

操作：依次确认两条同范围 `task_decision`：
- 旧：`远帆采购第一批付款顺序：先付款再验收（讨论稿）`
- 新：`远帆采购第一批付款顺序：先验收再付款（正式通知）`

**修前（M2 结束时）**
- 两条决定均为 `active`，旧决定无 `superseded_by`；`recall_memories("远帆采购第一批付款顺序")` 同时召回新旧两条冲突决定，模型上下文出现相互矛盾的付款顺序。

**修后（M3）真实返回**
```json
{
  "old_superseded_by": "pamem_427934fc8b26",
  "new_memory_id": "pamem_427934fc8b26",
  "old_events": ["superseded", "create"],
  "recalled_ids": ["pamem_427934fc8b26"]
}
```
- 旧决定仍保留完整历史与审计事件 `superseded`，但不再进入活跃召回；召回只包含新决定。
- 锁定保护：`locked=True` 的旧决定在新决定确认后 `superseded_by` 仍为 `None`、`locked=True`，新记忆产生 `conflict_pending` 事件等待用户确认（测试断言通过）。

### 案例 2：Skill 懒加载激活与 Markdown 视图

**修前（M2 结束时）**
- 无 `pa_skills` 表与 `/skills` 路由；程序性 SOP 只能塞进记忆正文或 System Prompt；`/memories/markdown-view` 不存在。

**修后（M3）真实返回**
```json
{
  "active_skills": [
    {
      "slug": "version-diff-audit",
      "name": "多版本差异核查",
      "reason": "explicit",
      "tools": ["search_kb", "read_chunk_window", "compare_versions", "verify_draft_claims"]
    }
  ],
  "markdown_head": "# 拾源个人记忆总览\n\n> 生成时间：2026-12-23T01:37:04+08:00 · 共 2 条（不含回收站）\n\n## USER.md · 用户偏好\n\n- （暂无）\n\n## MEMORY.md · 项目记忆\n\n- `pamem_427934fc8b26`（active · 用户已确认 · 第 1 版 · 限定主题：远帆采购第一批 · 来源：用户显式输入） **远帆采购第一批付款顺序** — 远帆采购第一批付款顺序：先验收再付款（正式通知）\n"
}
```
- 输入 `/version-diff-audit ...` 仅激活 1 个 Skill；多关键词输入最多激活 2 个；越权工具 `write_file` 创建请求返回 400。
- 前端 `MemoryPanel` 4 标签切换：项目记忆仅显示 `project_memory`，用户偏好仅显示 `user`，技能库展示 `/version-diff-audit` 并可停用，Markdown 预览实时展示 `## USER.md · 用户偏好`。

---

## 6. 未完成项、已知限制与下阶段建议

- **已知限制**
  1. `last_recalled_at` 列已落库但召回阶段处于只读快照中，暂不写入召回时间戳（避免破坏只读事务与冻结回归）。
  2. 冲突裁剪基于同范围 + 词重叠启发式（≥ 2 个中文二元组/英文词），不做语义模型判断，保守优先。
  3. 前端技能库暂只支持启停与停用/删除，新建/编辑 Skill 通过 API 或“存为 Skill”完成。
  4. Skill 激活目前注入任务指令并记录轨迹步骤，工具集合仍为 5 个只读工具全集（`allowed_tools` 已校验为子集并随 Skill 传给模型）。
- **下阶段建议**
  - 按施工单进入 **M4**：Migration v25 Routines 只读守护 + 零重依赖 `table_calc.py` + Studio 成品导出与 `ArtifactDrawer`。
