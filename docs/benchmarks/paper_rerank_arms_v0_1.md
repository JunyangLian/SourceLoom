# 论文片段重排对照 v0.1（A/B/C）

- A：现有流程，每篇论文保留当前代表片段；
- B：同一候选集，按检索顺序每篇保留前 2 条；
- C：同一候选集，用训练后的轻量模型同篇重排，每篇保留前 2 条；
- 读数预算：前 3 条正文；模型：`D:/paper_pilot_data/rank_e12/best`；

## 汇总

| 组 | 片段 Recall@5 | Recall@10 | MRR | 论文级 Recall@5 | 带引文答案正确率 | 无答案误答率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 0.7188 | 0.75 | 0.6868 | 0.9688 | 0.6562 | 0.0（0/29） |
| B | 0.875 | 0.875 | 0.7534 | 0.9688 | 0.75 | 0.0（0/29） |
| C | 0.5312 | 0.5312 | 0.4149 | 0.9688 | 0.5 | 0.0（0/29） |

- 9 道“代表片段被顶掉”的题：A 恢复 1，B 恢复 6，C 恢复 4（共 9 道）；
- 被改错的题（A 对、B 或 C 错）：8 道；
- 查询敏感性（同一批片段换成无关查询的 Spearman ρ）：0.8735（抽样 8 题）；ρ 接近 1 表示模型基本忽略问题、只学到片段先验。
- **C 组解读**：ρ≥0.8，模型主要按片段先验排序，C 不能当作有效重排；下一步应把真实候选里的同篇困难负例加入训练。

## 逐题对照

| 题目 | 类型 | 阶段 | A 名次/答案 | B 名次/答案 | C 名次/答案 |
| --- | --- | --- | --- | --- | --- |
| `q_dab3c9e46375` | sample_size | in_top5 | 1 / `1080` ✓ | 1 / `1080` ✓ | — / `` ✗ |
| `q_92f4f8447a2c` | sample_size | in_top5 | 1 / `2,000` ✓ | 1 / `2,000` ✓ | 1 / `2,000` ✓ |
| `q_d45d8ded88f3` | sample_size | in_top5 | 1 / `200` ✓ | 1 / `200` ✓ | 1 / `200` ✓ |
| `q_e73d4002e0f4` | sample_size | in_top5 | 1 / `23` ✓ | 1 / `23` ✓ | — / `` ✗ |
| `q_3d414e89cc11` | sample_size | in_top5 | 1 / `331` ✓ | 1 / `331` ✓ | 2 / `331` ✓ |
| `q_87b9c1c851fe` | method | representative_dropped | — / `` ✗ | — / `` ✗ | — / `` ✗ |
| `q_8e9879d39c18` | sample_size | in_top5 | 1 / `16` ✓ | 1 / `16` ✓ | 1 / `16` ✓ |
| `q_cf55f68973d1` | sample_size | in_top5 | 1 / `600` ✓ | 1 / `600` ✓ | 1 / `600` ✓ |
| `q_f78a017d1cc9` | metric | representative_dropped | — / `3` ✗ | — / `3` ✗ | — / `0` ✗ |
| `q_656c774e5bbf` | method | in_top5 | 3 / `AdamW` ✓ | 5 / `` ✗ | 5 / `` ✗ |
| `q_3323a7105f18` | sample_size | in_top5 | 1 / `2,396` ✓ | 1 / `2,396` ✓ | 1 / `2,396` ✓ |
| `q_55697f605fc7` | sample_size | in_top5 | 2 / `12` ✓ | 3 / `12` ✓ | — / `291` ✗ |
| `q_1e9753c8b1f3` | sample_size | representative_dropped | — / `74,475` ✗ | 2 / `74,475` ✗ | 2 / `124,051` ✓ |
| `q_a5cb05d5a2b9` | sample_size | in_top5 | 1 / `74,475` ✗ | 1 / `74,475` ✗ | 2 / `124,051` ✓ |
| `q_a19299b3e847` | sample_size | representative_dropped | — / `13,156` ✗ | 2 / `13,156` ✗ | 2 / `13,156` ✗ |
| `q_0803e112229a` | sample_size | in_top5 | 1 / `35` ✓ | 1 / `35` ✓ | 1 / `35` ✓ |
| `q_5b7d5ef77672` | method | representative_dropped | 1 / `KuaFu-Credit` ✓ | 1 / `KuaFu-Credit` ✓ | 2 / `KuaFu-Credit` ✓ |
| `q_6af9cea78489` | sample_size | in_top5 | 1 / `500` ✓ | 1 / `500` ✓ | — / `500` ✓ |
| `q_7b7098ae5c02` | method | in_top5 | 1 / `BM25` ✓ | 1 / `BM25` ✓ | — / `` ✗ |
| `q_8fd5007596db` | method | in_top5 | 1 / `FAISS` ✓ | 1 / `FAISS` ✓ | 1 / `FAISS` ✓ |
| `q_a7d376584c44` | method | in_top5 | 1 / `SATU` ✓ | 1 / `SATU` ✓ | 1 / `SATU` ✓ |
| `q_07ffa6d6bf58` | sample_size | in_top5 | 1 / `33` ✓ | 1 / `33` ✓ | 1 / `33` ✓ |
| `q_7392638370ed` | method | ranked_low | 7 / `` ✗ | 13 / `` ✗ | 13 / `` ✗ |
| `q_59bdf1d0e1c0` | sample_size | in_top5 | 1 / `12,000` ✓ | 1 / `12,000` ✓ | 1 / `12,000` ✓ |
| `q_fd1676ea690e` | sample_size | representative_dropped | — / `35` ✗ | 2 / `22` ✓ | — / `` ✗ |
| `q_f5e6352477cf` | method | representative_dropped | — / `` ✗ | 2 / `GC-LLM` ✓ | — / `` ✗ |
| `q_cff17215bec7` | metric | in_top5 | 1 / `8` ✗ | 1 / `8` ✗ | — / `` ✗ |
| `q_dc81fc18fb79` | sample_size | representative_dropped | — / `128` ✗ | — / `150` ✓ | — / `80` ✗ |
| `q_3c0945753e2c` | sample_size | in_top5 | 1 / `35` ✓ | 1 / `35` ✓ | — / `` ✗ |
| `q_beafa39a4150` | sample_size | in_top5 | 1 / `6,956` ✓ | 1 / `6,956` ✓ | — / `` ✗ |
| `q_22926150f5d7` | method | in_top5 | 1 / `drubt` ✓ | 1 / `drubt` ✓ | — / `` ✗ |
| `q_4bbef0243e8b` | sample_size | representative_dropped | — / `85` ✗ | 2 / `16` ✓ | 2 / `16` ✓ |

## 说明

- 三组使用同一份去重前候选快照、同一片段数与读数预算；
- 模型接在代表片段选定之前，论文级顺序沿用 baseline；
- MiniLM 的分类头是随机初始化的，训练前分数只作诊断；主要对照是 B 的检索顺序；
- 61 条人工 Gold 是固定回归评测，泛化结论需新的独立人工题验证。
