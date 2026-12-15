# SourceLoom 智能检索 `smart_search_v0_1` 三模式对照评测报告

- 日期：2026-12-15
- 评测代码：[eval runner](../../core/benchmarks/smart_search_eval.py) · [语料与标注生成器](../../core/benchmarks/datasets/smart_search_v0_1/build_corpus.py)
- 被测模型（`live`）：`deepseek-v4-1-flash-261017`（通过 `https://ark.cn-beijing.volces.com/api/v3` 临时进程环境变量注入，**不落盘、不输出明文密钥**）
- 核心约束：全部评测均在隔离临时 PostgreSQL Schema（`eval_ss_*`）及临时副本目录中完成，结束即 `DROP SCHEMA ... CASCADE`，不读取或写入日常库。

---

## 1. 数据来源、语料构成与可复跑方法

### 1.1 语料与样本划分

- **独立可复现语料**（[build_corpus.py](../../core/benchmarks/datasets/smart_search_v0_1/build_corpus.py) 生成）：共 **28 份真实多格式文件**（`.pdf`、`.docx`、`.xlsx`、`.html`、`.md`），不依赖任何个人知识库：
  - 科研论文（14 份）：中/英文多页 PDF、方法明确否定版（`eco_negated_did_2025.md`、`synth_negated_2025.md`）、仅参考文献提及版（`eco_ref_only_2025.md`、`synth_ref_only_2025.md`）、综述干扰项（`eco_review_2024.md`）、半条件拆分布局反例（`ai_split_only.md` + `hydrogen_split_only.md`）、单偏好/无偏好对照论文等。
  - 办公文档（14 份）：多工作表台账（`q3_procurement_ledger.xlsx`）、带表格 `.docx`（`supplier_eval_east_south.docx`、`formal_procurement_2025.docx`）、网页公告否定反例（`supplier_east_south_web.html`，明确写「尚不是正式采购合同，不含验收标准明细」）、草稿/模板干扰项（`procurement_draft.md`、`procurement_template.md`）、中英文 PDF/MD 项目预算、双引号短语对照文档等。
- **大规模候选池压力测试**：`C03_large_pool_180plus` 运行时在隔离临时语料内额外注入 **180 份**部分条件干扰文件（共 208 份），用于触发 `_pool` 候选上限逻辑（实测 `checked=128`, `limited=true`，3/3 真值文件全部召回）。
- **案例划分**：共 **30 个案例**（6 类 × 5 题），固定切分为 **18 个开发案例（`dev`，共 24 轮）** 与 **12 个盲测留出案例（`holdout`，共 16 轮）**：
  1. `cross_and_multipage`：跨页、多工作表、表格与 >160 候选池合并
  2. `negation_and_or`：否定作用范围、备选组、排除方法与排除格式
  3. `preference`：多偏好排序、偏好语言/格式与硬条件边界
  4. `colloquial_and_bilingual`：自然口语长句、双语混写与引号短语保护
  5. `followup_and_resume`：多轮追加、条件移除与重开（验证 0 额外模型调用）
  6. `no_full_match`：半条件拆分、否定/参考文献伪匹配与不存在条件 combo（检验无答案零误报）

### 1.2 可复跑 PowerShell 命令

在项目根目录或 `core/` 下运行：

```powershell
Set-Location -LiteralPath 'D:\1_yanjiusheng\实习项目\拾源\core'
$env:PYTHONUTF8 = '1'
$env:SHIYUAN_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test'

# 1. 本地规则基准（0 模型调用）
python benchmarks/smart_search_eval.py --mode rules --split dev --out benchmarks/datasets/smart_search_v0_1/results/dev_rules
python benchmarks/smart_search_eval.py --mode rules --split holdout --out benchmarks/datasets/smart_search_v0_1/results/holdout_rules

# 2. 模拟传输与 5 项回退探针（0 费用）
python benchmarks/smart_search_eval.py --mode mock --split dev --out benchmarks/datasets/smart_search_v0_1/results/dev_mock
python benchmarks/smart_search_eval.py --mode mock --split holdout --out benchmarks/datasets/smart_search_v0_1/results/holdout_mock

# 3. 真实模型对照（需在当前会话先设置 $env:SHIYUAN_EVAL_API_KEY）
python benchmarks/smart_search_eval.py --mode live --split dev --limit 3 --out benchmarks/datasets/smart_search_v0_1/results/dev_live_smoke
python benchmarks/smart_search_eval.py --mode live --split dev --out benchmarks/datasets/smart_search_v0_1/results/dev_live
python benchmarks/smart_search_eval.py --mode live --split holdout --out benchmarks/datasets/smart_search_v0_1/results/holdout_live
```

