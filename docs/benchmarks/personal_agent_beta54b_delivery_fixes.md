# Personal Agent Beta 5.4B 试用前评审修复验收

2026 年 12 月 18 日 · 工作区 Schema v21 · 依据 [Beta 5.4B 试用前评审与交接](../PERSONAL_AGENT_BETA54B_DELIVERY_REVIEW_20261218.md)

本轮完成 3 项交付问题修复与跟进页体验修正，使用隔离 PostgreSQL、合成资料与真实浏览器复测。完成后停在 5.4B 应用内试用版本；未进入 5.4C，未打包、未发布。

---

## 1. 三项问题复现与修复对照

测试环境：隔离临时 PostgreSQL 18.7 + 独立 `SHIYUAN_HOME` + `SHIYUAN_WATCH=0`；每个用例独立 schema。

| 用例 | 修复前基线 | 修复后 |
|---|---|---|
| `test_resolving_valid_quote_clears_old_unread` | 点有效报价“已解决”后 `unread_count == 1`：旧报价仍让目标保持 1 条未读 | `overview 0 0 已解决 你已标记为已解决。 0 True`：一次性目标明确解决时一并清除被取代的历史未读，旧材料仍在“其他来源”可展开 |
| `test_withdrawn_only_source_is_not_presented_as_found` | `status_label=原依据已失效`，但 `stopped_reason_label` 仍为“已找到满足条件的依据，跟进自动结束。” | `原依据已失效` + `此前找到的原文已变化，需重新核对。`，无摘要/摘录/成功文案，提供“重新跟进”与返回原对话入口 |
| `test_once_after_unrelated_edit_before_open` | 原文件末尾补无关内容并重建索引后 `primary=None`、未读变为 0 | `overview 1 1 已找到 … 1 True`：同一资产同一语境同一规则唯一重绑，保留发现 ID 与看过状态，仍可打开并高亮 30 秒原文，保留 1 个未读目标 |

独立探针结果：

```text
修复前：3 failed, 1 warning in 16.12s
修复后：3 passed, 1 warning in 14.73s
```

### 1.1 后端修复位置与行为

- [followups.py](../../core/shiyuan/personal_agent/followups.py)
  - `_rebind_finding`：多条证据按片段摘要（含标题语境）逐一唯一匹配（匹配数必须为 1），重绑时恢复摘要、未决项与阻塞条件；保留 `finding_id`、`seen_at` 与复核记录，不重复调用模型。
  - 新增 `_reconcile_once_findings` / `_attempt_once_rebind` / `_current_version_for_asset` / `_once_required_hashes` / `_clause_occurrence_count` / `_mark_once_evidence_lost`：每轮 `run_once` 只处理 `status=resolved AND stopped_reason=evidence_found` 的已交付发现；按同一资产当前确认版本精确重绑，**不重新开启已结束事项的全库搜索**。
  - 两种顺序均收敛：先跑后台再开列表直接更新；先开列表（`_refresh_finding` 先标 `version_superseded` 并清空证据）再跑后台，从 `depends_json.selected_hashes` 在新版中精确找回并恢复。
  - 失效边界：原件实质修改（如 30 秒改 45 秒）、轮次/标题语境改变、同一句在版本中出现多次（按源字符偏移近似去重重叠分片后统计次数 > 1）、原件撤出或缺失，均转为失效，不以相似句替代原文；旧历史 `stopped_reason` 保留 `evidence_found`，当前可用状态单独投影。
  - `_build_followup_card`：`evidence_lost` 时展示“原依据已失效”与“此前找到的原文已变化，需重新核对。”，不再展示成功结束文案；返回 `can_reopen`。
  - `feedback_finding`：一次性事项点“已解决”时，将同一目标下所有 `ready/resolved` 发现标记已读，清除被新结果取代的历史未读；持续关注保持原有按条进展语义，新材料仍产生新未读。
  - `_check_version` / `_local_summary`：非阻塞提示（如有效报价的有效期）保留在 `pending` 明细，不再重复拼进主摘要；`depends_json` 记录 `pending_items / blockers` 供重绑恢复。
  - `list_followups_overview`：新增可选 `followup_id` 过滤（计数保持全局口径），供原对话内提示按跟进 ID 取最新概览。
