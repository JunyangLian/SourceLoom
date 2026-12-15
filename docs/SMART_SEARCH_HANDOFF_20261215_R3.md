# SourceLoom 智能检索第三轮交接

2026-12-15 · 接续[第二轮任务](SMART_SEARCH_HANDOFF_20261215.md)和 [v0.2 评测报告](benchmarks/smart_search_v0_2.md)

> 请在 `D:\1_yanjiusheng\实习项目\拾源` 当前工作区直接执行。先修正式文件误报和中文词内误切，再验证按需调用能否成为默认策略。交付可复跑的回归测试、逐题对照和报告。每项先固定失败例，再做最小修复。不要只给方案。

## 1. 接手与判断

先执行 `git status --short`。交接时 HEAD 为 `2aba901`，智能检索代码和数据仍有大量未跟踪文件。保留现有工作区，单独拉取提交会缺文件。产品目标是让用户找到正确的文件和对应原文，支持追加筛选与原文定位。沿用已有外部模型设置，不做小模型训练、通用 Agent、新隐私设置或安装包。

- 读[解析器](../core/shiyuan/smart_intent.py)、[模型路由和校验](../core/shiyuan/smart_model.py)、[原文核对与排序](../core/shiyuan/smart_search.py)、[评估器](../core/benchmarks/smart_search_eval.py)。
- 原始结果在 [v0.2 结果目录](../core/benchmarks/datasets/smart_search_v0_2/results/) 下的 `new_code_v0_2` 与 `blind_v0_2`。按 `(id, turn)` 配对，不要混入早期同名实验或合并不同思考参数。冻结 v0.1、v0.2 数据与输出。本轮使用独立的 `smart_search_v0_3` 目录，原 blind 已看过，转为回归集。

### 已核对的结果

| v0.2 当前策略 → 按需策略，均为默认思考 | 开发集 | 原留出集 | 原盲测集 |
| --- | ---: | ---: | ---: |
| 轮次 | 24 | 16 | 18 |
| 模型调用 | 18 → 2 | 12 → 2 | 15 → 8 |
| 完全匹配真值命中数 | 93 → 97 / 98 | 54 → 54 / 54 | 13 → 12 / 15 |

58 轮合计 45 → 12 次调用，减少 73.3%。33 个改走本地的轮次，完全匹配文件列表、条件判分、证据命中数和排序对得分未变。B08 的前五条少了一份非真值英文文件。另有仍然调用模型的轮次发生变化，不能声称整体零退化。B03 按需组发生 `request_error / KnowledgeError`，仅凭该异常不能认定具体网络原因。

| 原盲测，18 轮 | 当前策略 | 按需 | 按需且关思考 |
| --- | ---: | ---: | ---: |
| 模型调用 | 15 | 8 | 8 |
| 完全匹配精确率 | 13/14 | 12/13 | 13/14 |
| 完全匹配召回率 | 13/15 | 12/15 | 13/15 |
| 实际调用模型的轮次，后端耗时中位数 | 5.20 秒 | 3.37 秒 | 2.67 秒 |
| 全部轮次，后端 P95 | 7.42 秒 | 4.92 秒 | 5.74 秒 |

盲测中按需策略有 10 轮直接走本地，所以全体中位数 8.8 毫秒不能代表复杂查询。`first_result_ms` 直接赋值为 `e2e_ms`，没有测桌面渲染。关闭思考组 441 个输出 token 是总数。B14 的真值为空，能检验避免跨文件拼接，不能算救回一份文件。生产默认仍是 `current`。以下调整是本轮任务，尚未落地。

## 2. P0 先解决用户会看到的错误

### B01 正式合同检索把草稿排第一

问题为“找那份对比华北和西南供应商报价并含验收标准的正式采购合同”。三组 live 都把[草稿](../core/benchmarks/datasets/smart_search_v0_2/corpus/contracts/north_west_contract_draft.md)列在[正式合同](../core/benchmarks/datasets/smart_search_v0_2/corpus/contracts/north_west_formal_contract_2025.docx)之前，两者都是 full。草稿标题写有“正式采购合同（草稿）”，状态明确为“草稿……尚未生效”。

- 将文件类型、版本状态与正文提及区分。用户明确要求正式版时，标题或明确状态栏中的“草稿、模板、征求意见稿”等冲突证据须阻止 full。无须再要求用户写“排除草稿”。冲突文件可列为线索并说明依据，显式排除项仍按原约定过滤。仅调低排名或加徽章不能算通过。
- 正文写“此前草稿已废止，现发布正式版”不能误杀。保留“只找草稿”“找合同模板”“找引用合同的会议纪要”的能力。状态不清时不推断法律效力或用户未指定的最新版。不得写死题号、路径或文件名。
- 建立交叉测试，用同一组主题词组合正式版、草稿、模板、评估报告。B01 仅正式合同进入 full 并排首位，旧 C19 仍为零 full。再用立项批复、技术方案验证同类逻辑。模型成功和失败回退两条路径都测，单独检查返回的条件与状态依据。

### B05 本地切分破坏完整词

已在 `smart_intent.parse` 复现以下输入。先保护词内连接字和原始字符范围，再切真正的并列条件。不要只给“劳动参与率”加特例，也不要让模型任意跨编号拼接，避免混合不同否定、备选和历史条件。

