# 拾源 Personal Agent Beta 5.0 独立复核与修复任务书

2026 年 12 月 17 日 · 当前工作区 · 给反重力的接续说明

**验收意见**　保留“接着上次做”的交互方向。进入 Beta 5.1 前，先修复以下六个可复现问题。暂缓用真实私人资料联调外部模型。当前流程仍可用隔离样例体验。

## 1. 复核依据

对照 [原任务书](PERSONAL_AGENT_BETA5_HANDOFF_20261216.md) 和 [首轮报告](benchmarks/personal_agent_beta5_resume.md)。本次在独立 PostgreSQL 运行了 Beta 5.0 专项测试，12 项通过。前端全量 Vitest 共 9 个文件、82 项通过。另加的 5 项后端测试和 1 项前端断言均在修复前失败。它们是定向反例，不用于估计实际使用中的错误率。

X1、X2 使用本地逻辑，X3 至 X5 使用隔离样例和受控模型替身，X6 使用组件测试。没有向真实模型发请求，没有读取个人库。此次未重跑原报告中的全部 122 项后端回归、桌面构建或浏览器联调。原报告保留不改。

## 2. 先修复撤出资料仍参与建议的问题

### X4　第一次请求期间撤出文件，第二次请求仍包含原文

复现时，在第一步模型替身返回前，对“信任研究”已引用的草稿取消入库并提交。第二次模型调用收到“初版设想仅记录了整体信任问卷设计思路……”这段草稿。最终 API 已显示 unavailable。只检查最终响应会漏掉这个问题。测试中信息只到本机替身。

- 定位 [resume.py](../core/shiyuan/personal_agent/resume.py) 的初次 saved_valid 收集、第二步资产授权和最终 review_selection，以及 [resume_model.py](../core/shiyuan/personal_agent/resume_model.py) 的消息组装。模型调用资格检查不能替代对引用当前状态的复核。
- 在每次组装模型输入前，按此次实际需要的材料重核任务版本、范围与引用状态。尤其在第一步返回后，不能沿用运行开始时缓存的摘录。只使用复核结果中身份一致且 current 的正文新建编号表。无效材料不得进入消息正文、文件名列表、缺口描述或建议依据。
- 选择安全降级或只用有效输入重建。若任务变更，终止旧请求。若范围不可用、复核不完整或时间不足，禁止继续发送旧资料。不要在数据库事务里等待模型，保留返回前复核。无法撤回已经发出的请求，测试应以撤出提交之后新构造的请求为准。
- 复测时同时检查替身收到的每次请求、最终响应和页面。对正常任务仍须验证模型辅助路径可用，不能以一律禁用模型通过。

### X6　预览被拦截，已撤出材料仍在“接下来做什么”中

复用 [ResumePanel.test.tsx](../desktop/src/personal-agent/ResumePanel.test.tsx) 中“仅浏览手动任务……”场景。在“已撤出或不可用”断言后补上以下检查，本次实测失败。

```tsx
expect(screen.queryByText(/优先核对本次新找到的同库材料/)).toBeNull();
```

[ResumePanel.tsx](../desktop/src/personal-agent/ResumePanel.tsx) 的 handleVerifiedPreview 移除了失效卡片，原建议仍指向《组会意见.md》。需同步撤销依赖此引用的建议和依据文字，或统一暂停该结果的建议并给出重新整理入口。任务版本改变、范围失效、复核失败时也要处理不再可信的结果，保留用户输入和原工作区草稿。回归断言请同时检查旧依据编号不再被推荐、正常材料依然可预览。

## 3. 纠正错选任务和误推荐

| 编号 | 实测结果 | 修复目标 |
|---|---|---|
| X1 | 问“城西医院挂号上次做到哪了？”却直接返回“城西租房进度”，状态为 ready | 调整 _match_tasks。单个公共地名或低覆盖的两字重合不足以自动恢复任务。低置信时先问用户，不能直接展示错误进度或开始模型调用。保留唯一明确目标直达 |
| X2 | 6 项读书会任务翻到第二页，总数从 6 变 11。第 2 期重复，混入租房和项目复核 | 移除 candidate_offset 大于零时直接切全量列表的路径。先执行相同范围、匹配、排序和筛选，再分页。数据静止时两页恰好覆盖原 6 项，顺序稳定，无遗漏和重复 |
| X3 | 仅有 E1、E2，模型 selected_ids 填 E1，但 action 和 basis 写 E99，前端照常收到 E99 | 统一校验可见建议、依据、缺口与实际引用。建议优先让程序按受控编号生成出处。未知编号必须拒绝或回到本地建议。正常编号和真实文档中的普通型号需有正例 |
| X5 | 询问“信任研究”，模型第一步提出“城西租房”，程序查到租房文件后停止。第二步模型输出被拒，本地仍优先推荐租房材料 | 将模型提出的查询与目标、下一步及用户问题做相关性核对；为明确的本地下一步保留检索机会。出现新文件不等于满足检索目标。拒绝无关材料进入第二步和本地建议，正例仍应找到《组会意见.md》 |

对应代码见 [任务匹配与检索](../core/shiyuan/personal_agent/resume.py)、[模型查询与建议校验](../core/shiyuan/personal_agent/resume_model.py)。不要针对示例中的“城西”“读书会”“租房”或固定编号加特判。X3 与 X5 检查系统面对错误模型输出时的处理，不说明真实模型出错概率。

## 4. 复跑方法和交付

1. 使用包含 Beta 5.0 未提交文件的当前工作区。保留用户改动，先检查 git status。按照 [隔离数据库说明](PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md) 建临时 PostgreSQL，设置独立 SHIYUAN_HOME、SHIYUAN_DATABASE_URL 和测试 schema，禁用目录监视。禁止对个人实例跑测试。
2. 将 [X1 至 X5 测试源码](fixtures/test_personal_agent_resume_review.py.txt) 放到 core/tests 下，作为独立测试模块。复用相邻 test_personal_agent_resume.py 的样例。X6 在现有前端测试中补充。先记录失败，再修复。以下命令从项目根目录执行，示例只在测试文件不存在时初始化。

```powershell
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先确认隔离测试环境' }
$target = 'core/tests/test_personal_agent_resume_review.py'
if (-not (Test-Path -LiteralPath $target)) {
    Copy-Item -LiteralPath 'docs/fixtures/test_personal_agent_resume_review.py.txt' -Destination $target
}
Push-Location core
try {
    python -B -m pytest -q tests/test_personal_agent_resume_review.py tests/test_personal_agent_resume.py --tb=short
    $backend = $LASTEXITCODE
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- src/personal-agent/ResumePanel.test.tsx --reporter=dot
    $frontend = $LASTEXITCODE
} finally { Pop-Location }
if ($backend -or $frontend) { throw '续接回归仍有失败' }
```

3. 检查 X1 至 X5 的断言确实执行，确认原本失败的原因消除。为 X5 补“仍能找到正确的组会材料”正向断言。为 X2 补无主题普通翻页与名称过滤的正例。X6 用前端测试及浏览器各复核一次。
4. 按原任务书第 6 节完成回归和构建。提交前说明修改文件、复现前后差异、失败项与真实服务验证范围。不要把模拟回包当作真实 API 实测。修复报告另写到 docs/benchmarks/personal_agent_beta5_review_fixes.md。保留现有界面与响应兼容性，暂不打包、不发布、不扩展新能力。