- [router.py](../../core/shiyuan/personal_agent/router.py)：`/followups/overview` 支持 `followup_id` 查询参数。

### 1.2 前端修复（[FollowupsPanel.tsx](../../desktop/src/personal-agent/FollowupsPanel.tsx)、[ConversationPanel.tsx](../../desktop/src/personal-agent/ConversationPanel.tsx)、[FollowupEditor.tsx](../../desktop/src/personal-agent/FollowupEditor.tsx)、[api.ts](../../desktop/src/personal-agent/api.ts)、[types.ts](../../desktop/src/personal-agent/types.ts)）

- **计数统一与同步**：跟进主区采用 `counts.new`（未读目标数）显示“N 条有更新的跟进”，侧栏徽标统一同口径；`unread_total` 保留为来源条数（tooltip）。`FollowupsPanel` 每次成功获取概览后通过 `onCounts(counts, checked_at)` 同步父级；`ConversationPanel` 用请求序号与 `checked_at` 双重守卫，迟到的旧响应不会覆盖新数字。
- **分页保留**：长列表翻到第二页后，回到窗口/聚焦/轮询只发 `limit=1` 的计数刷新并保留已加载页与滚动位置；未分页时正常刷新列表与计数。
- **短暂回执与最新结论**：保存提示改为 3 秒短暂操作回执“已建立跟进”，领奖/操作提示（看过、纠错、暂停等）同样短暂展示，不再把旧摘要长期留在页面；跟进主区刷新概览展示当前结论。原对话内提示使用短暂回执“已建立跟进”，当前结论按 `followup_id` 读取最新概览，进入/聚焦/页面可见/外部变更/轮询时更新；出卡、撤出、纠错、改版后旧摘要会被替换或清除。
- **卡片精简**：主区只写一次简洁陈述（如“工作站采购报价金额 4 万元，有效至 2027 年 1 月 17 日”），原文卡保留精确原文片段与页码/标题；非阻塞的有效期提示不再作为重复行显示；历史报价的过期提示仅出现在其所属的折叠材料中。普通状态将“查看原文”突出为主要操作按钮（primary）。
- **原依据失效**：卡片显示“原依据已失效 / 此前找到的原文已变化，需重新核对。”，移除旧摘录与成功文案；提供“重新跟进”（新幂等键新建跟进，不重新激活已结束旧记录）与返回原对话入口。
- **编辑区可见性**：原对话打开“帮我留意”编辑区后自动滚动到可保存位置（建议条件出现/错误提示出现时再次校准），保存与取消按钮完整可见，底部固定输入框保持在滚动区外稳定不动。
- 样式：[workspace.css](../../desktop/src/personal-agent/workspace.css) 追加小回执样式与主要操作按钮样式。

---

## 2. 真实浏览器联调

环境：隔离 PostgreSQL（随机 schema）+ 隔离 `SHIYUAN_HOME` + `SHIYUAN_WATCH=0` + `SHIYUAN_API_AUTH=1`；真实 Uvicorn（8737）+ Vite（1420）+ 系统 Chrome 无头模式；合成资料含甲库、乙库、收件箱暂存与独立授权文件夹。未配置外部模型。

全部步骤一次通过，控制台 `pageerror / console error / 非预期 HTTP 4xx` 为 `[]`。截图 11 张保存于 [docs/assets/personal-agent-beta54b-review/](../assets/personal-agent-beta54b-review/)。

