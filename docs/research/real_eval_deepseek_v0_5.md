# 真实评测集（DeepSeek Flash 生成，v0.5）

> 日期：2026-11-29  
> 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）  
> 脚本：`core/benchmarks/generate_real_eval.py`  
> 数据：`D:/ShiyuanData/evals/real_world_set.jsonl`（120 条：100 可答 + 20 无答案）  
> 说明：按用户要求由 DeepSeek Flash 生成并自动校验；**不是人工核验**，报告中明确标注
> `annotation_status=llm_verified`。

## 一、生成方法

输入是 `real_world_queue.jsonl`：100 条从真实库抽样的文档片段，已预填
`gold_assets`、`gold_evidence`（文件、工作表/页码、字符区间、原文引文），
另有 20 条无答案占位。

对每条可答题：

1. 把原文引文（最多 1,200 字符）与定位信息交给 DeepSeek Flash；
2. 要求写一个用户会问的中文问题，并给出能从引文逐字核对的 `expected_answer`；
3. `required_facts` 必须全部出现在引文中，否则带反馈重试，最多 3 次；
4. 保留原 `gold_assets` / `gold_evidence` 不变。

对每条无答案题：

1. 要求生成与语料领域无关的问题，并给出独一无二的专有名词/编号；
2. 用 SQLite 对每个独特词做 `LIKE` 全库检查，必须 0 命中，否则重试；
3. 不填 `gold_assets` / `expected_answer`。

最终 120/120 全部生成，0 条 API 错误。生成过程中修复了两个问题：
`max_tokens=400` 会被推理 Token 截断（提高到 2,400）；SQLite 连接跨线程需
`check_same_thread=False` 并加锁。

## 二、数据校验

| 项目 | 结果 |
| --- | ---: |
| 总数 | 120 |
| 可答 | **100** |
| 无答案 | **20** |
| 问题去重 | 120 / 120 唯一 |
| `required_facts` 全部在引文中 | 100 / 100 |
| 无答案独特词在语料中 0 命中 | 20 / 20 |
| `gold_evidence` 缺失 | 0 |
| 生成/校验失败 | 0 |

> 有 18 条 `expected_answer` 是把引文中多个片段组合成“T、A”这类形式，
> 未作为连续子串出现；但 `required_facts` 全部逐字命中，`gold_evidence` 完整。

## 三、检索基线

同一真实库（697,140 chunk），默认通道 path/name + fulltext + vector + family，
`top=10`，`--diagnose` 开启失败归因；评测期间关闭桌面端，避免扫描争用。

| 指标 | 数值 |
| --- | ---: |
| hit@1 | **0.3700** |
| hit@10 | **0.6600** |
| Recall@10 | 0.6600 |
| Evidence Recall@10 | 0.2100 |
| All Evidence Recall@10 | 0.2100 |
| Fact Coverage | 0.3383 |
| MRR | 0.4722 |
| 无答案准确率 | 0.8000 |
| P50 / P95 | 861.7 / 2,412.7 ms |

按题型：

| 题型 | 题数 | hit@1 | 任务成功 |
| --- | ---: | ---: | ---: |
| fact_lookup | 20 | 0.5500 | 0.8000 |
| topic | 15 | 0.5333 | 0.8667 |
| version | 10 | 0.4000 | 0.8000 |
| structured | 15 | 0.2667 | 0.6000 |
| multi_hop | 20 | 0.2500 | 0.4500 |
| semantic | 20 | 0.2500 | 0.5500 |
| no_answer | 20 | 0.0000 | 0.8000 |

## 四、失败归因（100 道可答题中的 38 道未命中）

| 代码 | 含义 | 题数 |
| --- | --- | ---: |
| F06 | 正确证据排序过低 | **19** |
| F04 | 中文分词错误 | 9 |
| F08 | 文档家族冗余 | 9 |
| F05 | 语义召回不足 | 6 |
| F12 | 表格结构丢失 | 1 |

- **F06 仍是最大失败类型**：正确文件已进入深召回，但没有排进前 10；
  说明下一步应优先做证据选择/重排，而不是继续扩大索引。
- F04 集中在“编号 + 紧邻数值/序列”这类表格行查询，中文分词与表格结构同时影响。
- F08 说明同族多版本仍然稀释了 top10；家族归并策略需要更细的版本角色判断。
- 20 道无答案题中 4 道被判定为“有强命中”，即检索对无关问题给出了过度自信的结果，
  需要提高弱证据判定阈值或增加拒答校准。

失败样例：

- `real_006`：「在原文片段中，4394011 后面紧邻的数值是多少？」未命中
  `Nibea_MixB_Female_Table.txt`，返回了单据明细表（F06）。
- `real_033`：「编号为 11870 的记录对应的碱基序列是什么？」返回论文 PDF
  而不是候选标记表（F04）。
- `real_035`：「Chr09 对应的起始和终止坐标」返回 `gff_gene_summary.tsv`
  等无关表（F05）。

## 五、限制

1. **不是人工核验**：问题和答案由 DeepSeek Flash 根据引文生成；
   虽然答案可逐字复核，但问题的自然度、歧义与“用户真的会这样问”仍未人工确认。
2. 部分问题带“原文片段中/在给出的片段中”等元叙述，偏评测化，不完全等同真实用户问法。
3. 无答案题的“无答案”通过独特词 0 命中保证，但检索仍可能对同义语义给出强命中；
   当前无答案准确率 0.8，说明拒答校准不足。
4. 延迟是关闭桌面端后的单次测量；P95 2.4 s 高于 126 题回归集（751 ms），
   因为真实问题更长、更具体，且部分触发短词/表格路径。
5. 这 120 条不能替代真实用户 A/B；只能作为“真实文档 + LLM 出题”的中间基线。

## 六、复现

```powershell
cd core
$env:DEEPSEEK_API_KEY="<火山方舟 API Key>"
python -m benchmarks.generate_real_eval `
  --base-url https://ark.cn-beijing.volces.com/api/v3 `
  --model deepseek-v4-1-flash-261017 `
  --queue D:/ShiyuanData/evals/real_world_queue.jsonl `
  --out D:/ShiyuanData/evals/real_world_set.jsonl --workers 4

python -m benchmarks.retrieval_eval `
  --dataset D:/ShiyuanData/evals/real_world_set.jsonl `
  --json D:/tmp/v05/real_world_baseline.json --diagnose
```
