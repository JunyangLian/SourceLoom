# Personal Agent（Beta 2.1）交接稿可靠性回归与验收报告

- **日期**：2026-12-16
- **目标范围**：PA17–PA27（前端交接稿统一核验、缓存防误发、核验时间一致性、二次确认稳定快照、并发串任务与离线纯笔记降级）+ 后端 `get_task / review_selection / verify_references` 短事务只读快照一致性
- **数据库 Schema**：保持 `12`（`0012_personal_agent_tasks`，无新增表，老任务与既有个库数据零改动兼容）

---

## 1. 基线问题复现（修复前实测）

保留 [`docs/fixtures/Workspace.handoff.test.tsx.txt`](../fixtures/Workspace.handoff.test.tsx.txt) 为原始基线，复制至 [`desktop/src/personal-agent/Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) 后运行 `npm.cmd run test -- src/personal-agent --reporter=verbose`：

- **复现结果**：**8 通过（原工作区测试）、5 失败（PA17–PA21，退出码 1）**
  - **PA17 失败**：本地核心中断（`ready={false}`）点击复制时，`handleCopyClick` 走入 `writeClipboard(brief)` 兜底，1 次写入剪贴板（输出了缓存的 `连续运行 72 小时`）。
  - **PA18 失败**：预览时为 `current`，复制时变为 `pending`，`runReviewAndReconcile` 虽然返回了 `pending` 项，但 `degraded` 仅判 `changed / unavailable / check_failed`，导致删减原文后的稿件直接写剪贴板 1 次而未暂停提示。
  - **PA19 失败**：`setCheckedAt(res.checked_at)` 异步更新后，`handleCopyClick` 仍使用旧闭包 `checkedAt`（`10:00`），未能把本次核验响应的 `10:04` 写入剪贴板。
  - **PA20 失败**：`/review` 返回空 `items: []` 时，旧逻辑对 `prev` 回退保留了原 `current` 摘录且未判 `degraded`，最终把缓存 `72 小时` 写入剪贴板。
  - **PA21 失败**：首次复制得到 `changed` 出现确认按钮后，点击触发了 `bypassGate: true`，跳过了第二次 `/review` 请求，直接复制而未复核二次变化（仅发出 1 次请求）。
  - **额外发现的联调测试缺陷**：[`desktop/src/personal-agent/Workspace.beta2.test.tsx`](../../desktop/src/personal-agent/Workspace.beta2.test.tsx) 第 276 行在替换为 `ver_2` 新引用后，mock `/review` 仍返回旧 `ver_1` 引用身份；已在不降低或删除任何断言的前提下同步修正该 mock 的引用身份以匹配真实契约。

---

## 2. 修复方案与模块改动

### 2.1 后端只读快照一致性
- [`core/shiyuan/personal_agent/evidence.py`](../../core/shiyuan/personal_agent/evidence.py)：新增 `readonly_snapshot(conn)`，在非活跃写事务下通过单次短事务 `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY` 执行 `verify_references`，执行完毕即结束事务，绝不改变共享连接默认隔离级别（`read committed` / `read_only=off`）。
- [`core/shiyuan/personal_agent/tasks.py`](../../core/shiyuan/personal_agent/tasks.py)：`get_task` 与 `review_selection` 全程包裹在同一 `readonly_snapshot(conn)` 内读取任务、检查点与来源/分块状态。
- 新增真实 PostgreSQL 并发校验（[`core/tests/test_personal_agent_evidence.py`](../../core/tests/test_personal_agent_evidence.py)）：
  - `test_verify_references_uses_consistent_readonly_snapshot_under_concurrent_update`：双连接并发换版并清理旧分块时，运行中只读请求看到完整一致的更新前快照，后续请求完整收敛至 `changed`；
  - `test_readonly_snapshot_does_not_alter_session_isolation`：验证接口前后 `transaction_isolation == 'read committed'` 与 `transaction_read_only == 'off'`。

### 2.2 前端统一复核闸门与并发/编辑保护
- 新增 [`desktop/src/personal-agent/review.ts`](../../desktop/src/personal-agent/review.ts)：
  - `reconcileReviewItems`：按 9 字段完整身份对齐响应，拒绝缺失、重复、多出项与身份不符，仅顺序颠倒时还原用户原顺序与勾选标记；
  - `markUnverified`：核验失败或不完整时清除内存摘录与路径（置 `check_failed`、`snippet=null`），阻断缓存外流；
  - `handoffContentFingerprint`：基于目标、范围、进度、下一步、引用状态、可附带标志、片段内容与对照指纹计算与时间戳无关的语义快照指纹；
  - `describeChangedGateMessage`：按变化类型（如 `pending`、初次变化、二次确认再变化）生成明确提示。
- 重构 [`desktop/src/personal-agent/Workspace.tsx`](../../desktop/src/personal-agent/Workspace.tsx) 与 [`desktop/src/personal-agent/EvidenceReview.tsx`](../../desktop/src/personal-agent/EvidenceReview.tsx)：
  - 预览、复制、二次确认、手动重核、窗口/页签切回统一由 `runUnifiedReview` 协调；
  - 用 `copyGate` + 语义指纹彻底取代 `bypassGate`；编辑/切任务/切页均递增 `editEpochRef` 与序号并取消在途请求；预览期间编辑文字后要求「重新预览」；离线时允许 0 引用纯文字任务或显式点击「仅复制个人笔记」（不含摘录、旧文与路径），拒绝自动附带缓存原文，并将离线时 UI 徽标改为「核心离线 · 待重新核验」。

---

## 3. PA17–PA27 与后端回归结果

| 用例 / 套件 | 验证内容 | 实测结果 | 证据来源 |
| --- | --- | --- | --- |
| PA17 | 核心中断后暂停带出处复制，提供重试与仅复制个人笔记 | 通过（writes=0） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA18 | 预览时 `current` 复制时转 `pending`，暂停并指出对应文档 | 通过（reviews=2, writes=0） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA19 | 直接使用响应中最新 `checked_at` 生成并复制交接稿 | 通过（包含 `10:04`） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA20 | 响应空项、重复、多出项、`quote_hash` 篡改均拦截并清除旧正文 | 通过（writes=0） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA21 | 「确认复制当前交接稿」再次重核；状态二次变化继续暂停 | 通过（reviews=2, writes=0） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA22 | 初次 `changed` 暂停后，二次确认仍稳定且只写待复核与合格原文 | 通过（writes=1） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA23 | 同 chunk 不同区间倒序返回，身份/页码/勾选与顺序不串位 | 通过 | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA24 | 任务 A 滞后响应与等待期间编辑均不污染 B 或误写剪贴板 | 通过 | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA25 | 离线 0 引用可写笔记；带引用降级「仅复制个人笔记」且失败降级文本框 | 通过（零摘录/路径） | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA26 | 远端更高 revision 时暂停带依据复制，保留本地文字另存 | 通过 | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| PA27 | 预览后仅 `checked_at` 推进时不额外弹窗，直接用新时间写入 1 次 | 通过 | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| 并发与页签切回 | 连点复制去重 + 切出/切回页签只读复核且不覆盖编辑区 | 通过 | [`Workspace.handoff.test.tsx`](../../desktop/src/personal-agent/Workspace.handoff.test.tsx) |
| 后端只读快照 & 既有个测 | 并发换版短快照测试 + 原 Personal Agent 回归 | 23 passed（Beta 2+2.1 后端） | `test_personal_agent*.py` |

### 实机浏览器联调（隔离 PG + Uvicorn 鉴权开启）
- 在 `Beta21 交接复核演示` 中实测「打开预览（96 小时 + 3 轮压测）→ 磁盘更新 `质量验收标准.md` 至 5 轮并重扫入库 → 不刷新页面直接点击复制 Markdown」：第一次点击暂停复制并高亮展示「需要复核（1）」（`版本已变`），交接稿刷新为仅附合格原文 + `## 待复核`（截图 [`handoff-confirm.png`](../assets/personal-agent-beta3/handoff-confirm.png)）；随后点击「确认复制当前交接稿」发出第二次 `/api/personal-agent/review` 并更新 `checked_at` 至 `14:15:16.860106+08:00`，最终提示「交接稿已复制」且未含已过期的 3 轮旧文。

![Beta 2.1 二次确认与待复核拦截画面](../assets/personal-agent-beta3/handoff-confirm.png)

---

## 4. 失败案例、未覆盖范围与临时环境状态
- **当前阶段回归失败案例**：`0` 项失败（原 PA17–21 失败仅存在于修复前基线复现阶段，修复后全部通过）。
- **明确未测试/未覆盖范围**：
  - 未重新构建与运行原生 Windows 安装包（`SourceLoom_0.9.0_x64-setup.exe`）；
  - 未在万级真实个人文档库下测算真实端到端点击延迟。
- **临时环境清理**：已停止临时测试 Vite/Uvicorn/隔离 PostgreSQL 18.7 并清理临时测试目录，未对个人生产库或用户既有文件做任何改动。
