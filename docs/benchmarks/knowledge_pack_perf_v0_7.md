# Knowledge Pack 分阶段性能（Task 48）

- 问题数：24
- 知识抽取：238 条原子，27.2 s
- 向量预热：10978.1 ms（不计入稳态分位数）

## 阶段耗时（ms，预热后）

| 阶段 | P50 | P95 | 平均 | 最大 |
| --- | ---: | ---: | ---: | ---: |
| atom_search_ms | 1.5 | 2.8 | 1.6 | 2.8 |
| base_search_ms | 999.4 | 1443.5 | 917.0 | 2063.8 |
| evidence_collect_ms | 30.1 | 46.0 | 71.9 | 1000.5 |
| alignment_ms | 0.3 | 0.6 | 0.3 | 0.9 |
| total_ms | 1087.2 | 2020.0 | 1030.2 | 2104.1 |

## 检索与证据阶段（ms，预热后）

| 阶段 | P50 | P95 | 平均 | 最大 |
| --- | ---: | ---: | ---: | ---: |
| collect.alternatives_ms | 0.7 | 1.8 | 0.9 | 2.1 |
| collect.entity_lookup_ms | 9.9 | 15.7 | 49.9 | 974.8 |
| collect.sections_ms | 4.6 | 7.5 | 4.7 | 10.6 |
| collect.topic_lookup_ms | 14.6 | 26.4 | 16.1 | 28.5 |
| search.bigram_fallback_ms | 0.0 | 53.5 | 35.7 | 803.4 |
| search.chunk_dedupe_ms | 51.1 | 71.7 | 52.3 | 93.7 |
| search.content_postprocess_ms | 36.1 | 80.1 | 41.7 | 130.5 |
| search.content_retrieval_ms | 184.4 | 371.2 | 210.9 | 974.9 |
| search.deduplication_ms | 0.5 | 2.7 | 0.8 | 2.8 |
| search.evidence_validation_ms | 0.2 | 1.0 | 0.3 | 1.1 |
| search.family_expansion_ms | 24.9 | 39.9 | 26.9 | 60.1 |
| search.fetch_locations_ms | 1.1 | 3.5 | 1.5 | 4.1 |
| search.fts_retrieval_ms | 68.8 | 174.2 | 78.3 | 266.4 |
| search.path_retrieval_ms | 190.5 | 362.6 | 203.1 | 411.3 |
| search.query_embedding_ms | 205.2 | 354.1 | 177.1 | 360.3 |
| search.query_normalization_ms | 0.3 | 0.6 | 0.4 | 0.9 |
| search.ranking_ms | 4.2 | 19.6 | 5.7 | 22.8 |
| search.serialization_ms | 3.3 | 9.4 | 3.6 | 12.9 |
| search.short_term_fallback_ms | 0.0 | 54.3 | 35.7 | 803.5 |
| search.total_ms | 998.9 | 1442.0 | 916.3 | 2062.5 |
| search.vector_retrieval_ms | 389.7 | 471.7 | 284.7 | 501.2 |

## 冷缓存首个请求

| ID | total | search | collect | 说明 |
| --- | ---: | ---: | ---: | --- |
| real_002 | 670.3 | 612.3 | 27.7 | 本地向量模型未预热 |

## 最慢 10 次请求

| ID | total | atom | search | collect | align | status | facts |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| real_029 | 2104.1 | 2.3 | 2063.8 | 22.6 | 0.4 | insufficient_evidence | 0 |
| real_063 | 2020.0 | 1.5 | 580.1 | 1000.5 | 0.3 | related_only | 0 |
| real_047 | 1518.7 | 2.8 | 1443.5 | 45.9 | 0.4 | insufficient_evidence | 0 |
| real_017 | 1473.5 | 1.9 | 1431.9 | 22.7 | 0.3 | insufficient_evidence | 0 |
| real_038 | 1226.5 | 1.0 | 1148.5 | 46.0 | 0.4 | related_only | 0 |
| real_031 | 1201.9 | 2.7 | 1143.4 | 34.2 | 0.5 | insufficient_evidence | 0 |
| real_028 | 1197.1 | 1.5 | 1145.0 | 24.9 | 0.3 | insufficient_evidence | 0 |
| real_070 | 1177.3 | 1.0 | 1129.4 | 28.9 | 0.2 | related_only | 0 |
| real_064 | 1133.1 | 1.1 | 1066.5 | 44.4 | 0.2 | related_only | 0 |
| real_083 | 1126.3 | 2.0 | 1070.7 | 29.4 | 0.5 | insufficient_evidence | 0 |

## 说明

- 计时边界：`knowledge_pack.build` 内部；不包含 HTTP 序列化与网络。
- `atom_search_ms` 已包含批量证据资产查询；
- `search.*` 是混合检索内部阶段（含向量召回）；`collect.*` 是证据选择、主题/实体线索与章节上下文；
- 冷缓存首个请求单独列示：本地向量模型加载是一次性成本，
不能算作稳态 P95，但桌面端启动后应有预热避免用户首个查询承担；
- 运行环境可能同时有本地模型任务，绝对延迟只作同批比较。
