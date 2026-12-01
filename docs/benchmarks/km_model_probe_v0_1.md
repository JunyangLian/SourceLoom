# SourceLoom-KM v0.1 基础模型审计（Phase A）

只读取 config/README；参数由 `AutoModel.from_config` 统计，不含任务头。
ONNX 与 CPU 延迟只有本地实测时才填，否则标记 pending。

| 模型 | 状态 | 参数(M) | 层/隐藏 | 最大长度 | 许可证 | ONNX | 延迟 |
| --- | --- | ---: | --- | ---: | --- | --- | --- |
| `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` | ok | 278.2 | 12/768 | 512 | mit | pending | pending |
| `sentence-transformers/all-MiniLM-L6-v2` | ok | 22.7 | 6/384 | 512 | apache-2.0 | pending | pending |
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | ok | 117.7 | 12/384 | 512 | apache-2.0 | pending | pending |
| `distilbert-base-multilingual-cased` | ok | 134.7 | 6/768 | 512 | apache-2.0 | pending | pending |
| `distilbert-base-uncased` | ok | 66.4 | 6/768 | 512 | apache-2.0 | pending | pending |
| `bert-base-chinese` | ok | 102.3 | 12/768 | 512 | apache-2.0 | pending | pending |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | ok | 22.7 | 6/384 | 512 | apache-2.0 | pending | pending |
| `MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli` | ok | 107.0 | 6/384 | 514 | mit | pending | pending |
| `cross-encoder/nli-MiniLM2-L6-H768` | ok | 82.1 | 6/768 | 514 | apache-2.0 | pending | pending |
| `cross-encoder/nli-distilroberta-base` | ok | 82.1 | 6/768 | 514 | apache-2.0 | pending | pending |

## 说明

- 参数为骨干网络，不含分类/排序头；实际权重体积约 4×参数量（fp32）；
- 许可证来自模型卡 frontmatter，分发前仍需核对仓库 LICENSE 与训练数据条款；
- 下一步：对 2–3 个候选实际导出 ONNX、测 CPU 延迟/RSS，再决定底座。
