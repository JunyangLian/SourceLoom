# Personal Agent Beta 5.4B 验收报告：应用内跟进闭环

2026 年 12 月 17 日 · 基线 Schema v20 工作区（本轮升级到 v21）· 依据 [Beta 5.4B 交接书](../PERSONAL_AGENT_BETA54B_HANDOFF_20261217.md)

本轮完成两件事：

1. 接入界面前修复 3 处行为：已存在同义材料时 `existing_paraphrase`、预算不足后 `budget_continues`、同义材料缺轮次 `near_round_unconfirmed`；并补齐待复核队列的持久化、公平续跑、重试/到期/崩溃恢复、v20 旧数据保护与同义完成条件判断。
2. 交付应用内跟进闭环：原对话缺口处“帮我留意”建立跟进、侧栏“跟进”入口、聚合卡片与未读状态、原文核验预览、回到原对话、用户纠错、跟进生命周期与后台开关；完成真实浏览器端到端联调、截图与全套回归。

保留现有未提交的 5.3、5.4A 和其他工作区内容。暂未开发 5.4C，未打包、未发布；未修改模型配置与授权边界，仅使用合成资料与隔离 PostgreSQL。

---

## 1. 三项前置修复（复现与验收）

隔离环境：专用临时 PostgreSQL（Schema 前缀独立，每用例独立 schema），`SHIYUAN_WATCH=0`，隔离 `SHIYUAN_HOME`；真实索引、API 与模型替身共同参与。

| 用例 | 修复前基线 | 修复后 |
|---|---|---|
| `existing_paraphrase` | `assert (0 == 1)`：建立时本地检查把近似材料当最终候选写入，`_handle_existing_review` 随后按重复跳过；3 轮调用 0 次、发现 0 条 | `existing 1 1`：建立时持久化待复核，后台首轮复核 1 次，交付 1 条正确发现 |
| `budget_continues` | `[(4, 4), (4, 4), (4, 4)]`：第 5 项被以候选落盘，后续轮次不再续跑 | `[(4, 4), (5, 5), (5, 5)]`：首轮最多 4 次，下一轮续做第 5 项，累计 5 次 / 5 项、无重复 |
| `near_round_unconfirmed` | `status=resolved`，卡片无阻塞条件：近似分支提前返回，跳过轮次检查并误结束 | `status=active`，`blockers=['round_unconfirmed']`、`provisional=True`，待核实且不误结束 |

复跑（独立探针目录，15 项 = 前轮 7 项 + 5 项 + 本轮 3 项）：

```text
15 passed, 1 warning in 60.17s
```

### 1.1 待复核状态机与持久化队列

- `pa_findings.review_state` 明确区分：`pending`（待复核）、`reviewing`（复核中，`claimed_at` 原子占用）、`done`（已交付/已复核）、`rejected`（模型明确拒绝全部近似候选，同一输入保持静默）、`exhausted`（真实请求失败达到有界上限）、`legacy`（v20 旧候选，未确认是否已付费复核）。
- `create_followup` 默认本地检查不变；`_check_version` 在“只有近似候选且本轮不能调用模型（未配置/未授权/预算耗尽）”时**只排队不调用**，写入稳定 `review_key` 与待复核行，返回仍保持首查快速。
- 新增 `_process_pending_reviews`：在每轮 `run_once` 扫描之后执行，**独立于正向复合游标和回看窗口**；按 `review_next_at / created_at / finding_id` 排序，每轮最多取 20 项，受 `MODEL_MAX_CALLS_PER_RUN=4` 与 `MODEL_TOTAL_BUDGET_S=20` 约束；未发出请求的预算不足原样顺延、不计失败次数。
- 发请求前与入库前都重核资格：跟进状态与 `revision`、后台开关、依赖（对话/任务/记忆）、范围、到期时间与引用有效性；取消/到期/撤出时失效等待项并清除派生正文。
- 失败处理有界：`model_timeout / model_error / invalid_model_json` 记一次尝试，达到 `MAX_REVIEW_ATTEMPTS=3` 后标记 `exhausted` 并保留待核实原因，可单项重试；`model_unavailable / time_budget_cutoff` 不累计失败，模型恢复启用后自动继续。
- 崩溃恢复：`state=reviewing & review_state=reviewing` 超过 `STALE_CLAIM_S=600s` 的记录按尝试次数回到 `pending` 或标记 `exhausted`；原子领取保证多连接并发只复核一次、模型只记一次账。
- v20→v21 兼容：`compat_v20_records` 把旧 `candidate + review_key` 行标记为 `legacy`，不批量重发；列表投影给出明确待核实原因与 `can_retry`，用户可通过 `POST /findings/{id}/retry` 单项重试。

