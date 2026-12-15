# SourceLoom 第四轮交接 · 修复三处漏检，准备 Windows 个人试用

2026-12-15 · 接续[第三轮任务](SMART_SEARCH_HANDOFF_20261215_R3.md)和 [v0.3 报告](benchmarks/smart_search_v0_3.md)

> 在 `D:\1_yanjiusheng\实习项目\拾源` 当前工作区接续开发。先固定 R07、R10、R06 的失败样例，再做最小修复和回归。保留按需调用默认策略。查清桌面端等待时间，准备可供用户自行安装的本地试用包和试用记录表。不要只给方案。

先检查 `git status --short`。交接时 HEAD 是 `2aba901`，已有大量未提交和未跟踪的源码、测试及数据。直接接手现有工作区，保留既有改动。不要清理、重置或只拉取该提交。继续做“找到文件、核对原文、定位出处”。这一轮暂停扩建大批合成题，暂不新增导航、训练、通用 Agent 或隐私设置。

## 1. 复核后的起点

- [路由实现](../core/shiyuan/smart_model.py)已将 `DEFAULT_POLICY` 设为 `on_demand`，保留 `current` 作对照。思考参数维持服务默认。
- 复核 [v0.3 结果](../core/benchmarks/datasets/smart_search_v0_3/results/) 中 `live_v0_2` 和 `blind_v0_3` 的真实模型 JSONL。以题号和轮次配对，77 轮的模型调用从 62 次降到 15 次。跳过模型的 47 轮中，完全匹配文件列表、条件判分、证据命中数及前五条真值命中数均未变。
- 这 15 个实际调用模型的轮次有 4 次回退，分别为 C17 与 R06 空响应、B02 与 B13 超时。含回退的后端耗时中位数为 6.44 秒，最长 13.89 秒。8 秒是单次请求的超时参数，无法保证整个检索在 8 秒内完成。
- v0.3 新盲测只有 37 份文件、16 题、19 轮。按需策略完全匹配精确率 14/14，召回率 14/17，前五条覆盖 16/17，端到端证据 21/28。三份漏检中，R06、R10 已出现在前五条，R07 正例被排除。优先修复判定和解析。
- 上轮报告后端指定 5 个文件 51 项通过、前端 43 项通过。交接复核只读记录、运行本地解析和原文核对探针，未重跑全套或调用云端。保留 v0.1 至 v0.3 原始结果和标注，将新结果独立输出。

## 2. P0 三个修复，先写失败测试

### R07 区分不使用某方法与不出现某个词

[原题与标注](../core/benchmarks/datasets/smart_search_v0_3/cases.json)将“不要倾向得分匹配”标成 `exclude`，同时要求[明确写有“未使用倾向得分匹配”的论文](../core/benchmarks/datasets/smart_search_v0_3/corpus/papers/green_credit_emission_2025.md)进入完全匹配。这与字符串排除的定义冲突。直接调用 `_verify` 已复现。只把输入改成“不使用倾向得分匹配”，正例变为 full，实际使用该方法的反例仍被排除。

建议采用以下可见且可撤销的解释，在标签中显示具体语义。

| 用户表达 | 条件与预期 |
| --- | --- |
| 不要倾向得分匹配、不要采用倾向得分匹配 | 完整匹配已知方法时解释为 `avoid_method`，标签显示“排除使用”。明确未使用可确认，实际使用则排除；缺少证据或仅在参考文献中出现仍未确认 |
| 不含倾向得分匹配、不出现“倾向得分匹配”、排除关键词“倾向得分匹配” | 保留文字排除，显式引号按字面核对。只要出现该词，即使句中说未使用也应排除 |
| 不要草稿、不要会议纪要 | 不进入方法判断 |

覆盖中英文、并列方法、混合普通词、跨页正反证据及追加移除。保留旧 R07 的原始得分，新建小型修订标注或独立验收文件。分开报告旧条件评分、修订条件评分和真实返回文件，不要覆盖原题或把改标记成代码收益。

### R10 统一中英文方法词表

[本地解析](../core/shiyuan/smart_intent.py)中的 `KNOWN_METHOD_GROUPS` 与 `variants` 读取的 `_ALIASES` 不一致。离线探针表明“工具变量法”“倾向得分匹配”“断点回归”均只返回中文原词。临时把 `instrumental variable` 和复数加入匹配模式后，[英文正例](../core/benchmarks/datasets/smart_search_v0_3/corpus/papers/esg_iv_en_2025.pdf)由 partial 变 full，方法证据在第 2 页。[英文否定反例](../core/benchmarks/datasets/smart_search_v0_3/corpus/papers/esg_no_iv_en_2025.pdf)仍为 partial。

