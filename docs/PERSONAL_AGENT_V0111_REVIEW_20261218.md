# 拾源 v0.11.1 复审与修复交接

本轮只做 v0.11.1 修复与验收。沿用[原交接书](PERSONAL_AGENT_V0111_HANDOFF_20261218.md)及[首轮报告](benchmarks/personal_agent_v0111_understanding.md)。保留现有工作区和全部有效保护。用户发问后主动理解，简单查找保持简洁，继续保留明确委托的跟进。暂停自主开聊。完成报告后停止，不改版本号、不打包、不发布、不推送。

## 1. 已复现的基线

本次独立复测仅用合成输入和本地替身。未接真实模型或个人库。原[引用附件](fixtures/test_personal_agent_v0111_grounding.py.txt) 10/10 通过。[新增复审附件](fixtures/test_personal_agent_v0111_review.py.txt) 9 失败、2 通过。合计 21 项，12 通过、9 失败。失败场景用于查漏，比例不能用作产品错误率。正向对照为正确阈值和有效的研究设计限制提示。

在仓库根目录开独立 PowerShell 会话操作。先运行原样附件，再改代码。两个附件只覆盖纯函数和截断的传输层。当前脚本中 `requests.post` 已被替身拦截，若换传输实现，提前封住所有真实外连，测试配置只使用伪值。保留原始附件，正式回归放在 core/tests。重构导致内部签名变化时保留同等行为断言，禁止删除失败用例、用新增拒答或特判题干代替修复。

```powershell
$ErrorActionPreference='Stop'
$work=Join-Path ([System.IO.Path]::GetTempPath()) ('sl-v111-audit-'+[guid]::NewGuid().ToString('N'))
New-Item -Path $work -ItemType Directory | Out-Null
$env:SHIYUAN_HOME=Join-Path $work 'home'
$env:SHIYUAN_WATCH='0'
$env:PYTHONUTF8='1'
$env:SHIYUAN_DATABASE_URL='postgresql://invalid@127.0.0.1:1/no_database'
Write-Output $work
$paths=foreach ($name in @('grounding','review')) {
    $file="test_personal_agent_v0111_$name.py"
    $dest=Join-Path $work $file
    Copy-Item -LiteralPath "docs/fixtures/$file.txt" -Destination $dest
    $dest
}
Push-Location core
try {
    python -B -m pytest -q -p no:cacheprovider --confcutdir=$work --tb=no @paths
} finally {
    Pop-Location
}
```

## 2. P0 先修评测，再谈真实模型成绩

[评测入口](../core/benchmarks/personal_agent_v0111_eval.py) 目前默认只校验题库结构，真实调用分支自行拼六份材料直发模型。以下三项均已通过本地模拟复现。

| 测试 | 现象 | 验收要求 |
|---|---|---|
| no_gold_in_request | 第 102 行把期望文件名和禁止结论写入提示，模拟检查 24/24 请求含答案提示 | 改任意评判标签，实际系统和用户消息必须不变。题目、可见范围、合成资料和记忆作为输入，预期、禁止项、判分条件及留出标签仅供评分 |
| empty_responses | 24 次都返回空 JSON 对象，漏答仍为 0/24。第 183、185 行只加减零 | 空输出按无有效回答计入，或独立计作无效输出并从可评分分母剔除，绝不能展示零漏答的假象。另测超时、非 JSON、空数组、错误引用及正常的有据拒答 |
| mismatched_authorization | 授权模型 A 与独立配置 B 不同，仍尝试向模拟传输发送 24 次 | 模型与明确授权名称不一致时出错退出，传输次数为零。CLI 和实际发送入口均校验。不得回退到个人配置或替换供应商 |

**评测对象必须覆盖拾源。** 用隔离库建两库六份文档、各题需要的独立记忆和必要的追问上下文，走生产对话 API、检索、记忆召回、模型封装、引用校验、SSE 与最终消息。无授权时用现有 `knowledge._request` 替身逐题跑产品路径，保留默认离线校验。独立模型直答如需保留，单列为诊断，不能混作产品结果。K-04 限定甲库时检查乙库内容没有送模。做有无记忆和有无关联材料的同题对照。确保不同题之间不会相互写入记忆或带入历史。

分开统计发起调用、传输成功、可解析、有效回答、正确拒答、错误拒答和核验降级。按题记录最终可见回答、实际证据定位、使用的记忆、首次失败、请求次数、耗时和人工核对栏。证据命中看实际引用绑定，能否支撑结论需核对内容。禁止用模型自行列出的文件名等同于事实正确。主观项标为待人工评判。8 道留出题与开发题分开报告。已经看过并据此改规则的题标为回归题，另留新题。未授权真实模型继续标为未验证。