### 1.2 同义改写的完成条件

`_evaluate_clause` 提炼共用完成判断：直接命中与同义（近似）命中都执行轮次缺失、否定动作、处理动作不一致与有效期检查；硬性冲突（对象/项目/轮次不一致与未定表述）继续在本地拦截、不送模。新增回归覆盖：同义 + 过期报价、同义 + 否定动作、同义 + 动作不同、同义 + 明确第一轮交付、同义 + 第二轮冲突本地拦截。

---

## 2. 应用内体验

### 2.1 在原对话建立跟进

- 对话缺口区每条具体缺口旁提供“帮我留意”；模型超时、权限/降级等系统提示按文案规则跳过。
- 轻量编辑区写明“等什么”，自动调用后端 `suggest_from_text` 建议等待对象与限定条件，可改；支持一次性/持续关注切换与可选期限；说明“一次性跟进在找到满足条件的依据后结束；默认核对全部已入库资料”。
- 保存携带来源 `conversation_id / message_id` 与幂等键；条件修改会更换幂等键，后端同时校验完整条件指纹（范围不同返回 `idempotency_scope_conflict`，条件不同返回 `idempotency_conflict`），不会悄悄返回旧跟进；失败保留编辑内容并用同一幂等键重试。
- 保存后即时展示结果：已有完整依据直接显示摘要；待核实项明确标注“待核实”；不新增伪装成用户发送的聊天消息，保留固定底部输入框、中文输入法与会话草稿。

### 2.2 侧栏入口与聚合主区

- 会话列表顶部固定“跟进”入口，显示累计新发现数徽标。
- 主区按“有新发现 > 正在进行 > 已结束”分层；同一目标一张当前卡，完整依据优先于带条件/过期材料，历史或暂定材料折叠在“其他来源”中。
- 卡片展示状态标签（已找到 / 仍在跟进 / 待核实 / 已继续跟进 / 暂停 / 已解决 / 已取消 / 已到期 / 原依据已失效）、来源对话、缺失条件优先说明与参考资料；按钮包含查看原文、回到原对话、看过、已解决、关联错了、重试核实及暂停/继续/结束/取消跟进。
- “看过”使用后端持久化 `seen_at`，按目标聚合未读；相同证据换版重绑只刷新位置、保留已读状态，不重复增加未读；内部候选、静默原因与原始模型输出不计入新发现。
- 后台开关：顶部“暂停后台跟进/恢复后台跟进”只停止主动检查，与自动记忆维护开关独立；暂停时等待项保留，恢复后继续。

### 2.3 原文与纠错

- “查看原文”先调用 `POST /findings/{id}/evidence/{index}/verify`，按发现 ID + 证据序号复核原资产/版本/片段，通过后才打开既有原文预览窗；点击前改版、撤出、来源任务删除或已失效发现均返回不可用并立即清除摘录、刷新计数；旧 UI 迟到响应在卡片已移除时不再打开预览。
- “回到原对话”定位历史消息，必要时补取分页，保留当前线程草稿并高亮对应消息。
- 删除对话预览明确列出受影响跟进数量；确认删除后跟进与发现级联清除。
- 列表刷新是只读的（不触发模型、不调用手动复跑接口），只在进入页面、恢复焦点、页面可见、外部变更事件与轮询时刷新；分页浏览长列表时暂停轮询以免打断滚动。

### 2.4 接口与数据

新增/扩展 PA 路由（均在 `/api/personal-agent` 下，仅 PA 访问 `pa_followups / pa_findings`）：

- `POST /followups/suggest`：复用 `suggest_from_text`。
- `GET /followups/overview`：按目标聚合卡片、未读计数、状态与游标分页（`cursor` + `next_cursor`）。
- `POST /followups/{id}/seen`：目标级“看过”。
- `POST /findings/{id}/evidence/{index}/verify`：发现证据复核。
- `POST /findings/{id}/retry`：单项重试待核实候选。
- `POST /followups`：增加完整条件幂等校验；`PATCH /followups/settings`、`pause/resume/resolve/cancel`、`feedback` 沿用并补充 `seen_at` 语义。

