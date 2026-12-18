# Personal Agent 5.4A 复评与下一轮交接

2026 年 12 月 17 日 · 本地 Schema v19 工作区 · 供反重力执行

**建议先让一次性跟进正确结束，再接 5.4B 的提醒界面。** 原 7 项补测独立复跑全部通过，用时 35.99 秒。下列新增 5 个场景在隔离 PostgreSQL 18.7 中运行 23.14 秒，当前均未达到表中的预期。前四项是产品行为验收建议，第五项量化模型审计已知的召回局限。模型使用替身，原报告的 266 项后端和 94 项前端结果沿用交付方记录。

## 给执行 Agent 的指令

> 先读取[本轮修复报告](benchmarks/personal_agent_beta54a_fixes.md)、[模型审计](architecture/PERSONAL_AGENT_MODEL_AUDIT.md)及[随附补测](fixtures/test_personal_agent_beta54a_completion.py.txt)。先跑基线，按第一节修复跟进结束条件和引用更新，随后按第二节做最小的语义召回验证。保留已有通过用例的业务保护。用独立临时库、合成文本和模型替身验证，交付本地修复与实测报告。此轮范围限 5.4A 及其测试，版本发布和桌面提醒另行安排。

## 1. 先让跟进真正完成

| 用例 | 实测 | 预期 |
|---|---|---|
| `expired_then_valid_quote` | 需要有效报价，收到已过期的 3 万元报价就结束。后来有效的 4 万元报价被漏掉 | 可展示过期提醒，继续等待。有效报价到位后才结束 |
| `unmarked_then_confirmed_round` | 明确要求第一轮，未标轮次的 30 秒简报结束跟进。第一轮正式稿的 50 秒被漏掉 | 第一份可提示待核实，第二份满足要求后交付 |
| `wrong_link_then_correct` | 用户点“关联错了”，卡片消失，原跟进仍为 `resolved/evidence_found`。此后正确材料没有出现 | 自动结束的唯一依据被否定后，恢复原跟进，抑制错误关联，再次发现有效材料 |
| `continuous_rebind_after_unrelated_edit` | 持续跟进中，仅在原件末尾补会议地点。规则原句未变，旧引用失效后可用结果从 1 变成 0 | 同一发现挂到新版的有效原文，仍可点击。重复提醒 0 次，重复模型调用 0 次 |

在 [followups.py](../core/shiyuan/personal_agent/followups.py) 中检查以下路径。

1. `judge_clause`、`_check_version`、`_process_versions` 当前用 `ready` 同时判断“有材料值得看”和“一次性跟进完成”。增加结构化的完成判断及阻塞原因。过期、用户要求的轮次缺失、关键条件待核对时仍可展示带条件的发现，保持跟进有效。同批存在较早的过期材料和较新的有效材料时，应继续核对。避免仅凭 `pending` 非空阻断，因为有效期说明也会写入这个字段。
2. `feedback_finding` 收到 `wrong_link` 后，只对因这条发现自动结束、仍在期限内、范围和依赖仍有效、没有其他合格依据的跟进恢复检查。用户已解决、已取消、已到期或已删除的任务保持终态。重复反馈幂等。覆盖新材料在纠错之前已经入库的情况。
3. `_review_key` 目前按片段文本去重，`_claim_review` 拒绝已处理的相同输入。分开维护“复核过这段内容”和“这条发现应指向哪个有效版本”。同一资产、规则、范围、标题语境均一致时，用新版精确引用重验并刷新。轮次、标题、否定或限制条件改变时重新判断。撤出后再选择仍遵守旧用例的禁止重推语义。用户明确否定的关联保留抑制。
4. 兼容现有 v19 记录。对旧的自动结束记录，先核对原因和反馈。用户主动结束的记录不能重新激活。无法判断意图的旧记录留待核实。原有跟进的即时查询和后台查询应共用结束判断。

## 2. 让语义候选有机会到达模型

`synonyms_reach_review` 等待“样本排除标准”，原文为“剔除作答时长低于 30 秒的受试者”。模型替身已配置为接受首个候选。实际调用 0 次，结果 0 条，静默原因含 `qualifier_missing:样本,排除`。这说明问题发生在模型复核之前。

- 先构建 30–50 个标注样例，包含星桥、租房、采购和未参与调参的新主题。覆盖同义改写、条件反转、错误对象、缺失限定、过期材料和明确未定。留出整组主题用于最终复测。
- 保留现有高精度路径。对主体明确、关键限定只有措辞差异的近似片段，增加有界候选召回。优先复用现有检索能力。显式范围、撤出状态、项目和轮次冲突始终硬拦截。不要只为样例重复增加同义词分支。
- 仅对有必要判断的近似候选使用已授权模型，返回可核验编号和未决条件。模型无结果、超时或不可用时，未经证实的近似材料保持候选状态。模型预算独立于每轮扫描的跟进数。保留去重、脱敏和用量记录。
- 在相同样例上对比原流程和新流程，报告正确材料进入候选的比例、正确发现数、误提醒数、提前结束数、每条有效发现的模型调用量。替身只能验证链路。真实模型表现单列。

## 3. 模型审计的两处校正

- [设置页](../desktop/src/views/SettingsView.tsx) 和 [AnswerSettingsPayload](../core/shiyuan/api.py) 当前均未提供 `reasoning_effort` 与 `max_tokens` 的编辑入口。[请求构造](../core/shiyuan/knowledge.py) 用显式参数覆盖配置。拦截本地请求构造实测，配置 300 时分别传入 800、640、空值，生成的字段依次为 800、640、300。先明确配置是默认值还是硬上限，再决定是否补 UI 与厂商适配。
- [intelligence.extract_candidates](../core/shiyuan/intelligence.py) 内确实缺独立的预算、记账和脱敏处理。本轮静态检索在 core 下只定位到测试直接调用。上线该入口前补齐保护。当前优先验证真实使用的跟进召回路径。

## 4. 复跑与停止条件

从仓库根目录运行。使用专用临时 PostgreSQL 和独立应用目录。

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) {
    throw '请先配置隔离测试库和独立应用目录'
}
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    $review = Join-Path $env:TEMP ('pa54-review-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $review | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $review
    Copy-Item -LiteralPath tests/test_personal_agent_beta54a_followups.py -Destination $review
    $probe = Join-Path $review 'test_personal_agent_beta54a_completion.py'
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta54a_completion.py.txt -Destination $probe
    python -B -m pytest -q -s $probe --tb=short
    if ($LASTEXITCODE -ne 0) { throw '补测尚有失败，见上方断言' }
} finally {
    Pop-Location
}
```

独立复跑原 7 项和新增 5 项，再跑本轮涉及的既有回归。附上已解决、暂停、撤回、过期、关联错误五类状态的对照。建议完成第一节后启动 5.4B 应用内列表联调，桌面主动提示等语义误提醒评估通过后开启。
