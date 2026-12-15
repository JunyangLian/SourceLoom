# SourceLoom 智能检索第二轮交接

2026-12-15 · 接续[上轮任务](SMART_SEARCH_HANDOFF_20261214.md)和 [v0.1 评测](benchmarks/smart_search_v0_1.md)

> 请在 `D:\1_yanjiusheng\实习项目\拾源` 当前工作区直接接续。先保全旧基线，校正标注与证据评分，再修复条件解析，最后比较按需调用模型的质量和速度。交付可复跑的测试、修复、逐题对照和报告。

## 1. 基线与产品边界

先跑 `git status --short`。交接时 HEAD 为 `2aba901`，大量实现和评测文件仍未跟踪，只拉取该提交会缺代码。保留已有改动。用户需要用复杂条件找到文件和对应原文，继续复用已配置的大模型。本轮不训练模型、不扩展通用 Agent、不增加隐私设置、不打包。

- 先读 [v0.1 数据](../core/benchmarks/datasets/smart_search_v0_1/) 的 `build_corpus.py`、`cases.json`、`results/{dev,holdout}_{rules,live}.jsonl` 以及[评估器](../core/benchmarks/smart_search_eval.py)。
- 产品链路为 [本地解析](../core/shiyuan/smart_intent.py) → [模型细分和校验](../core/shiyuan/smart_model.py) → [同文件核对](../core/shiyuan/smart_search.py) → [结果页](../desktop/src/views/SmartSearchView.tsx)。保留上轮并列否定、偏好和语言格式修复。
- 上轮记录后端指定回归 44 项、前端 42 项通过，浏览器联调使用本地规则。本轮交接复核依据为已保存的逐轮记录和离线探针，未重新调用云端。

| 原 v0.1 指标 | 规则 | 外部模型 | 解读 |
| --- | ---: | ---: | --- |
| 开发集完全匹配召回 | 73/79 | 79/79 | 6 份增量全部来自 C16、C17，要保住 |
| 留出集整轮条件正确 | 13/16 | 13/16 | 无净提升 |
| 留出集完全匹配召回 | 44/46 | 44/46 | C19 标注存疑，保留旧分数 |
| 留出集前五条覆盖 | 42/46 | 43/46 | 唯一新增来自 C19，目标文件排第 4，未达完全匹配 |
| 留出集证据得分 | 15/20 | 15/20 | 旧指标混合文件命中与定位，需拆开 |
| 留出集模型请求 | 0 | 12 次，1 次回退 | 报告 P50 为 4.58 秒，P95 为 7.13 秒，最大 7.93 秒 |

原 30 题已看过，后续作为回归集。禁止覆盖 v0.1 语料、结果和报告。另建 `smart_search_v0_2` 存放修订标注、新样本及结果。旧数据旧代码、修订数据旧代码、修订数据新代码分开报告，避免把改标算成代码收益。

## 2. P0 先修评分

### C19 必须保留“正式采购合同”的含义

原问题为“找那份对比华东和华南供应商报价并含验收标准的正式采购合同”。原正例 [supplier_eval_east_south.docx](../core/benchmarks/datasets/smart_search_v0_1/corpus/contracts/supplier_eval_east_south.docx) 标题是《2025年度供应链采购专项评估报告》，正文写明“本采购合同前置阶段”。表格确有两地报价和验收标准，但缺乏它本身就是正式合同的依据。原标注只要求“采购合同”，遗漏了文件身份。不要通过删掉“正式”来提高分数。

1. 在 v0.2 把评估报告设为不得判为 full 的近似文件，允许显示相关线索。复核原池是否存在合格合同，若没有则严格问题的真值为空。
2. 另造具备明确正式合同身份和全部条款的正例，配同主题草稿、模板或前置报告。分别测“找正式采购合同”和“找比较两地供应商报价的评估报告”。禁止拼接多个文件的证据。
3. 允许把“华南供应商报价”拆成地区和事项，保留文件身份限制。身份未确认时显示缺失条件。禁止依据题号、文件名或固定题面写特殊分支。

### 证据与负例

- 目前 `_check_evidence_item` 检查文件中任意片段的引文、页码或工作表，未把 `evidence.index` 对回预期条件。外层还要求文件是 full。补测试覆盖同段错条件、同词错页、仅方法提及、模型扩展词、部分匹配中的正确证据。
- 将实际条件按类别、模式和允许的同义词映射到预期条件，再判证据。缺失项、未确认项和仅有 hints 不得算作已证实。保留端到端指标，另报目标文件已返回时的定位命中率。旧结果未存完整证据时须重跑，不得从总分猜测新得分。
- `forbidden_ids` 未作独立统计。明确为禁止进入 full，另报进入 partial 或 related 的次数。加测试确认禁止文件被判 full 时会触发失败。
- `mock` 对部分长句有预设输出，只用于协议和回退验证，不能作为模型效果依据。

