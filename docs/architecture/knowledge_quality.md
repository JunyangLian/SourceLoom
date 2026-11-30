# 知识质量与 Gold Atom 规范（v0.7 Task 44）

> 日期：2026-11-30  
> 状态：规范与开发集评测；人工 Gold 尚未建立  
> 约束：未经人工核验的数据不得标记为 `human_verified`，也不得用于宣称人工 Recall。

## 一、四层对象

```text
原始证据（chunk / 页码 / 引文）
    ↓
原文陈述（文档写了什么）
    ↓
结构化抽取（系统如何解释）
    ↓
正式知识（经过核验、可晋升）
```

- 原文陈述能证明“文档写了什么”，不证明现实世界为真；
- 结构化抽取可能错误解释主体、谓词、否定、时间与限定条件；
- 正式知识必须满足对应知识类型的晋升条件；
- Gold Atom 评价的是“系统抽取与原文/标注的一致程度”，不是现实世界真值。

## 二、Gold Atom 结构

```json
{
  "gold_id": "gatom_001",
  "asset_id": "asset_001",
  "content_version": "sha256:...",
  "knowledge_type": "measurement",
  "subject": "study_001",
  "predicate": "retained_sample_count",
  "value": 65,
  "unit": "samples",
  "qualifiers": {
    "stage": "after_quality_control",
    "population": null,
    "condition": null,
    "time": null
  },
  "polarity": "affirmed",
  "modality": "observed",
  "evidence_refs": [
    {
      "asset": "path/or/asset-id",
      "page": 3,
      "sheet": "",
      "char_start": 120,
      "char_end": 180,
      "quote": "质控后保留 65 个样本"
    }
  ],
  "source_excerpt": "质控后保留 65 个样本",
  "acceptable_alternatives": [],
  "annotation_status": "human_verified",
  "annotation_notes": "",
  "annotator": ""
}
```

### 2.1 标注状态

| 状态 | 含义 | 能否用于最终质量结论 |
| --- | --- | --- |
| `human_verified` | 人工逐条核对原文与标注 | 是 |
| `llm_verified` | 模型生成并逐字校验，未人工核对 | 否，只能作开发集 |
| `rule_verified` | 规则校验（如数值/单位在引文中）通过 | 否，只能作开发集 |
| `unverified` | 未核验 | 否 |

### 2.2 标注范围

人工标注必须先冻结范围，例如：

- 选定项目、文档、章节或表格；
- 选定知识类型（measurement / definition / relation / parameter 等）；
- 明确“目标知识类型全部标注”，不能只挑系统已抽出的正确条目；
- 记录未标注区域，避免把“未标注”误当成“负例”。

## 三、困难样本清单

Task 44 要求覆盖：

| 场景 | 要求 |
| --- | --- |
| 多个数字 | 计划 150 / 实际 130 / 最终 120 必须分别绑定谓词 |
| 多个对象 | 海南 15、阳江 20 必须绑定对象 |
| 否定 | “未使用 GATK”不得抽成“使用 GATK” |
| 不确定性 | “可能参与”不得抽成“确定参与” |
| 时间与状态 | 计划 / 当前 / 历史 / 预测 / 估计 / 实际 / 取消 / 未完成 |
| 单位 | MB vs Mb、mg vs μg、百分比 vs 百分点、个数 vs 比例、金额币种、表达量 vs 原始计数 |
| 表格 | 多级表头、合并单元格、行列错位、隐藏列、空值、公式、缓存、表头单位、脚注 |
| 历史版本 | 不同版本结论并存，不自动覆盖 |

## 四、评测指标

### 4.1 匹配

- **严格匹配**：规范化后 value / unit / subject / predicate 完全一致；
- **合理等价匹配**：数值等价（`2,6` = `2.6`）、单位同义（`%` = `百分比`）、
  空白/大小写/全半角归一。

### 4.2 指标

| 指标 | 定义 |
| --- | --- |
| Knowledge Precision | 抽出的 active 原子中，与 Gold 匹配的比例 |
| Knowledge Recall | Gold 中被抽出并匹配的比例 |
| Knowledge F1 | Precision / Recall 调和平均 |
| Subject Accuracy | 匹配对中 subject 一致比例 |
| Predicate Accuracy | 匹配对中 predicate 一致比例 |
| Value Accuracy | 匹配对中 value 等价比例 |
| Unit Accuracy | Gold 有单位时，单位等价比例 |
| Qualifier Preservation | Gold 限定条件被抽取保留的比例 |
| Polarity Accuracy | 否定/肯定一致比例 |
| Modality Accuracy | observed / estimated / planned 等一致比例 |
| Evidence Accuracy | 匹配原子的引文包含 Gold 值/单位或与 Gold 引文重叠 |
| Unsupported Claim Rate | active 原子中，标量值不在引文、或没有证据的比例 |
| Wrong Merge Rate | 不同主体/限定条件被错误合并的比例；需要 Gold 关系，当前开发集未测 |

