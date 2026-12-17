# SourceLoom Personal Agent Beta 5.2 验收与评测报告（“我的记忆”用户可管理数据库）

- **日期**：2026-12-17
- **版本阶段**：Beta 5.2（Schema v15）
- **状态**：已通过阶段验收（模型替身全量回归 + 真实前后端浏览器联调；真实联网大模型与跨天真实用户试用单列为`未验证`）
- **隔离测试环境**：PostgreSQL 18.7 临时实例（端口 `56896`），`SHIYUAN_WATCH=0`

---

## 1. 基线与回归命令清单

### 1.1 上一阶段基线（Beta 5.1 · v14）
- 双库基线：`1 passed`
- 后端 `@pa` + `@legacy`：`208 tests collected` -> `208 passed in 573.64s`
- 桌面端：`10 files / 90 passed`，Vite 构建通过

### 1.2 Beta 5.2 实跑验证命令与结果
> 环境变量：`SHIYUAN_DATABASE_URL` 指向隔离 PostgreSQL（`56896`），`SHIYUAN_HOME=D:\Temp\pa-beta53-home`，`SHIYUAN_WATCH=0`。

1. **双库作用域基线**：
   - `python -B -m pytest -q -s <temp>/test_scope_baseline.py --tb=short` -> **`1 passed, 1 warning in 6.57s`**
2. **全量收集数量（`--collect-only`）vs 实际执行（`@pa @legacy`）**：
   - `python -B -m pytest --collect-only -q @pa @legacy` -> **`213 tests collected in 5.91s`**
   - `python -B -m pytest -q @pa @legacy --tb=short` -> **`213 passed, 1 warning in 676.78s`**（含新增 `test_personal_agent_memories.py` 5 项验收测试及全部 Beta 1–5.1 / legacy 用例，无跳过、无放松断言）
3. **桌面端单元测试与生产构建**：
   - `npm.cmd run test -- --silent --reporter=dot` -> **`Test Files 11 passed (11), Tests 92 passed (92)`**（含新增 `MemoryPanel.test.tsx` 2 项完整 UI 链路与 `M1` 跳转测试）
   - `npm.cmd run build` -> `tsc --noEmit && vite build` **`✓ built in 2.28s`**
4. **差异检查**：
   - `git -c core.safecrlf=false diff --check` 退出码 `0`。

---

## 2. 四类证据分类报告

### 2.1 模型替身与协议边界测试（自动化 `TestClient` + 隔离 PG，已通过）
| 验收编号 | 覆盖场景与实测行为 | 实测结论 |
|---|---|---|
| B1 | 新建“科研汇报先列待核实项”偏好；在科研汇报相关新对话召回 `[M1]`（与原文数字编号严格分开），在“城西租房合同”无关对话排除；编辑生成第 2 版、展示版本差异并从第 1 版恢复为第 3 版；锁定后 `actor="agent"` 写入返回 `409 memory_locked` | 通过 |
| B2 | 对话显式“记住：……”创建记忆；双窗口并发携带过期 `base_revision` 返回 `409 revision_conflict` 与最新对象；软删除立即退出召回与私有搜索；回收站恢复重验；无确认 `purge(confirm=false)` 被拒，`purge(confirm=true)` 清理正文、版本、来源及 `tsv` 仅留无正文日志；重启/重放旧消息来源事件与“忘掉”命令均不复活 | 通过 |
| B3 | 删除会话前预览影响，删后仅依赖该会话的自动派生记录停用且失效链接不可再打开，用户独立确认项默认保留；撤出原件后，即使 `locked=true` 的 doc-only `source_note` 仍降级 `needs_review` 并退出召回，用户独立确认决定可保留但明确提示原依据变化 | 通过 |
| D1 / D2 | SQL Spy 监测 `/api/search`、`/api/smart-search`、`/api/agent/query`、MCP 工具及 `/api/libraries`：0 次读取 `pa_*` 表，写入/编辑/删除记忆不改变原资料 ID 与排序；`recall_memories` 模拟故障时降级提示“本次未使用个人记忆”而不停摆 | 通过 |
| E1 / E2 | Schema v14 → v15 升级保留既有会话、任务与决定，重复启动幂等；含 `local_only` 涉密来源的记忆继承最严限制（`has_local_only=True`），禁止外部模型外发 | 通过 |

### 2.2 真实外部联网大模型复测
- **状态**：**`未验证`**（隔离环境未配置对外商业大模型有效密钥，未用模型替身填充真实联网结果）。

