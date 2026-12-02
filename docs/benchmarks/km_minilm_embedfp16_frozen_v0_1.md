# 词嵌入 FP16 的 ONNX 部署实验

- 模型：`D:/ShiyuanData/models/km_minilm_verifier_t2p_cw_v0_1`；评测 split `frozen_test`；样本 500；max_length 192
- 词嵌入：`roberta.embeddings.word_embeddings.weight`，shape [250002, 384]，插入 1 个 Cast

| 版本 | 体积 MB | 冷启动 s | P50 / P95 ms | Acc | Macro-F1 | 与 fp32 一致率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| fp32 | 408.3 | 0.408 | 17.55 / 18.92 | 0.686 | 0.513 | 1.0 |
| fp16_embed | 225.2 | 0.235 | 17.56 / 18.49 | 0.686 | 0.513 | 1.0 |

## 说明

- 只把词嵌入表转 FP16，Gather 之后立即 Cast 回 FP32，transformer 与分类头未量化；
- 体积下降来自 XLM-R 的 25 万词表（嵌入占约 384 MB fp32）；
- 该实验只验证部署体积与精度保持，不改变模型质量门禁；
- 只读本地模型与数据，未上传任何用户文件。