合并人工确认的等价词来源，保留用户词表。候选查找和正文核对都使用同一来源。检查大库候选的前 5 个词截断和去重顺序，确认英文词能进入候选。模型临时 hints 继续只作线索。不要把歧义缩写或孤立词直接判作实际使用。测试中英双向、词边界、参考文献、否定句和跨页定位，至少跑一组超过候选阈值的回归。

### R06 优先增强可确定的本地拆分

“找包含与会人员和会议预算的碳中和通知”当前拆成“与会人员”和“会议预算的碳中和通知”。本轮模型用完 640 个输出 token，正文为空，回退后只得到部分匹配。直接用四个条件“与会人员、会议预算、碳中和、通知”核对[原通知](../core/benchmarks/datasets/smart_search_v0_3/corpus/office/carbon_neutral_meeting_notice.md)可以完整命中。

处理“包含 A 和 B 的主题＋文种”，保留同一文档中的四项核对。加两条未出现在旧题中的自然表达，覆盖通知、报告、引号专名和不应切开的“的”。确保原 B05 及“参与度与满意度”“碳达峰与碳中和”不退化。能确定拆分的查询应在模型未配置、空响应或离线时仍可用，避免硬编码题面。

## 3. P1 用真实界面检查等待时间

上轮浏览器联调只有 9 份样本。本地两次点击到首卡约 1.35–1.48 秒，模型两次约 4.41–5.14 秒。后端脚本的 `first_result_ms` 等于 `e2e_ms`，两者不能用于推算桌面上能点击的时间，也不能将差值直接归咎于渲染。

1. 在相同版本、索引、题目下记录按钮提交、请求发出、服务收到、解析完成、核对完成、响应到达、第一张新结果卡可点击。无结果时计至空状态出现。避免把旧结果、轮询间隔或自动化工具耗时记为首卡。
2. 分冷启动和热运行。用相同本地问题至少热跑 10 次，报告样本数、中位数和最慢值。真实模型仅在服务、授权和预算可用时测，另列成功与回退。不要用模拟时延作为实测。
3. 只修已定位的瓶颈。检查底层代理重试和参数兼容回退，勿叠加无条件重试或向所有服务强制关闭思考。保留重开和移除零模型调用。若耗时未能缩短，至少让用户知道正在解析、正在核对还是已回退，防止旧请求覆盖新结果。

## 4. 回归与试用交付

使用专用 PostgreSQL 测试库，确认环境变量指向该库。在仓库根目录运行下列命令。补跑新增测试。使用 [v0.3 数据](../core/benchmarks/datasets/smart_search_v0_3/) 回归，输出至新目录，保留逐题结果。模拟组只能验证协议与回退。能跑 live 时显式指定已获准的配置和目标服务。

```powershell
$env:PYTHONUTF8 = '1'
if (-not $env:SHIYUAN_DATABASE_URL) { throw '请先配置专用测试数据库' }
Push-Location core
try {
    python -m pytest -q tests/test_smart_search.py tests/test_smart_search_eval.py tests/test_query_constraints.py tests/test_intelligence.py tests/test_knowledge.py --tb=short
    if ($LASTEXITCODE -ne 0) { throw '后端回归失败' }
    $out = Join-Path 'benchmarks/results/smart_search_r4' (Get-Date -Format 'yyyyMMdd-HHmmss')
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    foreach ($mode in 'rules','mock') {
        $policy = if ($mode -eq 'rules') { 'rules' } else { 'on_demand' }
        $file = Join-Path $out ('v3_blind_' + $mode)
        python benchmarks/smart_search_eval.py --dataset benchmarks/datasets/smart_search_v0_3 --mode $mode --routing $policy --split blind --out $file
        if ($LASTEXITCODE -ne 0) { throw "评测失败 $mode" }
    }
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    if ($LASTEXITCODE -ne 0) { throw '前端回归失败' }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

- 按 [README](../README.md) 中 PyInstaller → Tauri NSIS 流程准备 Windows x64 试用包。确认打入最新核心及 jieba 所需词典，验证打包核心能启动和正确切分中文。保留已有安装包，输出到独立目录，不擅自更改发行版本或发布更新。当前应用版本 0.8.1，v0.3 是评测集编号。提供安装包路径、大小、SHA256 和实际验证范围。用户自行安装，不覆盖现用环境。
- 附一份轻量的七天试用记录表。每行只记录原始问题、期待文件、实际第一条、是否定位到关键原文、是否误选版本、等待感受和失败原因。用正常工作中真实发生的查找任务，不为凑数编题。不要自动导入个人文件或后台收集记录。
- 写 `docs/benchmarks/smart_search_r4_trial.md`，明确三处漏检修复前后、旧题是否退化、桌面时间花在哪里、能否开始个人试用。标明未跑项和阻塞。下一轮按真实失败频次和影响排序。