| 验收路径 | 实测结果 | 截图 |
|---|---|---|
| 编辑区保存按钮完整可见、保留底部固定输入框 | 打开“帮我留意”并出现自动建议后，保存/取消按钮完整落在消息滚动区内，输入框仍在视口底部稳定可见 | [01](../assets/personal-agent-beta54b-review/01-editor-save-visible.png) |
| 两项同时进行 + 保持跟进页打开等待后台自行发现有效报价 | 星桥第一轮跟进与工作站采购跟进并存，页头/侧栏均为 `2 条有更新的跟进`（来源未读 2）；保持跟进页打开，不调用手动复跑接口，选入有效报价后后台自行更新为“已找到”，旧“仍缺有效依据/还缺什么”与过期提示消失，短暂回执不残留，页头/侧栏计数与接口 `counts.new` 一致 | [02](../assets/personal-agent-beta54b-review/02-two-targets-synced-counts.png)、[03](../assets/personal-agent-beta54b-review/03-valid-quote-updated.png) |
| 点“已解决”后仅另一项保持未读 | 有效报价卡标记“已解决”，其历史旧报价不再计入未读；`counts.new=1`、`unread_total=1`，页头/侧栏均显示 `1 条有更新的跟进`，仅星桥卡保留“新发现” | [04](../assets/personal-agent-beta54b-review/04-resolved-only-other-unread.png) |
| 一次性跟进原文重绑（后台先跑/先开列表均覆盖） | 先记录 30 秒原文定位；在目录末尾补“会议室改至二楼”并重建索引后后台自动重绑：`finding_id` 不变、仍为“已找到”、保留 1 个未读目标、查看原文仍高亮 30 秒 | [05](../assets/personal-agent-beta54b-review/05-original-positioning.png)、[06](../assets/personal-agent-beta54b-review/06-once-rebind-after-edit.png)、[07](../assets/personal-agent-beta54b-review/07-rebind-preview-position.png) |
| 原件实质改版（31 秒 → 45 秒） | 改版前原文定位 31 秒；改版后旧卡变为“原依据已失效 / 此前找到的原文已变化，需重新核对。”，移除 31 秒摘录与成功文案，仅显示“重新跟进”；点击后新建跟进找到 45 秒新版，旧结束记录保持失效不复燃 | [08](../assets/personal-agent-beta54b-review/08-material-changed-invalidated.png)、[09](../assets/personal-agent-beta54b-review/09-reopened-followup.png) |
| 唯一原件撤出 | 撤出前原文定位 44 秒；撤出后旧卡“原依据已失效”，无 44 秒摘录、无“已找到满足条件”文案，展示“重新跟进”入口 | [10](../assets/personal-agent-beta54b-review/10-withdrawn-invalidated.png) |
| 跨页计数与回到窗口 | 列表滚动加载第二页（10 → 15 张卡），回到窗口触发焦点后只刷新计数：页头/侧栏数字不变且一致、第二页目标仍在、卡片数量保持 15，不重置分页 | [11](../assets/personal-agent-beta54b-review/11-cross-page-count-sync.png) |

原文定位记录：

- `重绑资料.md`：重绑前定位“作答时间不足 30 秒的样本排除”；补无关内容并重建索引后重绑至新版本，定位仍为 30 秒，发现 ID 与未读状态保持。
- `改版资料.md`：改版前定位“作答时间不足 31 秒的样本排除”；实质改为 45 秒后旧依据判定失效且不展示摘录。
- `撤出资料.md`：撤出前定位“作答时间不足 44 秒的样本排除”；撤出后旧依据判定失效且不展示摘录。

---

## 3. 回归与构建

| 检查 | 结果 |
|---|---|
| 3 项交付补测（修复前基线） | **3 failed / 16.12s** |
| 3 项交付补测（修复后） | **3 passed / 14.73s** |
| 5.4A/5.4B 后端专项（含新增交付评审用例） | **80 passed / 290.30s**（`test_personal_agent_beta54a_followups.py` 44 + `test_personal_agent_beta54b_followups.py` 36） |
| 新增交付评审后端用例（7 项） | 先开列表再重绑；后台先跑保留单未读；实质修改失效不重开全库搜索；重复句与轮次改变不重绑；持续关注新进展仍产生新未读；概览 `followup_id` 过滤与目标/来源计数；均已合入专项 |
| 全量后端回归（PA 18 文件 + 旧入口 11 文件） | 见第 4 节最终结果 |
| 桌面端 Vitest | **Test Files 12 passed (12) / Tests 104 passed (104)**，48.91s（含 `FollowupsPanel.test.tsx` 10 项） |
| 桌面端生产构建 | `tsc --noEmit && vite build` → **`✓ built in 1.78s`**，退出码 0 |
| 真实浏览器联调 | 全部路径通过，11 张截图，控制台错误 0 |
| `git -c core.safecrlf=false diff --check` | 退出码 0 |
| 真实外部大模型 | **未验证**（无获授权配置；沿用既有边界） |