---

## 2. 第一优先级 Bug 与反例修复前后对照

本轮在评测前先行修复 `smart_intent.py`（双层分句作用域、语言与格式偏好/排除、`使用<方法>的<主题>` 拆分）、`smart_search.py`（语言排除/偏好校验与正文否定短语降级为 `mentioned`）及 `SmartSearchView.tsx`（`exclude_language` 可移除性），并将全部反例固化至 [test_smart_search.py](../../core/tests/test_smart_search.py)。

| 输入样本 | 修复前行为 | 修复后结果（解析结构 + 真实索引验收） |
| --- | --- | --- |
| 找采购合同，不要草稿和模板 | 排除草稿，却把模板当成必选关键词 | `采购合同` + `排除 · 草稿` + `排除 · 模板`；仅返回正式合同与台账 |
| 找数字经济，最好包含地级市数据和稳健性检验 | 第一项偏好，稳健性检验溢成必选 | 两项均为 `prefer`；命中 2 项 > 命中 1 项 > 0 项，0 项仍为完全匹配 |
| 找项目预算，最好是英文PDF | 英文成为硬条件，仅 PDF 为偏好 | `优先语言 · 英文` + `优先格式 · PDF` + `项目预算`；中文预算仍为完全匹配，英文 PDF 排首位 |
| 找采购合同，不要草稿，必须包含验收标准 | 同类连续结构易发生作用域外溢验证 | 否定止步于逗号；`采购合同` + `排除 · 草稿` + `验收标准` |
| 最好包含预算，但必须有签字 | — | `优先 · 预算` + 必选 `签字`，`但必须` 正确终止偏好作用域 |
| 找“研发与创新” | 引号内「与」可能被并列切分 | 引号占位符保护，完整保留 `研发与创新` 不拆分 |
| 找项目预算，只要英文PDF | — | 硬性要求 `英文` + `格式 · PDF` + `项目预算`，排除了中文与非 PDF 文件 |
| 网页反例「尚不是正式采购合同，不含验收标准明细」 | 正文含子串「验收标准」「采购合同」可能误判 `matched` | `_TERM_NEG` 识别局部否定，降级为弱提及 `mentioned`，不计入 `full` |

---

## 3. 分模式定量评测对照（均附分子 / 分母）

> 所有结果均直接提取自 `core/benchmarks/datasets/smart_search_v0_1/results/` 下对应 `.summary.json` 与 `.jsonl`。留出集（`holdout`）在代码定型后仅盲测一次，未针对其失败案例调参。

### 3.1 开发集 `dev`（18 题 / 24 轮）