数据库迁移 `0021_personal_agent_followup_review_queue`：

- `pa_findings` 新增 `review_state / review_attempts / review_next_at / review_error / seen_at`，新增待复核索引与 `review_state` 检查约束。
- 钩子 `compat_v20_records` 只做旧候选标记与日志，不改写旧摘要/正文；重复启动幂等；不自动重发旧付费复核。
- 迁移验证：新装（全部用例 init）、v20→v21 升级并标记旧候选、重复启动 `apply_all` 返回空、以及模拟 v21 钩子中途抛错时 DDL 与数据整体回滚（仍为 v20、无新列、旧记录不变）后再次升级成功；人工回退说明见第 6 节。

---

## 3. 真实浏览器端到端联调

环境：隔离 PostgreSQL（随机 schema）+ 隔离 `SHIYUAN_HOME` + `SHIYUAN_WATCH=0` + `SHIYUAN_API_AUTH=1`；真实 Uvicorn（`127.0.0.1:8737`）+ Vite（`127.0.0.1:1420`）+ 系统 Chrome 无头模式；合成资料（甲库、乙库、收件箱暂存）；**未配置外部模型**，因此同义/近似材料自然处于待核实路径，直接原文仍可发现、打开。

全部路径一次通过，控制台 `pageerror / console error / 非预期 HTTP 4xx` 为 `[]`；截图 15 张保存于 [docs/assets/personal-agent-beta54b/](../assets/personal-agent-beta54b/)。

| 交接书验收路径 | 实测结果 | 截图 |
|---|---|---|
| 1. 建立第一轮跟进 → 临时知识暂存 → 选入乙库 → 后台自行发现 → 查看原文 → 返回甲库原对话并高亮、保留草稿 | 对话“研究方法”（限定甲库）提问无依据 → 展开缺口点“帮我留意” → 自动建议对象“星桥”与条件 → 保存后不新增伪造用户消息；文件经 `sprite/collect` 暂存，再 `libraries/{乙}/import` 选入乙库；**未调用手动复跑接口**，索引完成唤醒后台线程自行发现“已找到”；“查看原文”先核验再打开预览；“回到原对话”恢复已保存线程草稿并高亮原助手消息 | [01](../assets/personal-agent-beta54b/01-conversation-gap-followup-editor.png)、[02](../assets/personal-agent-beta54b/02-conversation-followup-created.png)、[03](../assets/personal-agent-beta54b/03-followups-found-card.png)、[04](../assets/personal-agent-beta54b/04-preview-original-evidence.png)、[05](../assets/personal-agent-beta54b/05-return-original-conversation-highlight.png) |
| 2. 旧报价出现 → 继续等待 → 收到有效报价 → 只显示一张当前卡 → 刷新后未读数稳定 | 旧报价（过期）即时显示“仍在跟进 / 还缺什么：已过期”；有效报价到位后后台自行更新为“已找到”，只保留一张当前卡，旧报价折叠在“其他来源（1）”；点“看过”后未读清零，刷新页面前后 `unread_total` 与侧栏徽标一致（持久化已读） | [06](../assets/personal-agent-beta54b/06-provisional-expired-quote.png)、[07](../assets/personal-agent-beta54b/07-valid-quote-single-card.png) |
| 3. 报告关联错误 → 恢复跟进 → 新依据到位 → 已解决 → 重启后保持结束 | 对自动结束的唯一依据点“关联错了” → 等待服务端结果后卡片变为“已继续跟进”；新依据（第一轮 55 秒）到位后重新“已找到”；点“已解决”等待服务端确认；**重启后端**并刷新页面后仍为“已解决” | [08](../assets/personal-agent-beta54b/08-wrong-link-restored.png)、[09](../assets/personal-agent-beta54b/09-after-restart-resolved.png) |
| 4. 已有同义资料、模型排队、暂停恢复、撤出后点击旧卡、删除带跟进的对话、长列表滚动、窄窗口输入框 | 同义资料在无模型时保持“待核实”且不计入新发现；暂停后台跟进显示横幅、恢复后消失，单条暂停/继续正常；撤出文件后点击旧卡先核验返回不可用，立即移除摘录且计数刷新；删除对话预览显示“关联跟进：1 项（1 项进行中）将随对话删除”并确认级联清除；种子 22 项后长列表滚动从 10 项增量加载至 26 项且旧目标可达；740×700 窄窗口输入框固定在视口内且可输入 | [10](../assets/personal-agent-beta54b/10-paraphrase-unverified-pending.png)、[11](../assets/personal-agent-beta54b/11-background-paused.png)、[12](../assets/personal-agent-beta54b/12-withdrawn-card-removed.png)、[13](../assets/personal-agent-beta54b/13-delete-conversation-followup-preview.png)、[14](../assets/personal-agent-beta54b/14-long-list-scrolled.png)、[15](../assets/personal-agent-beta54b/15-narrow-window-composer.png) |
| 5. 模型停用/授权受限时直接证据仍可打开、未验证近似项保持待核实 | 无模型配置下直接证据仍由本地规则交付并成功打开原文；近似材料保持“待核实”、无“查看原文”与“新发现”标记，并可后台续跑 | 同 03/04 与 10 |

