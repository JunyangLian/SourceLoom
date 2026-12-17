# SourceLoom Personal Agent Beta 5.1 验收与评测报告（多对话工作区与跨库查证）

- **日期**：2026-12-17
- **版本阶段**：Beta 5.1（Schema v14）
- **状态**：已通过阶段验收（模型替身全量回归 + 真实前后端浏览器联调；真实联网大模型与跨天真实用户试用单列为`未验证`）
- **隔离测试环境**：PostgreSQL 18.7 临时实例（端口 `56896`），`SHIYUAN_WATCH=0`

---

## 1. 基线与回归命令清单

### 1.1 开工前基线（v13）
- 双库只读快照基线 (`docs/fixtures/test_personal_agent_scope_baseline.py.txt`)：`1 passed in 6.94s`
- 后端 `@pa`（10 个文件）+ `@legacy`（11 个文件）：`200 tests collected` -> `200 passed in 617.03s`
- 桌面端 Vitest（9 个测试文件）+ `tsc --noEmit && vite build`：`Test Files 9 passed (9), Tests 85 passed (85)`；构建通过

### 1.2 Beta 5.1 实跑验证命令与结果
> 环境变量：`SHIYUAN_DATABASE_URL` 指向隔离 PostgreSQL（`56896`），`SHIYUAN_HOME=D:\Temp\pa-beta53-home`，`SHIYUAN_WATCH=0`。

1. **双库作用域基线**：
   - 命令：`python -B -m pytest -q -s <temp>/test_scope_baseline.py --tb=short`
   - 结果：`1 passed, 1 warning in 5.94s`
2. **全量收集数量（`--collect-only`）vs 实际执行（`@pa @legacy`）**：
   - 命令：`python -B -m pytest --collect-only -q @pa @legacy` -> **`208 tests collected in 5.66s`**
   - 全量执行：`python -B -m pytest -q @pa @legacy --tb=short` -> **`208 passed, 1 warning in 573.64s`**（修复 `test_task_context.py::test_migration_from_9_keeps_existing_sources` 对动态迁移版本号的断言后一次全部通过；无跳过用例，保留 R01–R12 与 X1–X7 全量断言）
   - 浏览器 E2E 中发现的 SSE `start=1` 下标问题修复后，复跑核心对话验收测试：`python -B -m pytest -q tests/test_personal_agent_conversations.py --tb=short` -> **`8 passed, 1 warning in 27.86s`**
3. **桌面端单元测试与生产构建（最终编辑后）**：
   - 命令：`npm.cmd run test -- --silent --reporter=dot`
   - 结果：**`Test Files 10 passed (10), Tests 90 passed (90)`**（其中 `ConversationPanel.test.tsx` 5 项新增、`ResumePanel.test.tsx` 8 项含预览缺口清零修复、`Workspace*.test.tsx` / `Comparison.test.tsx` / `DecisionPanel.test.tsx` / `App.test.tsx` / `SmartSearchView.test.tsx` / `SearchView.test.tsx` 全部通过）
   - 命令：`npm.cmd run build` -> `tsc --noEmit && vite build` **`✓ built in 1.88s`**
4. **差异空白检查**：
   - `git -c core.safecrlf=false diff --check` 退出码 `0`。

---

## 2. 四类证据分类报告

### 2.1 模型替身与协议边界测试（自动化 `TestClient` + 隔离 PG，已通过）
| 验收编号 | 覆盖场景与真实测试行为 | 实测结论 |
|---|---|---|
| A1 | 无任务提问“星桥排除规则”，与绑定甲库`星桥研究`后重问；跨库查得乙库《导师意见.md》并通过 `reviewCitation` 打开定位；`PA` 不修改甲库原任务且旧 `/review` 仍拒绝错库引用 | 通过（8/8 含于 `test_personal_agent_conversations.py`） |
| A2 | 追问“那刚好 30 秒呢？”边界推理正确（严格小于 30 秒不包含 30 秒本身）；追问“只看甲库有依据吗”锁定 `甲库`，缺失时明示不足而不借用乙库/丙库数字 | 通过 |
| A3 | 同名任务澄清（保留原问题）；跨库《同名对照.md》异文分开引用；跨库《共有协议.md》同内容合并并保留 `also_in`；`pending_update` / `selected=0` 无效材料排除在检索与送模之外 | 通过 |
| A4 | 多会话创建、改名、置顶排序、搜索、游标翻页、独立会话上下文无隐式泄漏、跨会话伪造 `message_id/citations/review` 返回 404 | 通过 |
| A5 | 同一 `request_id` 幂等重放、同 `request_id` 异载荷冲突（409）、同会话并发占坑互斥（409）、`/cancel` 可重复取消且中断流不产生二次模型调用、进程崩溃孤立 `running` 轮次恢复为 `cancelled` | 通过 |
| A6 | 送模前、生成中、打开预览前撤出唯一依据：覆盖显式编号与无编号转述，丢弃失效文本/模型缺口（`gaps=[]`）/选中标记，保留历史条目状态 `invalidated` 与“来源已变化，重新查找”，下一轮不再复用失效正文 | 通过 |
| D1 / D2 | SQL Spy 拦截旧 `/api/search`、`/api/smart-search`、`/api/agent/query`、MCP 工具及 `/api/libraries`：0 次读取 `pa_*` 表；写入 PA 随机标记 `PA_ONLY_*` 前后，普通文档 `DOC_ONLY_*` 检索 ID、排序与过滤结果完全一致；旧知识表、索引及任务表行内容零变更 | 通过 |
| E1 / E2 | Schema v13 → v14 平滑升级保留历史任务与决定、重复 `init_db` 幂等、失败回滚恢复、旧手动工作区可用；`local_only` 全库模式禁止外部模型外发、`401/403` 鉴权拦截及用量账本吻合 | 通过 |