| 指标 | `rules`（本地规则） | `mock`（模拟层 全量 24 轮） | `live`（真实模型 全量 24 轮） | `live`（仅模型成功轮 18 轮） |
| --- | --- | --- | --- | --- |
| 条件整轮正确率 | `22/24 (91.7%)` | `24/24 (100.0%)` | `24/24 (100.0%)` | `18/18 (100.0%)` |
| 完全匹配精确率 | `73/73 (100.0%)` | `79/79 (100.0%)` | `79/79 (100.0%)` | `53/53 (100.0%)` |
| 完全匹配召回率 | `73/79 (92.4%)` | `79/79 (100.0%)` | `79/79 (100.0%)` | `53/53 (100.0%)` |
| 前 5 条真值覆盖率 | `66/79 (83.5%)` | `72/79 (91.1%)` | `72/79 (91.1%)` | `50/53 (94.3%)` |
| 无答案误报率 | `0/3 (0.0%)` | `0/3 (0.0%)` | `0/3 (0.0%)` | `0/3 (0.0%)` |
| 证据定位正确率 | `27/31 (87.1%)` | `31/31 (100.0%)` | `31/31 (100.0%)` | `28/28 (100.0%)` |
| 偏好排序正确率 | `8/8 (100.0%)` | `8/8 (100.0%)` | `8/8 (100.0%)` | `7/7 (100.0%)` |
| 偏好误过滤次数 | `0` | `0` | `0` | `0` |
| 模型调用 / 成功 / 回退 | `0 / 0 / 0` | `18 / 18 / 0` | `18 / 18 / 0` | `18 / 18 / 0` |
| 模型请求延迟 P50 / P95 | `—` | `0.0 ms / 0.1 ms` | `1689.9 ms / 2626.3 ms` | `1689.9 ms / 2626.3 ms` |
| 端到端耗时 P50 / P95 | `5.9 ms / 11.0 ms` | `9.3 ms / 15.7 ms` | `1598.0 ms / 2597.1 ms` | `1703.5 ms / 2639.0 ms` |
| 估算输入 / 输出 Token | `0 / 0` | `3807 / 737` | `3807 / 908` | `3807 / 908` |
| API 实报 Prompt / Completion | `0 / 0` | `0 / 0` | `5570 / 2512` | `5570 / 2512` |

- `dev` 上的其余 6 轮（`C08_or_plus_exclude` 纯备选/排除、追加纯排除/语言/格式与 `resume`/`remove` 操作）均未发起模型调用（`0 llm_calls`），直接由本地规则与历史记录处理。

### 3.2 盲测留出集 `holdout`（12 题 / 16 轮，未针对调参）

| 指标 | `rules`（本地规则） | `mock`（模拟层 全量 16 轮） | `live`（真实模型 全量 16 轮） | `live`（仅模型成功轮 11 轮） |
| --- | --- | --- | --- | --- |
| 条件整轮正确率 | `13/16 (81.2%)` | `13/16 (81.2%)` | `13/16 (81.2%)` | `9/11 (81.8%)` |
| 完全匹配精确率 | `44/44 (100.0%)` | `44/44 (100.0%)` | `44/44 (100.0%)` | `27/27 (100.0%)` |
| 完全匹配召回率 | `44/46 (95.7%)` | `44/46 (95.7%)` | `44/46 (95.7%)` | `27/28 (96.4%)` |
| 前 5 条真值覆盖率 | `42/46 (91.3%)` | `43/46 (93.5%)` | `43/46 (93.5%)` | `26/28 (92.9%)` |
| 无答案误报率 | `0/2 (0.0%)` | `0/2 (0.0%)` | `0/2 (0.0%)` | `0/2 (0.0%)` |
| 证据定位正确率 | `15/20 (75.0%)` | `15/20 (75.0%)` | `15/20 (75.0%)` | `15/17 (88.2%)` |
| 偏好排序正确率 | `2/2 (100.0%)` | `2/2 (100.0%)` | `2/2 (100.0%)` | `2/2 (100.0%)` |
| 偏好误过滤次数 | `0` | `0` | `0` | `0` |
| 模型调用 / 成功 / 回退 | `0 / 0 / 0` | `12 / 11 / 1` | `12 / 11 / 1` | `11 / 11 / 0` |
| 模型请求延迟 P50 / P95 | `—` | `0.0 ms / 0.1 ms` | `4581.5 ms / 7132.6 ms` | `4581.5 ms / 7132.6 ms` |
| 端到端耗时 P50 / P95 | `6.8 ms / 11.7 ms` | `9.2 ms / 12.6 ms` | `3701.8 ms / 7144.6 ms` | `4593.6 ms / 7144.6 ms` |
| 估算输入 / 输出 Token | `0 / 0` | `2620 / 552` | `2620 / 771` | `2415 / 684` |
| API 实报 Prompt / Completion | `0 / 0` | `0 / 0` | `3787 / 2198` | `3486 / 1826` |