| 输入 | 当前错误 | 预期独立条件 |
| --- | --- | --- |
| 劳动参与率和就业率 | 劳动参、率、就业率 | 劳动参与率、就业率 |
| 参与度与满意度 | 参、度、满意度 | 参与度、满意度 |
| 与会人员和会议预算 | 会人员、会议预算 | 与会人员、会议预算 |
| 碳达峰与碳中和 | 碳达峰、碳中 | 碳达峰、碳中和 |
| 共和制度与政治参与 | 共和制度、政治参 | 共和制度、政治参与 |

验收原 B05 查询“帮我找评估延迟退休对劳动参与率影响的断点回归中文论文”。保留中文与论文限制，主题为延迟退休、劳动参与率，实际采用方法为断点回归。核对第二页方法证据。补测普通“甲与乙”、引号内短语、并列否定和偏好。模型关闭时至少不能损坏原词。

区分三个独立故障。B05 当前策略的 640 个输出 token 全部用作推理，返回空正文；按需策略报 `non_substring`；关闭思考组请求失败。用固定响应离线测试验证器，真实调用另测，不要把三个现象归给同一原因。

### 让后端回归恢复全绿

上轮五个测试文件共 45 通过、1 失败。检查 [test_knowledge.py](../core/tests/test_knowledge.py) 的 `test_entities_and_relations_parsed_and_unique`。查询依赖数据库 `ORDER BY name`，预期写死中文顺序。若合同仅要求内容唯一，改用保留重复计数的无序比较，例如对实际和预期分别排序，保留实体数、关系与重复生成断言。若排序是产品行为，显式定义排序并单测。不要跳过或只用集合掩盖重复。

## 3. P1 优化模型调用，先验证再切默认

1. B07“分析新能源补贴政策效应的中文文件，不要固定效应”三组均把主题粘成一词。保留中文、排除固定效应，验证“新能源补贴”和“政策效应”能分别命中同一文件。添加其他政策主题、完整专名及引号反例。优先使用通用结构和来源范围校验，避免所有长词无差别拆分。
2. 将 `on_demand` 作为候选默认策略，保持现有 `current` 对照和回退路径。对同一解析输入先用固定响应比较路由，隔离服务波动。记录改走本地的轮次和仍发请求的轮次，分别统计新增误报、丢失的真值文件、证据变化和耗时。
3. 把是否关闭思考作为独立实验。只对明确支持的服务测试对应参数。不要对所有兼容接口统一传参、无条件增大输出上限或自动重试。先区分空输出、校验失败、请求失败和超时，核查底层已有重试行为。保留重开历史和移除条件零调用。
4. 新增一组未用于开发的自然查询，覆盖办公文件身份、中文分词、跨页方法和多轮追加，包含真实难负例。运行前冻结真值，记录样本来源。若有可用且获准的模型与预算，在同一服务和同一批输入下交错重复测。缺条件时完成离线回归、固定响应和模拟组，真实组明确写未测。
5. 可启用按需默认的建议条件为 B01 及新增状态冲突样例无错误 full，B05/B07 有正确文件与证据，原 C16/C17/C20 仍可召回，新盲测中路由跳过的轮次未新增错误 full 或丢失原本正确的 full，调用次数下降。若不能验证，保留默认并列出阻塞。无需新增面向用户的策略配置页。

## 4. 验证命令和交付

使用专用 PostgreSQL 测试库，确认连接目标后在仓库根目录执行。以下复跑 v0.2，单独保存新输出。新增数据用独立目录和 `--dataset`。真实服务须确认目标服务与凭据匹配，以下命令不发起真实模型请求。

```powershell
$env:PYTHONUTF8 = '1'
if (-not $env:SHIYUAN_DATABASE_URL) { throw '请先配置专用测试数据库' }
Push-Location core
try {
    python -m pytest -q tests/test_smart_search.py tests/test_smart_search_eval.py tests/test_query_constraints.py tests/test_intelligence.py tests/test_knowledge.py --tb=short
    if ($LASTEXITCODE -ne 0) { throw '后端回归失败' }
    $out = Join-Path 'benchmarks/datasets/smart_search_v0_3/results' (Get-Date -Format 'yyyyMMdd-HHmmss')
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    foreach ($split in 'dev','holdout','blind') {
        foreach ($policy in 'rules','current','on_demand') {
            $mode = if ($policy -eq 'rules') { 'rules' } else { 'mock' }
            $file = Join-Path $out ('v2_' + $split + '_' + $mode + '_' + $policy)
            python benchmarks/smart_search_eval.py --dataset benchmarks/datasets/smart_search_v0_2 --mode $mode --routing $policy --split $split --out $file
            if ($LASTEXITCODE -ne 0) { throw "评测失败 $split $policy" }
        }
    }
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
```

改动 UI 时在 `desktop` 运行 `npm.cmd run test -- --silent --reporter=dot` 与 `npm.cmd run build`。联调一次“找正式合同 → 打开原文 → 追加筛选 → 重开历史 → 移除条件”。若报告用户实际等待时间，从提交到首张可点击的结果卡实测，分别列出本地和外部模型两组。

交付代码、回归用例、逐题 JSONL 与 `docs/benchmarks/smart_search_v0_3.md`。报告回答三个问题。正式文件还会混入哪些草稿？复杂检索实际要等多久？能否默认按需调用，少调了多少次，损失了哪些结果？保留失败样例和未测范围。