所有指标都必须在报告中区分 **strict / equivalent**，不能只报一个模糊分数。

## 五、当前可执行范围与阻塞

本轮没有人工标注人员，因此：

- 不建立 300–500 条 `human_verified` Gold；
- 不宣称 Knowledge Precision / Recall 的最终成绩；
- 先建立：
  1. Gold Atom JSONL 结构与校验器；
  2. 从已有 `llm_verified` 问题集生成 `rule_verified` 开发集；
  3. 可复现的 `atom_quality_eval.py`；
  4. 人工标注队列与工具入口。
- 开发集召回只反映“在已有问题覆盖的 gold 资产上，系统能否抽出对应事实”，
  不代表全库真实 Recall。

开发集来源：

- 120 题真实集的 `required_facts` + `gold_evidence`；
- 只保留 `required_facts` 能在引文中逐字找到的条目（`rule_verified`）；
- 不含 subject / predicate / qualifier / polarity / modality 的人工标注，
  因此这些指标在开发集上为 `not_measured`，不能填 1.0 或 0。

## 六、人工标注入口

后续人工标注需要：

1. 选择项目与文档范围；
2. 按知识类型完整标注；
3. 每条填写原文引文与定位；
4. 记录 `human_verified` 与标注人；
5. 用 `atom_quality_eval --gold <jsonl>` 复跑；
6. 冻结测试集后才用于最终结论。

在人工 Gold 完成前，任何“知识准确率 ≥95%”的说法都不成立。

## 七、抽取器能力声明（Task 45）

代码位置：`core/shiyuan/knowledge_atoms.py` 的 `EXTRACTORS` 与 `EXTRACTOR_VERSION = 1.1`。

| 抽取器 | 知识类型 | 谓词 | 自动晋升前置条件 | 已知失败 |
| --- | --- | --- | --- | --- |
| `native_metadata_extractor` | fact | `document_metadata` | 当前版本有 chunk | 标题缺失退回文件名 |
| `numeric_statement_extractor` | measurement | `value` | 主体 + 系动词 + 数值 + 单位；非否定、非推测、非引用他人研究 | 表格单元格、邻接数值、跨句指代 |
| `definition_extractor` | definition | `defined_as` | 主体 + “是指/定义为”；非否定、非推测 | 长定义截断；嵌套定义 |
| `identifier_extractor` | relation | `mentions_doi` | 正文出现 DOI | 只记录提及，不判断 DOI 内容 |
| `table_record_extractor` | fact | `table_field` | 仅表头字段 | 单元格值、合并表头、公式缓存值 |

### 7.1 新增验证规则

- **主体必须在引文中**：deterministic measurement / definition 的 subject 不在引文里时，
  拒绝并记录 `subject_not_in_quote`；
- **谓词必须匹配知识类型**：deterministic 来源使用未声明的谓词时，
  拒绝并记录 `unsupported_predicate`；
- **否定句不生成确定性事实**：包含“未使用 / 未检测 / 并非 / 不是”等模式时，
  保留原文 chunk，不产出 measurement/definition；
- **不确定句不自动晋升**：包含“可能 / 或许 / 估计 / 预计 / 大约 / 有待”等模式时，
  不产出确定性事实；
- **引用他人研究不当作当前研究事实**：包含“研究表明 / 据报道 / 文献显示”等模式时，
  不产出确定性事实；
- DOI 提及关系不受上述限制，因为它表达的是“文档提到该标识符”。

### 7.2 失败降级

抽取失败或跳过时：

- 不影响 chunk 与原文检索；
- 不生成虚假原子；
- 不调用生成式模型；
- 不自动把失败任务升级为外部模型；
- 原文仍可通过 `search / collect_evidence / get_document_text / query_table` 获取。

### 7.3 当前未实现

- 时间、阶段、群体、实验条件等限定条件的结构化提取；
- 多值句子的主体-数值逐项绑定；
- 跨句指代消解；
- 表格单元格级知识原子（按设计不物化，继续走结构化表格查询）；
- 领域专用规则包（科研/财务/合同）与版本化规则注册表。

这些能力在 Task 46/49 的数据与评测中继续验证，不在缺少 Gold 时宣称已支持。
