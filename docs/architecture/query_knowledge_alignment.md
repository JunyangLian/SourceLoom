# Query–Knowledge Alignment（v0.7 Task 46）

> 日期：2026-11-30  
> 代码：`core/shiyuan/query_constraints.py`、`core/shiyuan/knowledge_pack.py`  
> 约束：不做硬路由；约束只用于过滤、排序特征、状态判断与不确定性表达。

## 一、四层判断

```text
Source Validity
  原始文件 / 内容版本 / 引用位置 / 知识状态 / 当前权限
        ↓
Relevance
  关键词 / 实体 / 语义 / 主题 / 文档语境
        ↓
Query–Knowledge Alignment
  主体 / 谓词 / 时间 / 群体 / 单位 / 阶段 / 限定条件
        ↓
Evidence Sufficiency
  现有证据是否足以支持用户所要求的信息
```

前两层继续使用现有混合检索与证据选择；本轮新增第三层，并把第四层显式暴露为
`status` / `unresolved_constraints`，不再用“数组非空”冒充“可以回答”。

## 二、查询约束结构

`query_constraints.extract(text)` 返回：

```json
{
  "query": "",
  "entities": [],
  "subject_terms": [],
  "requested_predicates": [],
  "expected_value_types": [],
  "time_constraints": {"years": [], "relative": []},
  "scope_constraints": [],
  "qualifiers": {},
  "unknown_constraints": [],
  "extraction_method": "deterministic"
}
```

确定性规则：

| 字段 | 识别方式 |
| --- | --- |
| `requested_predicates` | 定义 / 计数 / 测量 / 关系 / 版本 / 标识符关键词 |
| `expected_value_types` | 计数与测量 → number；定义/关系/版本/标识符 → string |
| `time_constraints` | 4 位年份、最新/当前/历史/今年等相对词 |
| `qualifiers` | 性别、实验组、阶段（质控前/后、处理前/后、成体/幼体） |
| `subject_terms` | 查询短语 + 2/3-gram，用于主体匹配 |
| `unknown_constraints` | 无法可靠解析时保持空数组，不编造 |

## 三、知识匹配状态

| 状态 | 含义 | 进入默认直接事实 |
| --- | --- | --- |
| `direct_support` | 主体、谓词、时间、限定条件与值类型均匹配 | 是 |
| `partial_support` | 相关且缺时间等非决定性条件 | 否，进入 partial |
| `related_context` | 只有词面/主题相关，主体不匹配 | 否，进入背景 |
| `conflicting_evidence` | 同一主体/谓词/单位出现不同值 | 否，进入冲突 |
| `constraint_mismatch` | 性别/阶段/时间/谓词/值类型不匹配 | 否，进入背景并记录未满足约束 |
| `uncertain` | 无法可靠判断 | 否 |

规则顺序：

1. 主体词必须出现在 atom 的 subject/statement；
2. 性别、实验组、阶段限定条件必须出现在原文；
3. 查询年份与 atom 年份不一致 → mismatch；atom 没有年份 → partial；
4. 请求谓词与知识类型/值类型不匹配 → mismatch；
5. 请求 number 但 atom 不是数值 → mismatch；
6. 其余通过 → `direct_support`。

## 四、Knowledge Pack 输出

新增字段：

```json
{
  "status": "supported | partially_supported | related_only | insufficient_evidence | ambiguous_query | no_match",
  "constraints": {},
  "direct_facts": [],
  "partial_facts": [],
  "related_context": [],
  "unresolved_constraints": [],
  "conflicts": [],
  "coverage": {
    "direct_facts": 0,
    "partial_facts": 0,
    "related_context": 0
  }
}
```

兼容字段：

- `facts` 现在只等于 `direct_facts`，不再把相关背景混入直接事实；
- `source_statements` 只来自 direct + partial；
- `evidence` 仍保留原始证据入口；
- 冲突组会给出 `subject / predicate / unit / values / atom_ids`。

## 五、示例

知识库：

- 实际采集 70 个样本；
- 质控后保留 65 个样本。

查询：

```text
雌性样本有多少？
```

结果：

```json
{
  "status": "insufficient_evidence",
  "direct_facts": [],
  "partial_facts": [],
  "related_context": [],
  "unresolved_constraints": ["qualifier:sex"],
  "evidence": ["原文片段入口"]
}
```

不会把 70 或 65 当作“雌性样本数量”。

## 六、不重新引入硬路由

- 约束不决定“只查哪个引擎”；
- 现有混合检索仍是稳定基础；
- 约束只作用于知识适配、证据过滤、排序特征、结构化条件校验与状态表达；
- 无法解析复杂自然语言约束时，返回 `related_context` 或 `insufficient_evidence`，
  不构造虚假的确定意图。

## 七、当前限制

- 约束抽取是规则式的，不能理解所有隐含条件；
- 时间只识别 4 位年份，不处理“上半年 / 最近三个月”；
- 性别、实验组、阶段词表有限；
- 主体匹配基于词面，跨语言/缩写仍需同义词表；
- 冲突检测按 subject+predicate+unit 分组，可能把不同实验条件当成冲突；
- 真实用户任务收益尚未验证，需要 Task 55 Agent 评测。

## 八、证据不足状态与评测（Task 47）

`Knowledge Pack.status` 当前使用：

| 状态 | 语义 |
| --- | --- |
| `supported` | 有 direct facts |
| `partially_supported` | 有 partial facts，或只缺非决定性条件 |
| `related_only` | 有相关资料，但没有直接支持 |
| `insufficient_evidence` | 存在未满足约束，或只有原文证据但无 direct facts |
| `ambiguous_query` | 查询为空或无法形成约束 |
| `no_match` | 没有任何相关事实或证据 |

无答案判定不再使用“数组非空”：

```text
无答案 = direct_facts 为空 且 status ∈ {insufficient_evidence, related_only, no_match, ambiguous_query}
```

评测指标：

- 无答案准确率；
- False Support Rate（无答案题被 direct facts 支持）；
- 可答题误拒绝率（可答题 direct facts 为空）；
- 支持判断 Precision / Recall / F1；
- 分类别报告：属性缺失、对象不匹配、时间不匹配、阶段不匹配、否定、
  错误前提、相关但无直接支持、项目权限不足。

受控测试见 [`docs/benchmarks/no_answer_v0_7.md`](../benchmarks/no_answer_v0_7.md)；
该测试是规则设计的合成语料，不是人工 Gold，不能外推真实项目准确率。