### 2.3 真实前后端浏览器联调（Uvicorn `127.0.0.1:8737` + Vite `127.0.0.1:1420` + 隔离 Schema `beta52_e2e`，已通过）
- **实测指标**：Console 错误 `0`；失败网络请求（>= 400）`0`。
- **实测流程与截图**：
  1. **新建偏好看细节**：在“我的记忆”新建“科研汇报输出顺序”（主题“科研汇报 星桥研究”），详情完整展示“记住了什么 / 为什么记住 / 在哪些场景使用 / 依据是什么与何时由谁修改”。
  2. **跨会话 M1 召回与无关隔离**：提问“帮我整理星桥研究的科研汇报进展”，界面严格分离呈现 `[M1]` 记忆卡（按钮 `查看记忆 M1`）与 `[1] 《星桥问卷.md》`、`[2] 《导师意见.md》`（按钮 `查看原文`）（见 [01_m1_and_doc_citations.png](../assets/personal-agent-beta52/01_m1_and_doc_citations.png)）；另开“城西租房合同提前几天续约？”对话，`[M1]` 召回为 `0`。
  3. **M1 直达详情、差异对比与锁定**：点击 `查看记忆 M1` 直接打开详情页，编辑至第 2 版展示红绿 diff（`- 科研汇报先列待核实项` / `+ 科研汇报先列待核实项，再附核对后建议`），点击“锁定防覆盖”显示 `已锁定`（见 [02_memory_detail_diff_locked.png](../assets/personal-agent-beta52/02_memory_detail_diff_locked.png)）。
  4. **回收站恢复与彻底删除防复活**：移入回收站后勾选“回收站”，执行两步“彻底删除 → 确认彻底删除”；整页刷新重进后活动列表与回收站均为空（见 [03_purged_after_reload.png](../assets/personal-agent-beta52/03_purged_after_reload.png)）。

### 2.4 真实用户跨天试用
- **状态**：**`未验证`**（将在 Beta 5.3 收尾后一并交付跨天试用清单）。

---

## 3. Schema v15 迁移、回退与接口摘要

### 3.1 Schema v15（`0015_personal_agent_memories`）
- 扩展 `pa_messages` 增加 `memories_json` 与 `created_memories_json`。
- 新增 PA 私有记忆表：`pa_memories`（含独立 `search_text`、`GENERATED ALWAYS ... tsv` 与 GIN 索引，与 `chunks` 完全隔离）、`pa_memory_versions`、`pa_memory_sources`、`pa_memory_events`（不设外键级联删除且不存正文，保证 `purge` 后保留无正文审计与 `source_event_key` / `suppressed_norm_key` 防复活标记）、`pa_memory_relations`。
- **回退与异常降级**：对话侧记忆召回异常时返回“本次未使用个人记忆”并继续执行跨库原文检索；模块内部不依赖自动批量总结即可完全退回纯对话与手工工作区。

### 3.2 主要接口清单（前缀 `/api/personal-agent`）
- `GET /memories`、`POST /memories`、`GET /memories/{id}`、`PATCH /memories/{id}`、`DELETE /memories/{id}`
- `POST /memories/{id}/lock`、`POST /memories/{id}/confirm`、`POST /memories/{id}/archive`
- `POST /memories/{id}/restore`（支持回收站恢复重验及指定 `target_revision` 回滚形成新修订）、`POST /memories/{id}/purge`（要求 `confirm: true`）
- `GET /conversations/{id}/delete-preview`、`DELETE /conversations/{id}?delete_standalone_memories=false`

---

## 4. 本阶段主要改动文件与遗留说明

### 主要改动文件
- 后端：`core/shiyuan/db.py`、`core/shiyuan/migrations/__init__.py`、`core/shiyuan/personal_agent/memory_models.py`、`core/shiyuan/personal_agent/memories.py`、`core/shiyuan/personal_agent/conversations.py`、`core/shiyuan/personal_agent/router.py`、`core/tests/test_personal_agent_memories.py`
- 前端：`desktop/src/personal-agent/types.ts`、`desktop/src/personal-agent/api.ts`、`desktop/src/personal-agent/MemoryPanel.tsx`、`desktop/src/personal-agent/ConversationPanel.tsx`、`desktop/src/personal-agent/Workspace.tsx`、`desktop/src/personal-agent/workspace.css`、`desktop/src/personal-agent/MemoryPanel.test.tsx`

### 遗留说明
- 当前版本仅根据显式指令（“记住……”、“忘掉……”）或“我的记忆”手工界面及“记住这条”按钮读写记忆，尚未上线自然对话自动总结、文档改版自动演化与冲突仲裁——该能力将在 **Beta 5.3** 完成。
