# 正文证据丢失诊断 v0.2（61 条人工 Gold）

- 可答题：32；阶段分布：in_top5 22, representative_dropped 9, ranked_low 1；
- **论文级**召回：top5 31/32，top10 32/32；
- baseline 答对 21；科研增强答对 22；增强多答对 1 题。

## 21 与 22 的差异

`failure=ok` 是 **baseline** 的逐题归因：名次 ≤5 且答案正确，共 21 题。科研增强在同样 32 题上答对 22 题，多出的部分来自下列题：

- `q_7392638370ed` method：What method is used for first provide plain text?；baseline rank 7 / 答案 `` → enhanced rank 1 / 答案 `Resiliparse`（gold `Resiliparse`）

## 证据在哪里丢失

`_content_hits` 按 `location_id` 去重：一个 PDF 只保留一个代表片段。被顶掉的片段已经通过 FTS 与概念过滤，只是同篇里另一个片段词面更强。本轮 9 题属于这一类；它们在论文级检索里仍然命中：`q_87b9c1c851fe`(论文名次 1), `q_f78a017d1cc9`(论文名次 1), `q_1e9753c8b1f3`(论文名次 1), `q_a19299b3e847`(论文名次 1), `q_5b7d5ef77672`(论文名次 1), `q_fd1676ea690e`(论文名次 1), `q_f5e6352477cf`(论文名次 1), `q_dc81fc18fb79`(论文名次 1), `q_4bbef0243e8b`(论文名次 1)。

本次同时修复了 trace 的一处取数错误：以前从 `asset_locations` 行取 `chunk_id`，正文候选永远取不到，`scored_rank` 恒为 0，这 9 题被误判成“评分后合并丢失”。修正后确认它们在评分之前就被同篇代表片段顶掉。

## Recall@5 未命中逐题追踪

- `q_87b9c1c851fe` method 第 4 页：stage=representative_dropped；FTS 行内=True(#1)，过滤后=True(#1)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/76，最终名次=0／76，论文名次=1
- `q_f78a017d1cc9` metric 第 1 页：stage=representative_dropped；FTS 行内=True(#30)，过滤后=True(#30)，代表片段保留=False，filter=None，boundary_dropped=False，评分名次=0/65，最终名次=0／65，论文名次=1
- `q_1e9753c8b1f3` sample_size 第 7 页：stage=representative_dropped；FTS 行内=True(#2)，过滤后=True(#2)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/75，最终名次=0／75，论文名次=1
- `q_a19299b3e847` sample_size 第 6 页：stage=representative_dropped；FTS 行内=True(#1)，过滤后=True(#1)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/65，最终名次=0／65，论文名次=1
- `q_5b7d5ef77672` method 第 1 页：stage=representative_dropped；FTS 行内=True(#1)，过滤后=True(#1)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/69，最终名次=0／69，论文名次=1
- `q_7392638370ed` method 第 4 页：stage=ranked_low；FTS 行内=True(#8)，过滤后=True(#8)，代表片段保留=True，filter=None，boundary_dropped=None，评分名次=7/77，最终名次=7／77，论文名次=7
- `q_fd1676ea690e` sample_size 第 39 页：stage=representative_dropped；FTS 行内=True(#3)，过滤后=True(#3)，代表片段保留=False，filter=None，boundary_dropped=False，评分名次=0/69，最终名次=0／69，论文名次=1
- `q_f5e6352477cf` method 第 41 页：stage=representative_dropped；FTS 行内=True(#2)，过滤后=True(#2)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/73，最终名次=0／73，论文名次=1
- `q_dc81fc18fb79` sample_size 第 1 页：stage=representative_dropped；FTS 行内=True(#13)，过滤后=True(#13)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/59，最终名次=0／59，论文名次=1
- `q_4bbef0243e8b` sample_size 第 9 页：stage=representative_dropped；FTS 行内=True(#31)，过滤后=True(#31)，代表片段保留=False，filter=None，boundary_dropped=None，评分名次=0/75，最终名次=0／75，论文名次=1

## 阶段含义

- `not_indexed`：chunk 不在库里；
- `quote_missing`：chunk 在，但引文不在该 chunk 文本里（切块/解析问题）；
- `filtered`：进入 FTS 候选，但被概念阈值或词边界过滤；
- `not_in_candidates`：FTS/回退通道没有返回该 chunk；
- `scored_out`：进入候选但评分/过滤没进 hits；
- `representative_dropped`：片段已进 hits，但同一 PDF 只保留一个代表片段，目标片段被同篇其它片段挤掉（论文本身可能已检索到）；
- `merged_out`：通过评分，但在家族聚合/去重阶段被合并掉；
- `beyond_window`：评分名次超过返回窗口（limit），不是召回失败；
- `ranked_low`：最终名次 >5。

## Colab 下一步（决策）

- 32/32 道可答题的 gold 片段都进入了 hits；论文级 top5 31/32、top10 32/32；
- 因此索引/解析/召回/过滤不是本轮瓶颈，9 题损失发生在“同一 PDF 只保留一个代表片段”的片段选择；
- 另试过把同分片段的 tie-break 改成“页码更早/文本更长”，严格命中反而从 22 掉到 1：确定性的片段选择不可行，必须学习式重排；
- 下一步做**同候选集的轻量重排**：固定每题与 baseline 完全相同的 top-200 候选，用 50 篇非试点论文的 silver pairs 训练 chunk-level reranker，在 61 条人工 Gold 上对比训练前后的 passage Recall@5、论文级 Recall@5 与答案正确率；
- 重排验证前不调整 FTS/索引参数，也不把表格证据接入默认检索。
