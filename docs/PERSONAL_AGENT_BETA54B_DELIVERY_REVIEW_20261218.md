# 拾源 Beta 5.4B 试用前评审与交接

2026 年 12 月 18 日 · 当前工作区 Schema v21 · 建议先做应用内试用

**评审判断**　对话建立、后台找资料、查看原文、回原对话这条路径已具备内部试用条件。正式接入小精灵前，先解决一项可能让结果消失的问题，并统一跟进页的状态和未读提示。

> 请在当前工作区保留已有改动，以本文件为本轮范围。先复现下面三项，再完成一次性跟进的原文重绑、失效提示和未读修复。用真实浏览器复测报价更新、撤出和跨页计数，交付修复对照、截图及简短试用记录表。使用独立临时库及合成材料。完成后停在 5.4B 应用内试用版本，5.4C、桌面提醒和发布另行安排。

## 1. 独立复核结果

- 本地复跑 [5.4B 后端专项](../core/tests/test_personal_agent_beta54b_followups.py) 中的 12 项，全部通过，50.57 秒。覆盖前置修复、概览、未读、持续关注重绑、反馈、分页、原文核验及创建条件。前端 [FollowupsPanel.test.tsx](../desktop/src/personal-agent/FollowupsPanel.test.tsx) 6 项通过。
- 新增[三个交付场景](fixtures/test_personal_agent_beta54b_delivery.py.txt)，在隔离 PostgreSQL 18.7 上均复现下列现象，耗时 14.28 秒。断言表达本次评审建议的产品行为。
- 原交付报告记录了 298 项后端回归、100 项前端回归及浏览器联调。此次独立复核使用其截图核对界面，另跑上述专项。模型联网效果仍待单独实测。[原报告](benchmarks/personal_agent_beta54b_in_app.md)

| 优先级 | 用户路径与实测 | 修复标准 |
|---|---|---|
| 高 | 一次性跟进找到 30 秒规则，用户尚未打开。原文件末尾补一句“会议室改至二楼”，重建索引后主卡消失、未读变为 0 | 同一资产、同一语境、相同规则唯一定位时，原发现重绑到新版，仍可打开并高亮 30 秒，保留 1 个未读目标 |
| 中 | 唯一原件被撤出，卡片标“原依据已失效”，结束说明还说“已找到满足条件的依据，跟进自动结束” | 说明当前原件已不可用，移除成功文案和旧摘录，展示“重新跟进”或返回原对话入口 |
| 中 | 先收到过期 3 万元报价，再收到有效 4 万元报价。点有效报价的“已解决”后，旧报价仍让该目标带着 1 条未读 | 一次性事项明确解决时，一并清除该目标下已被新结果取代的历史未读。旧材料仍可展开。持续关注的新进展仍能产生新未读 |

### 后端修改位置

查看 [followups.py](../core/shiyuan/personal_agent/followups.py) 的 `_rebind_finding`、`_handle_existing_review`、`_refresh_finding`、`feedback_finding`、`_build_followup_card` 和 `list_followups_overview`。

1. 一次性事项找到依据后停止查找新材料符合预期。给已交付的发现保留引用核验能力，优先复用持续关注的精确重绑逻辑。只处理因 `evidence_found` 自动结束的旧引用。处理“先开列表再跑后台”和“先跑后台再开列表”两种顺序。保留发现 ID 和看过状态，重复检查不新增卡、不重复调用模型。不要重新开启已结束事项的全库搜索。
2. 原件实质修改、撤出、项目或轮次改变、相同段落无法唯一定位时转为失效，禁止用相似句代替原文。一次性事项的历史结束原因与当前可用状态分别处理。旧依据失效时，界面明确说明“此前找到的原文已变化，需重新核对”。
3. 区分一项跟进和多份来源。页头与侧栏建议统一按未读目标数 `counts.new` 显示“有更新的跟进”，保留 `unread_total` 作为来源条数。看过仅清未读。已解决同时处理当前一次性事项的历史未读。关联错了沿用既有恢复逻辑。验收时补充多个目标、同一目标多份材料、持续关注及已读后新材料到达。

## 2. 截图中需要修正的反馈

[报价验收截图](assets/personal-agent-beta54b/07-valid-quote-single-card.png) 同时显示“仍缺有效依据”和“已找到”，侧栏为 2 条、页头为 3 条。单张截图只能证明当时显示不一致。代码中侧栏在聊天页轮询，跟进主区自行刷新，保存时的提示文本会留在页面中。

- 在 [FollowupsPanel](../desktop/src/personal-agent/FollowupsPanel.tsx) 成功获取概览时，将同一份计数传给 [ConversationPanel](../desktop/src/personal-agent/ConversationPanel.tsx)。防止迟到的旧响应覆盖新数字。保留分页位置，核验首页、第二页和回到窗口时的计数。
- [FollowupEditor](../desktop/src/personal-agent/FollowupEditor.tsx) 保存提示使用短暂的操作回执，例如“已建立跟进”。需要展示当前结论时，按跟进 ID 使用最新概览。原对话中同样清除过时摘要。出卡、撤出、纠错和改版都需要刷新。
- 报价卡建议只在主区写一次“有效报价 4 万元，有效至 2027 年 1 月 16 日”，原文卡保留精确证据。历史报价的过期提示只描述该份材料。普通状态优先展示一个主要操作“查看原文”。
- [建立跟进截图](assets/personal-agent-beta54b/01-conversation-gap-followup-editor.png) 初始可视区域只露出部分保存按钮。打开编辑区后自动滚动到可保存的位置，让保存和取消完整可见，保持原对话底部输入框稳定。

## 3. 复跑和试用

在仓库根目录执行，提前设置独立 PostgreSQL 和临时应用目录。

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) {
    throw '请先配置隔离测试库和独立应用目录'
}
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

修复后用两项同时进行的跟进做浏览器联调。保持跟进页打开，等待后台自行发现有效报价，验证旧提示消失、徽标同步。点已解决后仅另一项保持未读。原件改版与撤出分别截图，记录原文定位和控制台结果。

建议之后用 3–5 个跨天任务试用一周，逐条记录“是否发现、是否有用、是否值得立即打扰、原文能否打开、是否误结束”。人工记下本应发现却遗漏的事件。先用这些记录确定哪些发现值得出现在桌面小精灵上。
