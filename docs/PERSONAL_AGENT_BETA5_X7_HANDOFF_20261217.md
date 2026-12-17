# Personal Agent Beta 5.0 复核与收尾任务 X7

2026 年 12 月 17 日 · 交给反重力 · 仅处理引用一致性，保留 Beta 5.0 的功能范围

## 验收结论

[上轮 X1 至 X6](PERSONAL_AGENT_BETA5_REVIEW_20261217.md) 的原始后端断言保留。独立复跑续接专项 20 项通过，前端 Vitest 9 个文件共 83 项通过。核对了[联调报告](benchmarks/personal_agent_beta5_review_fixes.md)、[模型辅助结果](assets/personal-agent-beta5-fixes/07_live_llm_assisted_resume.png)和[前端撤销建议截图](assets/personal-agent-beta5-fixes/05_x6_after_revocation_blocked.png)。本次未另发外部模型请求，未使用个人资料。

**只剩本次复现的一个关键问题。** 当用户读到“按 E2 的组会意见补充样本排除标准”时，依据栏应包含 E2，且它在交付建议时仍然可用。目前在特定模型回包下，这两个条件都会失效。

## X7 的复现与边界

用隔离 PostgreSQL、原甲乙库语料和受控替身。E1 为已绑定的研究草稿，E2 为这次查到的组会意见。只有 E2 写明小于 30 秒。四组回包的建议正文都引用 E2，仅改变模型返回的 selected_ids 和第二步进行中是否撤出 E2。

| selected_ids | 第二步处理期间撤出 E2 | 修复前结果 | 验收 |
|---|---|---|---|
| E1 | 否 | 建议说按 E2 操作，依据只列 E1 | 失败 |
| E1 | 是 | 结果已移除 E2，仍输出模型建议、E2 编号和小于 30 秒的条件 | 失败 |
| E2 | 否 | 建议与有效依据一致 | 通过 |
| E2 | 是 | 已撤销模型建议并退回本地 | 通过 |

前两组说明同一处依赖遗漏。X4 和在线 L6 验证了请求发出前撤出资料的情况。这里的变化发生在第二次请求已经发出、响应尚未交付时。验收目标是让用户看到的建议与最终可用的资料保持一致。未发现本次测试向外部传送数据，不能从这四组样例推算实际发生率。

## 最小改动建议

1. [resume_model.py](../core/shiyuan/personal_agent/resume_model.py) 的 synthesize_suggestion 目前在所有 valid_ids 中验证可见文本，但 controlled_basis 只依据 selected_ids 构造。将明确引用的有效编号与 selected_ids 合并去重，再生成依据和依赖列表，或对矛盾结果安全降级。保留普通型号和 E99 非法引用的保护。不能只改提示词、只补前端文案或匹配示例中的特定编号。
2. [resume.py](../core/shiyuan/personal_agent/resume.py) 最终复核时，若本轮发给模型的任一片段已经变化或撤出，建议直接丢弃依赖这批输入的模型输出，用当前材料回到本地路径。这样能覆盖模型只写出事实、漏写编号的情形。不要再次计费重试。同步清理旧建议、模型生成的缺口和失去依据的选中标记。保留可用材料与手动操作。
3. 保留 X6 已有预览前重核。最终响应中，建议明确引用的编号应属于 evidence_ids，且 evidence_ids 应全部来自最终有效证据。原 R01 中建议同时提及 E1、E2 而只申报 E2，若采用合并策略，请让测试验证两个实际引用均被记录，并继续断言正常模型路径可用。
4. 不扩大到 Beta 5.1，不新增数据库迁移或新模型调用。修复后保留四组对照，补一例“正文只复述已撤出材料中的事实，未写编号”。无需扩张通用规则题库。

## 复跑与交付

先按[隔离环境说明](PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md) 设置独立的 PostgreSQL 和 SHIYUAN_HOME。保留工作区未提交改动。在仓库根目录执行下列命令，将[测试源码](fixtures/test_personal_agent_resume_x7.py.txt)放到现有样例旁边。

```powershell
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '请先核实隔离测试环境' }
$target = 'core/tests/test_personal_agent_resume_x7.py'
if (-not (Test-Path -LiteralPath $target)) {
    Copy-Item -LiteralPath 'docs/fixtures/test_personal_agent_resume_x7.py.txt' -Destination $target
}
Push-Location core
try {
    python -B -m pytest -q tests/test_personal_agent_resume_x7.py --tb=short
    if ($LASTEXITCODE) { throw 'X7 尚未通过，请检查四组对照' }
    $pa = Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { $_.FullName }
    python -B -m pytest -q @pa tests/test_agent.py tests/test_task_context.py tests/test_smart_search.py tests/test_knowledge.py tests/test_api_auth.py --tb=short
    if ($LASTEXITCODE) { throw '后端回归未通过' }
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    if ($LASTEXITCODE) { throw '前端回归未通过' }
    npm.cmd run build
    if ($LASTEXITCODE) { throw '前端构建未通过' }
} finally { Pop-Location }
```

原修复报告 §3.1 列出的 beta2、beta21、beta3、beta31、beta4 五个测试文件名和当前目录不符。请附更正说明和实际运行命令。上方按文件名枚举的回归范围，在加入 X7 前独立收集到 130 项。收集与实际执行要分别报告。

通过后交付一页前后对照。停在 Beta 5.0，进入个人试用评估。优先观察 3 至 5 个真实中断的任务，分别记录首次打开正确材料的时间、是否需要用户纠错、建议是否真的被采用。试用重点是模型增加的等待时间能否换来更快恢复工作。无需新增自动采集。