## 3. P0 修复两个已离线复现的问题

### C30 方法作用范围

“找采用随机森林并且包含区块链审计的财务报告”目前把区块链审计标成方法。检查 `parse` 中 `_strip` 抹掉“包含”的顺序。先识别明确的非方法引导词，再剥离前缀。预期为 method 随机森林、term 区块链审计、term 财务报告。

增加“采用 A 和 B”“使用 A 并且采用 B”“使用 A 且包含 B 和 C”对照。旧题本来就无完全匹配，另加有答案正例验证实际召回。

### C20 定语型方法

“帮我找评估数字化转型对企业生产率影响的固定效应中文研究”用构造 JSON 调用 `_merge`，固定效应标为 term 可过、标为 method 被拒。历史 JSONL 只记录校验失败，没保存原始响应，尚不能坐实线上唯一原因。

有明确方法定语时允许已知方法标为 method，保留逐字校验。不要把所有带“效应”“模型”“算法”的词或全部别名都当方法。补测“固定效应研究”“讨论固定效应的局限”“政策效应”“未使用固定效应”“仅参考文献提到”。即使查询确定了方法，仍需在文件内查到实际使用证据。

先写失败测试再修复。记录校验失败的具体原因，例如编号缺失、非原文片段、方法依据不足。保持一轮最多一次解析、异常整轮回退、恢复历史和移除条件零调用。

## 4. P1 用配对实验决定何时调用外部模型

1. 比较纯规则、当前策略、按需调用三组，固定索引和问题，各组使用独立会话。先验证简单并列、明确格式及筛选走本地，复杂关系长句、混合语言、疑似未切开的多主题短语走模型。逐轮记录路由原因。先在评测中对照，不急着修改默认行为。
2. 记录首批可查看文件时间、完整耗时、请求耗时、调用率、回退率和实际 token。P50 用中位数，P95 明示算法、样本数和最大值。旧 `_percentile` 向下取整，12 个请求的 P95 实际取第二大值。新旧分表。
3. 暂不承诺两秒。C05 请求 7.93 秒且有 103 个推理 token，C14 为 0 个仍耗时 5.09 秒。若服务支持调低思考强度，在同模型同题上交错重复测量。只调智能检索调用，延长超时不能当成提速。
4. 仅在具有可用且获准的模型和预算时跑 live。先核对评估器实际目标服务和模型，勿将密钥发往其他默认地址。缺条件时完成离线组和模拟组，真实组标为未测并给出恢复命令。
5. 建议另设至少 12 个未参与开发的案例，均衡覆盖办公文件身份、科研方法、连接词作用范围和无答案近似文件。修复前冻结问题、语料和预期，留出题统一跑一次。逐题列出改善、退化和持平。没有新盲测支持时保留原默认策略。

## 5. 复跑与交付

依照[上轮环境说明](SMART_SEARCH_HANDOFF_20261214.md)配置专用测试 PostgreSQL。以下命令从项目根目录执行，使用 v0.1 数据并把新结果写入独立目录。不要用日常库做测试。

```powershell
$env:PYTHONUTF8 = '1'
if (-not $env:SHIYUAN_DATABASE_URL) { throw '请先配置专用测试 PostgreSQL' }
Push-Location core
try {
    python -m pytest -q tests/test_smart_search.py tests/test_smart_search_eval.py tests/test_query_constraints.py tests/test_intelligence.py tests/test_knowledge.py --tb=short
    if ($LASTEXITCODE -ne 0) { throw '后端回归失败' }
    $out = Join-Path 'benchmarks/datasets/smart_search_v0_2/results' (Get-Date -Format 'yyyyMMdd-HHmmss')
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    foreach ($mode in 'rules','mock') {
        foreach ($split in 'dev','holdout') {
            $file = Join-Path $out ('legacy_' + $split + '_' + $mode)
            python benchmarks/smart_search_eval.py --mode $mode --split $split --out $file
            if ($LASTEXITCODE -ne 0) { throw "评测失败 $split $mode" }
        }
    }
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

准备好 v0.2 的 `cases.json` 和 `corpus` 后，在评测命令中加上已有的 `--dataset benchmarks/datasets/smart_search_v0_2`，另设输出路径，记录实际参数。改动前端时在 `desktop` 运行 `npm.cmd run test -- --silent --reporter=dot` 和 `npm.cmd run build`，复查原文点击、追加、历史恢复和移除。

交付测试、必要的最小代码修改、版本化数据、逐题结果和 `docs/benchmarks/smart_search_v0_2.md`。用中文回答三个问题。哪些查询值得等待模型？有没有新增错误的完全匹配？减少了多少调用，哪些原本正确的结果因此丢失？未测项目明确标注。