- `holdout` 的回退分布：`validation_fallback` 1 次（`C20`：`模型返回的条件未通过校验，已用本地解析`），`model_parse` 失败 2 次（`C19`、`C30`）。
- 此外需特别关注延迟：**`holdout_live` 中单次模型最高延迟达到 `7932.0 ms`（`C05`，`model_p95=7132.6 ms`），已逼近 `smart_model.py` 硬编码的 `timeout=8` 秒上限**。原因是默认未限制推理思考深度时，API 返回包含 `reasoning_tokens`（单次最高达 `481` tokens）。

### 3.3 `mock` 模式结构校验与回退探针（`dev` 与 `holdout` 一致）

| 探针场景 | 预期结果 | 实际返回值 (`interpretation`) | 验证状态 |
| --- | --- | --- | --- |
| `invalid_json`（非法文本） | 整轮安全回退本地条件 | `模型返回的条件未通过校验，已用本地解析` | `ok=true` |
| `missing_index`（遗漏待拆分项编号） | 拒收并回退本地条件 | `模型返回的条件未通过校验，已用本地解析` | `ok=true` |
| `fabricated_keyword`（捏造原文不存在词） | 子串校验拦截并回退 | `模型返回的条件未通过校验，已用本地解析` | `ok=true` |
| `timeout_error`（请求超时异常） | 捕获异常并安全回退 | `模型调用失败，已用本地解析` | `ok=true` |
| `budget_exhausted`（日调用预算达上限） | 不再请求接口，直接本地解析 | `今日调用已达上限，已用本地解析` | `ok=true` |

---

## 4. `live` 相对 `rules` 逐题变化与失败归因

### 4.1 逐题改善 / 退化 / 持平清单

- **明显改善（`dev` 2 题，直接救回 6 份真值文件）**：
  - `C16_colloquial_digital_carbon`（「找2023年以后发表的，聊聊数字经济如何影响碳排放的论文，排除综述」）：`rules` 仅拆成 `聊聊数字经济如何影响碳排放`（0/5 召回）；`live` 准确拆分为 `数字经济` + `碳排放`，完全匹配从 `0/5` 升至 `5/5`。
  - `C17_colloquial_green_finance_en`（「之前看过一篇用双重差分法分析green finance对pollution reduction影响的英文论文」）：`rules` 把整段粘成单个 `method`（0/1 召回）；`live` 拆分为 `使用 · 双重差分法` + `green finance` + `pollution reduction`，完全匹配从 `0/1` 升至 `1/1`。
- **局部改善但未突破文档门限（`holdout` 1 题）**：
  - `C19_colloquial_supplier_contract`：`live` 相对 `rules` 拆出了 `华东` 和 `验收标准`，使真值 `supplier_eval_east_south.docx` 的 `top5_coverage` 从 `0/1` 升至 `1/1`；但仍因保留修饰复合词未达 `full`（仍为 `0/1`）。
- **持平**：`dev` 其余 16 题（22 轮）与 `holdout` 其余 9 题（13 轮）全指标持平（其中 `C03` 180+ 干扰池均 `3/3` 完全匹配，多轮追加/移除/重开零额外调用）。另外 `holdout` 的 `C20` 与 `C30` 在两模式下均失败，未产生退化。
- **退化**：**0 题**。在本次 30 题 / 40 轮对照中，未发现「本地规则本来对、接入真实模型后变错」的退化样本。

### 4.2 失败样例逐条归因（代码级精确根因）