## 3. P0 保障回答条件和记忆范围

[grounding.py](../core/shiyuan/personal_agent/grounding.py) 有四项实测错误。所有例子还要通过一轮模拟模型输出的生产对话测试，检查最终可见文本、历史、重放与后续上下文。

| 输入事实 | 实际放行的错误 | 修复方向 |
|---|---|---|
| 不足 30 秒排除 | 超过 30 秒排除 | 将比较符、边界是否包含、数值、单位和动作绑定到同一条件，补含等号和自然语言改写的正反例 |
| 尚未确认是否纳入 | 导师已批准增加 | 区分提议、未定、确认、否决。缺证时只展示原文与待确认状态 |
| 尚未确认是否纳入 | 建议按这个要求执行，导师已确认 | 逐个核验建议中的事实前提，不能整句因“建议”跳过。保留真正的问题和建议语气 |
| 同一窗口第一轮 30 秒、第二轮 45 秒 | 第一轮，作答不足 45 秒排除 | 子句继承主语和轮次，按对应局部证据核对，禁止把不同轮次拆开拼接。正例仍能分别引用两轮 |

**另做故障注入，以下属于代码审查风险，未计入已复现的 9 项。** [conversations.py](../core/shiyuan/personal_agent/conversations.py) 的两次发送前复核异常被 `except Exception: pass` 忽略，交付前复核异常时仍可能继续使用旧记忆列表。分别让 `refresh_recalled_items` 在三个位置抛错，检查旧记忆不进入请求、卡片、派生建议或持久化。外发权限无法确认时整轮本地降级。验证“只看甲库”时乙库文档衍生记忆不会经 M 或历史绕回；独立全局偏好与文档事实分别处理。加入生成期间编辑、删除、撤出和收紧授权的并发用例。

## 4. P1 让关联有用，尊重用户当轮要求

- [understanding.py](../core/shiyuan/personal_agent/understanding.py) 的 `_method_limit_block` 可把“显示器分两组验收”和“显示器验收需要额外数据核对保修期”拼成中间水平与峰值建议。判断两组是否是同一变量上的可排序水平，以及第二条是否真的谈到该变量或适用的方法条件。共享两个字不能证明关联。证据不足时收住。保留已有科研正例，补物流分组、人员分班等干扰材料。
- `preference_order_block` 在旧偏好“先待核实项”和当前明确要求“先写进展”冲突时仍显示旧偏好。测试 M2 目前修订后的偏好与所谓覆盖指令同序，只检查请求文本。改成真正相反的输入，检验本地和模型两条路径最终正文顺序、已采用标记及下次恢复。无法应用偏好时仅标相关，禁止只复述偏好便标为已采用。
- 补原交接书 C6 退租与 C7 采购的实际对话路径，检查缺口能否说清、事实是否引用正确。保留“只给原文”和“别扩展”的短答测试。

## 5. 补齐回归和报告

首轮报告的 202 项是 19 个 Personal Agent 文件，23 项新用例已包含其中。原交接书另列的 11 个旧入口文件独立收集到 127 项。本次只做收集，没有执行这 127 项。以下命令仅在**新的隔离测试会话**中运行，使用已核实为本次新建的临时 PostgreSQL 和独立应用目录，不沿用上面的无数据库环境。当前两组基线共 329 项，以修复后实际收集为准。

```powershell
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) { throw '需先配置隔离环境' }
$env:SHIYUAN_WATCH='0'
Push-Location core
try {
    $pa = @(Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { 'tests/' + $_.Name })
    $legacy = @('agent','task_context','smart_search','smart_search_eval','knowledge','knowledge_atoms','knowledge_governance','mcp','selection_versions','api_auth','v0_8_1_foundation') | ForEach-Object { "tests/test_$_.py" }
    python -B -m pytest -p no:cacheprovider -q @pa @legacy --tb=short
    if ($LASTEXITCODE -ne 0) { throw '后端回归未通过' }
} finally { Pop-Location }
```

跑桌面端 Vitest、生产构建、隔离浏览器正反路径和 `git diff --check`。保留首轮报告，另交付 `docs/benchmarks/personal_agent_v0111_review_fixes.md`。记录每项修复前后、实际执行范围、替身与真实结果、仍未验证事项。不要把新增测试重复计数。仅清理本轮临时环境。

## 可直接发给开发者

> 请执行 docs/PERSONAL_AGENT_V0111_REVIEW_20261218.md，先复现配套两份附件，再修复评测泄题和计分、授权匹配、条件引用、记忆复核失败处理、错误关联与偏好覆盖。补齐 11 个旧入口文件回归。保留已有改动和正例。仅用隔离数据与离线替身，未获明确授权不调用真实模型。验收报告完成后停止，不进入下一阶段。