### 3.1 复跑命令

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先配置隔离测试库和独立应用目录' }
Push-Location core
try {
    $env:SHIYUAN_WATCH = '0'
    $review = Join-Path $env:TEMP ('pa54-review-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $review | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $review
    Copy-Item -LiteralPath tests/test_personal_agent_beta54a_followups.py -Destination $review
    $probe = Join-Path $review 'test_personal_agent_beta54b_delivery.py'
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta54b_delivery.py.txt -Destination $probe
    python -B -m pytest -q -s $probe --tb=short
    if ($LASTEXITCODE -ne 0) { throw '试用前补测未通过' }
    python -B -m pytest -q tests/test_personal_agent_beta54b_followups.py --tb=short
    if ($LASTEXITCODE -ne 0) { throw '后端专项未通过' }
} finally {
    Pop-Location
}
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    if ($LASTEXITCODE -ne 0) { throw '前端回归未通过' }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw '构建失败' }
} finally {
    Pop-Location
}
```

---

## 4. 全量回归结果

- 范围：全部 `core/tests/test_personal_agent*.py`（18 文件）+ 旧入口 11 文件（agent、task_context、smart_search、smart_search_eval、knowledge、knowledge_atoms、knowledge_governance、mcp、selection_versions、api_auth、v0_8_1_foundation）。
- 结果：**收集 306 项 → `306 passed, 0 failed, 0 skipped`，1404.67s (23:24)**，`RUN_EXIT=0`。
- 说明：与上一轮全量基线 298 项相比，新增 8 项（`test_personal_agent_beta54b_followups.py` 由 28 项增至 36 项：补充 v20→v21 失败回滚 1 项与本次交付评审 7 项），其余全部保持通过。

---

## 5. 改动文件

- 后端：[followups.py](../../core/shiyuan/personal_agent/followups.py)（一次性重绑、失效投影、一次性解决清理历史未读、主摘要去重、概览过滤）、[router.py](../../core/shiyuan/personal_agent/router.py)（`followup_id` 查询参数）。
- 前端：[FollowupsPanel.tsx](../../desktop/src/personal-agent/FollowupsPanel.tsx)、[ConversationPanel.tsx](../../desktop/src/personal-agent/ConversationPanel.tsx)、[FollowupEditor.tsx](../../desktop/src/personal-agent/FollowupEditor.tsx)、[api.ts](../../desktop/src/personal-agent/api.ts)、[types.ts](../../desktop/src/personal-agent/types.ts)、[workspace.css](../../desktop/src/personal-agent/workspace.css)。
- 测试：[test_personal_agent_beta54b_followups.py](../../core/tests/test_personal_agent_beta54b_followups.py)（+7 项交付评审回归）、[FollowupsPanel.test.tsx](../../desktop/src/personal-agent/FollowupsPanel.test.tsx)（+4 项计数/卡片/失效/迟到响应）。
- 截图：`docs/assets/personal-agent-beta54b-review/`（11 张）。

---

## 6. 试用记录表（建议 3–5 个跨天任务试用一周）

| 日期 | 试用任务（跟进目标） | 是否发现 | 是否有用 | 是否值得立即打扰 | 原文能否打开 | 是否误结束 | 本应发现却遗漏的事件 / 备注 |
|---|---|---|---|---|---|---|---|
|  |  | 是 / 否 | 高 / 中 / 低 | 是 / 否 | 是 / 否 / 位置偏差 | 是 / 否 |  |
|  |  |  |  |  |  |  |  |
|  |  |  |  |  |  |  |  |
|  |  |  |  |  |  |  |  |
|  |  |  |  |  |  |  |  |

观察重点：先用这些记录判断哪些发现值得出现在桌面小精灵上；记录原文定位与控制台/后台错误；遇到漏检时记录原始资料、用户提问与当时时间。

---

## 7. 停止点与回退

- 已完成 3 项交付问题修复、跟进页计数/回执/卡片/失效/重绑体验修正、真实浏览器联调、专项与全量回归、截图与报告。未进入 5.4C，未打包、未发布。
- 回退：恢复本轮修改的 `followups.py`、`router.py` 与前端文件、测试、截图即可；Schema 仍为 v21，无新增迁移，数据库无需回退。