### 2.2 真实外部联网大模型复测
- **状态**：**`未验证`**（本轮隔离环境未配置对外可用真实商业大模型密钥，未用模型替身成绩替代真实联网评测；待用户在设置中填入有效凭证后按同样合成资料验证）。

### 2.3 真实前后端浏览器联调（Uvicorn `127.0.0.1:8737` + Vite `127.0.0.1:1420` + 隔离 Schema `beta51_e2e`，已通过）
- **实测发现并当场修复的问题**：
  1. 初次联调在 Flow B 第 1/2 轮多块 SSE 推送时触发 `ConversationPanel.tsx` 运行时异常 `Cannot read properties of undefined (reading 'kind')`——定位为后端 `conversations.py` 两处 `enumerate(..., start=1)` 导致前端收到 1-based `index=1` 并创建稀疏数组 `[undefined, block0]`；同步修复为服务端 `start=0` 与前端非稀疏追加/判空渲染。
  2. 置顶徽标在顶栏关联任务较宽时被挤压裁切，调整 `.pa-chat-topbar-title { flex: 1 1 180px; }` 后换行完整。
- **修复后无刷新全程重测结果**：
  - Console 错误：`0`；失败网络请求（状态码 >= 400）：`0`；实时流式崩溃：`0`。
  - **Flow A（无任务跨库 + 原件高亮预览）**：输入“星桥研究问卷排除标准是什么”返回乙库 `[1] 导师意见.md` 与甲库 `[2] 研究草稿.md`；点击 `查看原文` 打开预览弹窗高亮命中片段，关闭正常（见 [01_taskless_preview_advisor.png](../assets/personal-agent-beta51/01_taskless_preview_advisor.png)）。
  - **Flow B（绑定甲库任务 + 乙库原文 + 连续追问 + 长对话底部固定输入框）**：绑定甲库 `星桥研究` 后成功引用并打开乙库 `导师意见.md`，未改写甲库任务；连续追问“那刚好 30 秒呢？”与“只看甲库有依据吗”指代与限定范围正确；滚动至底部时，最后一条助手卡片底边 `y=744px`，输入框顶部 `y=772px`（保留 `28px` 间距，零遮挡，见 [02_linked_task_long_chat_bottom.png](../assets/personal-agent-beta51/02_linked_task_long_chat_bottom.png)）。
  - **Flow C（改名、置顶与整页刷新恢复）**：重命名为“星桥核对正式会话”并置顶，刷新浏览器重新进入 Personal Agent 后置顶顺序与 3 轮 6 条消息完整恢复（见 [03_pinned_after_reload.png](../assets/personal-agent-beta51/03_pinned_after_reload.png)）。

### 2.4 真实用户跨天试用
- **状态**：**`未验证`**（Beta 5.1 尚未交付最终用户跨天试用；按手递规划将在 Beta 5.3 完成后附带跨天试用清单）。

---

