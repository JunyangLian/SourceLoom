# Smart Search 评测集 `smart_search_v0_2`

本目录保留 `smart_search_v0_1` 全套基线不变，在此基础上完成以下两项建设：

1. **修订原 30 题（`dev` 18 题 + `holdout` 12 题）**：
   - `C19` 严格保留「正式采购合同」文件身份限制，`expected_full_ids` 置空，前置评估报告 `supplier_eval_east_south.docx` 与网页公告列入 `forbidden_ids`；
   - 新增 26 份多格式样本（共 54 份文件），并将新增合格文件同步计入通用「采购合同 / 签字」回归题真值。
2. **新增 16 题盲测留出集（`blind`，`B01`–`B16`）**：
   - 办公文件身份（4 题）、科研方法与非采用（4 题）、连接词作用范围（4 题）、无答案近似反例（4 题）。
   - 修复前冻结题面、语料和预期答案，修复定型后仅评测一次，禁止根据盲测调参。

生成命令：
```powershell
python core/benchmarks/datasets/smart_search_v0_2/build_corpus.py
```