> 联调还覆盖了一处真实问题修复：变更后的刷新不再复用变更前已发出的同路径在途只读请求（`listFollowupsOverview` 传独立 signal），避免“关联错了”后提示/计数拿到旧状态。

---

## 4. 回归与构建验证

| 检查 | 结果 |
|---|---|
| 本轮 3 项转移补测（修复前基线） | **3 failed / 18.16s** |
| 本轮 3 项转移补测（修复后，独立运行） | **3 passed / 15.19s** |
| 15 项补测（7 + 5 + 3，独立探针目录） | **15 passed / 60.17s** |
| `test_personal_agent_beta54a_followups.py` | **44 passed / 244.19s** |
| 新增 `test_personal_agent_beta54b_followups.py` | **29 passed / 138.50s**（转移 3 + 完成条件 5 + 待复核队列 10 + v20→v21 升级与失败回滚 2 + 应用内接口/未读/核验/幂等/开关 9） |
| 全量后端回归（PA 18 文件 + 旧入口 11 文件） | 收集 **298 项** → **`298 passed, 0 failed, 0 skipped`，1966.39s (32:46)**，`RUN_EXIT=0`（含 54B 文件 28 项；随后追加“v20→v21 迁移钩子失败整体回滚”用例并单独复跑该文件 **29 passed**） |
| 桌面端 Vitest | **Test Files 12 passed (12) / Tests 100 passed (100)**，57.24s（含新增 `FollowupsPanel.test.tsx` 6 项） |
| 桌面端生产构建 | `tsc --noEmit && vite build` → **`✓ built in 1.83s`**，退出码 0 |
| 真实浏览器联调 | 5 条路径全部通过，15 张截图，控制台错误 0 |
| `git -c core.safecrlf=false diff --check` | 退出码 0 |
| 真实外部大模型 | **未验证**（无获授权配置；沿用上一轮结论） |