| 用例编号 | 查询原文 | 最早失败阶段 | 根因分析（不针对留出集改码，留作下轮优先修复） |
| --- | --- | --- | --- |
| `C19_colloquial_supplier_contract` | 找那份对比华东和华南供应商报价并含验收标准的正式采购合同 | `rules`: `local_parse`<br>`live`: `model_parse` | 本地仅从「和」切开成「对比华东」与超长整句；`live` 模型拆出了 `华东` 与 `验收标准`，但把修饰语和中心词粘成了 `华南供应商报价` 和 `正式采购合同`（[smart_model.py `_PROMPT`](../../core/shiyuan/smart_model.py#L13-L18) 提示「保留完整专名与限定词」，模型对 `正式采购合同` 过于保守，导致 `.docx` 中只写「本采购合同」而漏召回）。 |
| `C20_colloquial_fe_productivity` | 帮我找评估数字化转型对企业生产率影响的固定效应中文研究 | `rules`: `local_parse`<br>`live`: `validation_fallback` | 模型已正确输出 `数字化转型`、`企业生产率` 与 `kind="method", text="固定效应"`；但 [smart_model.py L58–60](../../core/shiyuan/smart_model.py#L58-L60) 强制要求 `term` 转 `method` 时原句必须出现 `用\|借助\|通过\|基于\|运用\|拿\|采用\|using\|with` 动词，把定语式表达「固定效应中文研究」整轮拒绝并回退本地，导致 `0/1` 召回。 |
| `C30_absent_blockchain_audit_no_full` | 找采用随机森林并且包含区块链审计的财务报告 | `rules`: `local_parse`<br>`live`: `model_parse` | [smart_intent.py L198](../../core/shiyuan/smart_intent.py#L198) 在 `phrase = _strip(raw_item)` 阶段就剥离了「包含」，等到 L202 检查 `_NON_METHOD_LEAD.match(phrase)` 时前缀已经消失，`item_using=True` 未能清零，使本地粗分误把 `区块链审计` 标成 `method`。而 `smart_model` 设计上不允许推翻前置 `method` 类型，导致 `live` 继承了该错位标签（本例真值本为空，未造成无答案误报）。 |

---

## 5. 未测项目、局限性与下一轮优先级

### 5.1 未测项目与局限性

1. **语料合成比重高、OCR 缺字场景未覆**：本轮 28 份文件专为精准判定证据页码、工作表及正反例边界而构建，尚缺扫描 PDF OCR 断字、长篇多章节学术论文噪声及大跨度日期歧义样本。
2. **多模型/多供应商与推理预算未覆盖**：`live` 仅测单个云端模型 `deepseek-v4-1-flash-261017`；未对比关闭/压缩 `reasoning_tokens`（如开启 `reasoning_effort` 参数或换用低延迟纯解析模型）对 P95 延迟的改善幅度。
3. **浏览器与真实 LLM 串联未实测**：Step 4 的隔离浏览器联调在未配置外部云端模型的本地规则模式下跑通 7 步 UI 流程；真实外网模型状态下的前端延迟体感未现场录像计时。

### 5.2 下一轮最高优先级修复清单（按 ROI 排序）

1. **P0（一行低风险修复 `C30` 类型）**：调整 [smart_intent.py L198–205](../../core/shiyuan/smart_intent.py#L198-L205) 顺序，在 `_strip(raw_item)` 前先判断 `_NON_METHOD_LEAD.match(raw_item.strip())`，遇到「包含 / 含有 / 涉及 / 研究…」显式引导词时立即清除继承的 `item_using` 状态。
2. **P0（修复 `C20` 方法校验过拒）**：放宽 [smart_model.py L58–60](../../core/shiyuan/smart_model.py#L58-L60) 校验——若模型将 `term` 细分为 `method` 且命中已知实证方法词表（含 `smart_intent._ALIASES` 中的方法组或含 `效应`/`回归`/`模型`/`算法` 后缀），允许无需显式「使用/采用」动词。
3. **P1（提示词微调 + 超时冗余）**：在 `_PROMPT` 补充中文定语拆分示例（「正式采购合同」→「采购合同」，「华南供应商报价」→「华南」「供应商报价」）；为纯结构化解析请求增加 `reasoning_effort="low"` 或适当控制超时冗余，避免 `holdout` 上近 8 秒触发非必要超时回退。