## 3. 关键运行特征与指标记录（样本：`beta51_e2e` 3 库 3 文件 + 合成回归）
- **流式传输粒度**：采用真 `POST + SSE`（`started → progress → evidence → block → done` / `cancelled` / `error`）。检索核验完成后立即推送 `evidence` 事件；若启用大模型且模型仅支持整段返回，未核验文本暂存服务端，完成引用核查并持久化后再推送已验证 `block` 事件，不进行伪逐字打字机动画。
- **首个可用材料耗时**：本地检索与快照核验约在百毫秒内完成（`evidence` 事件先于生成完成发出），浏览器联调 3 轮对话无感知卡顿。
- **模型调用次数**：本轮联调默认本地规则引擎，外部模型调用 `0` 次（`mode: "local"`）；模型替身测试按配置统计 `usage_ledger` 调用次数与拒绝策略。
- **有效引用可打开数 / 总数**：自动化及浏览器 E2E 中全部当前有效引用（3/3）均经 `POST /citations/{n}/review` 复核后打开；撤出材料（100%）均被拦截打开。
- **旧入口读 PA 表次数**：SQL Spy 验证 `0` 次。

---

## 4. Schema v14 迁移、回退与 API 示例

### 4.1 迁移与兼容（`core/shiyuan/migrations/__init__.py`）
- 新增 `0014_personal_agent_conversations`（`SCHEMA_VERSION = 14`）：
  - `pa_conversations`（会话元数据、置顶索引、`linked_task_id` `ON DELETE SET NULL`）
  - `pa_turn_requests`（请求幂等与单会话活动互斥部分唯一索引 `idx_pa_turn_one_running` WHERE `status = 'running'`）
  - `pa_messages`（消息顺序 `UNIQUE (conversation_id, seq)`、依赖列表 `dependency_refs_json`、`invalidated_json`）
  - `pa_message_citations`（每条引用的来源位置、`quote_hash`、`also_in_json` 与失效状态）
- **回退路径**：模块内前端提供“单轮续接”（Beta 5.0 `ResumePanel`）与“手动工作区”（Beta 1–4.1 全功能）切换；若暂停新对话入口，不删除表且不反向修改 `pa_tasks` 与任何旧库数据。

### 4.2 实际 HTTP + SSE 协议示例
- **发起轮次流**：`POST /api/personal-agent/conversations/{conversation_id}/turns`
  - 请求体：`{"request_id": "req_...", "text": "星桥研究问卷排除标准是什么", "task_id": null, "base_revision": null, "reply_to_message_id": null}`
  - SSE 帧序列：
    1. `{"seq": 1, "event": "started", "conversation_id": "...", "request_id": "...", "user_message_id": "pamsg_..."}`
    2. `{"seq": 2, "event": "progress", "stage": "retrieving", ...}`
    3. `{"seq": 3, "event": "evidence", "citations": [{"n": 1, "source_label": "乙库", "name": "导师意见.md", "state": "current", ...}], ...}`
    4. `{"seq": 4, "event": "block", "index": 0, "block": {"kind": "fact", "label": "原文依据", ...}}`
    5. `{"seq": 5, "event": "done", "message": {"message_id": "...", "status": "completed", "citations": [...], "gaps": [...], ...}}`
- **其余接口**：`POST/GET /api/personal-agent/conversations`、`PATCH/DELETE /api/personal-agent/conversations/{id}`、`GET /api/personal-agent/conversations/{id}/messages?cursor=...`、`POST /api/personal-agent/conversations/{id}/turns/{request_id}/cancel`、`POST /api/personal-agent/conversations/{id}/messages/{mid}/citations/{n}/review`。

---

## 5. 本阶段主要改动文件与遗留说明

### 主要新增/改动文件
- 后端：
  - `core/shiyuan/db.py`、`core/shiyuan/migrations/__init__.py`、`core/shiyuan/api.py`（CORS 增加 `PATCH`）
  - `core/shiyuan/personal_agent/conversation_models.py`、`core/shiyuan/personal_agent/conversations.py`、`core/shiyuan/personal_agent/router.py`
  - `core/tests/test_personal_agent_conversations.py`、`core/tests/test_personal_agent.py`、`core/tests/test_personal_agent_decisions.py`、`core/tests/test_task_context.py`
- 前端：
  - `desktop/src/api.ts`（`requestSseStream`）
  - `desktop/src/personal-agent/types.ts`、`desktop/src/personal-agent/api.ts`
  - `desktop/src/personal-agent/ConversationPanel.tsx`、`desktop/src/personal-agent/Workspace.tsx`、`desktop/src/personal-agent/ResumePanel.tsx`、`desktop/src/personal-agent/workspace.css`
  - `desktop/src/personal-agent/ConversationPanel.test.tsx`、`desktop/src/personal-agent/ResumePanel.test.tsx`

### 遗留说明
- 仅在合成小规模语料（3 库、6–8 篇文档）上完成浏览器联调，大规模个人知识库跨库同名冲突与高并发长流表现仍需后续真机试用补充数据；
- 本阶段按设计尚未引入跨会话自动记忆（将在 **Beta 5.2** 与 **Beta 5.3** 依次建设）。