### 4.1 复跑命令

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先配置隔离测试数据库和独立应用目录' }
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    # 15 项独立补测
    $probeDir = Join-Path $env:TEMP ('pa54b-probe-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $probeDir | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $probeDir
    Copy-Item -LiteralPath tests/test_personal_agent_beta54a_followups.py -Destination $probeDir
    $probes = foreach ($suffix in @('beta54a_review','beta54a_completion','beta54b_transition')) {
        $name = "test_personal_agent_$suffix.py"
        $target = Join-Path $probeDir $name
        Copy-Item -LiteralPath "../docs/fixtures/$name.txt" -Destination $target
        $target
    }
    python -B -m pytest -q -s @probes --tb=short
    # 新增 54B 回归与全套 PA/旧入口
    python -B -m pytest -q tests/test_personal_agent_beta54b_followups.py --tb=short
    $pa = @(Get-ChildItem -Path 'tests/test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    $legacy = @('tests/test_agent.py','tests/test_task_context.py','tests/test_smart_search.py','tests/test_smart_search_eval.py','tests/test_knowledge.py','tests/test_knowledge_atoms.py','tests/test_knowledge_governance.py','tests/test_mcp.py','tests/test_selection_versions.py','tests/test_api_auth.py','tests/test_v0_8_1_foundation.py')
    python -B -m pytest -q @pa $legacy --tb=short
} finally { Pop-Location }
Push-Location desktop
try { npm.cmd run test -- --silent --reporter=dot; npm.cmd run build } finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

---

## 5. 改动文件

- 后端
  - [followups.py](../../core/shiyuan/personal_agent/followups.py)：待复核状态机/队列/恢复、同义完成条件、幂等条件校验、概览聚合、已读、证据复核、单项重试、v20 兼容。
  - [migrations/__init__.py](../../core/shiyuan/migrations/__init__.py)：`0021_personal_agent_followup_review_queue` 与 `compat_v20_records`。
  - [db.py](../../core/shiyuan/db.py)：`SCHEMA_VERSION = 21`。
  - [router.py](../../core/shiyuan/personal_agent/router.py)：`/followups/suggest`、`/followups/overview`、`/followups/{id}/seen`、`/findings/{id}/retry`、`/findings/{id}/evidence/{index}/verify`。
- 前端
  - 新增 [FollowupEditor.tsx](../../desktop/src/personal-agent/FollowupEditor.tsx)、[FollowupsPanel.tsx](../../desktop/src/personal-agent/FollowupsPanel.tsx)。
  - [ConversationPanel.tsx](../../desktop/src/personal-agent/ConversationPanel.tsx)：侧栏“跟进”入口与未读徽标、缺口“帮我留意”、主区切换、回到原对话定位高亮、删除预览列出跟进。
  - [api.ts](../../desktop/src/personal-agent/api.ts)、[types.ts](../../desktop/src/personal-agent/types.ts)、[workspace.css](../../desktop/src/personal-agent/workspace.css)。
  - 新增 [FollowupsPanel.test.tsx](../../desktop/src/personal-agent/FollowupsPanel.test.tsx)（6 项：卡片/核验/看过/纠错/暂定/迟到响应/分页/开关/编辑器/对话建立与返回）。
- 测试
  - 新增 [test_personal_agent_beta54b_followups.py](../../core/tests/test_personal_agent_beta54b_followups.py)（29 项）。
- 文档与截图
  - 本报告；`docs/assets/personal-agent-beta54b/` 下 15 张截图。

---

## 6. 回退

1. 先保存工作区快照（本轮与 5.3、5.4A 共享未提交文件）。
2. 代码回退：恢复 `followups.py`、`router.py`、`migrations/__init__.py`、`db.py`（Schema 20）以及本轮新增/修改的前端文件与测试、截图。
3. 数据库：已升级到 v21 的隔离库需还原升级前备份或重建 schema（v21 新增待复核/已读列、检查约束与索引，`compat_v20_records` 会把旧候选标记为 `legacy`，不可自动反推）。

---

## 7. 已知问题与试用步骤

已知边界：

- 真实外部大模型未验证；模型未配置/授权受限时，近似与同义材料保持“待核实”，可直接打开已由本地规则交付的直接证据；配置并启用模型后，待复核队列会按每轮最多 4 次调用自动续跑，超时/失败最多 3 次后保留待核实并可单项重试。
- 后台巡检默认间隔 20 秒；索引完成会唤醒立即核对。若资料在索引完成后才被后续操作改变（例如外部直接改库），最迟下一轮巡检生效。
- 对话“帮我留意”依赖对话消息中的具体缺口；模型超时、权限/额度、降级提示等系统文案会被过滤，不出现建立入口。可在“跟进”主区点“新建跟进”手动建立。
- 既有对话首屏消息加载完成前立刻发送消息时，历史加载回包可能覆盖乐观显示的用户气泡（本功能之前已存在，未在本次范围内改动；联调按正常使用等待首屏加载后发送）。

试用步骤：

1. 启动本地核心与桌面端，在 Personal Agent 对话中询问一个当前资料没有依据的问题，展开“缺口与待核对提示”，点具体缺口旁的“帮我留意”。
2. 按需修改“等什么 / 等待对象 / 限定条件”，选择一次性或持续关注与期限，保存；等待模型复核的近似项显示“待核实”。
3. 把新材料放入收件箱或知识库并完成索引；切到侧栏“跟进”查看新发现卡片、查看原文并核对；点“看过”清除未读，“已解决”确认处理，“关联错了”恢复跟进。
4. 在“跟进”顶部可暂停/恢复后台跟进；卡片上可暂停/继续/结束/取消单条跟进，并在删除原对话前看到受影响的跟进数量。

---

## 8. 停止点

已完成 3 项前置修复、5.4B 应用内跟进闭环、15 项补测、前端测试与构建、真实浏览器联调、截图与全量回归。未开始 5.4C（桌面小精灵提示点、例程、打包与发布均未改动）。
