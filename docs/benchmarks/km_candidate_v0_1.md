# 轻量 NLI 候选实测（Phase A）

- 模型：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`；参数 107.0M；
- ONNX：428 MB，导出 5.2 s；
- RSS：168.7 MB；

## PyTorch 质量

| 集合 | Accuracy | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| controlled24 | 0.75 | 0.6154 | 0.8889 | 0.7273 |
| semantic17 | 0.5882 | 0.5 | 0.5714 | 0.5333 |
| independent44 | 0.6818 | 0.6522 | 0.7143 | 0.6818 |
| real_test53 | 0.6604 | 0.561 | 1.0 | 0.7188 |

## ONNX 一致性与延迟

| 集合 | ONNX Acc | 一致率 | 单对延迟 |
| --- | ---: | ---: | ---: |
| independent44 | 0.6818 | 1.0 | 15.9 ms |
| real_test53 | 0.6604 | 1.0 | 49.9 ms |

## 说明

- 与 mDeBERTa 基线同一批集合，可直接对比；
- 真实语料正例仍是引文复制，重点看负例误支持；
- ONNX 只验证一致性/延迟/体积，不代表质量达标。
