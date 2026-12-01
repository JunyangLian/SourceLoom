# MiniLM 蒸馏：Aligner（5 类）

- Teacher：`D:/ShiyuanData/models/km_a2c_lora_v0_1/merged`（mDeBERTa-v3-base，278.2M）；
- Student：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`（107.0M，6 层 / 384 隐层）；
- 数据：`km_v0_1_clean.jsonl`，train 6,003 / development 1,476（5 类）；
- 统一超参：2 epoch、lr 2e-5、max_length 192、T=2.0、alpha=0.7、
  seed 20261201、CUDA fp16；
- 产物：`D:/ShiyuanData/models/km_minilm_aligner_cw_v0_1`（类别加权版，含 metrics.json）。

## Development 指标

| 指标 | 蒸馏（无加权） | 蒸馏（类别加权） | Teacher（aligner v3） | 多任务 MiniLM |
| --- | ---: | ---: | ---: | ---: |
| Accuracy | 0.8388 | **0.8469** | 0.8439 | 0.8277 |
| Macro-F1 | 0.3403 | **0.4789** | 0.4710 | 0.4534 |
| mismatch F1 | 0.0 | **0.6909** | 0.6557 | - |
| partial F1 | 0.0 | 0.0 | 0.0 | - |

类别加权版逐类：

| 标签 | Precision | Recall | F1 |
| --- | ---: | ---: | ---: |
| direct_support | 0.7992 | 0.9067 | 0.8496 |
| partial_support | 0.0 | 0.0 | 0.0 |
| related_only | 0.9011 | 0.8117 | 0.8541 |
| constraint_mismatch | 0.7600 | 0.6333 | 0.6909 |
| uncertain | - | - | - |

混淆矩阵（类别加权，行=金标，列=预测，顺序同上）：

| 金标 \ 预测 | direct | partial | related | mismatch | uncertain |
| --- | ---: | ---: | ---: | ---: | ---: |
| direct_support | 593 | 0 | 60 | 1 | 0 |
| partial_support | 0 | 0 | 6 | 0 | 0 |
| related_only | 142 | 0 | 638 | 5 | 1 |
| constraint_mismatch | 7 | 0 | 4 | 19 | 0 |
| uncertain | 0 | 0 | 0 | 0 | 0 |

## 结论

- 不加权时 Accuracy 接近 teacher，但 Macro-F1 只有 0.3403：6 条 partial 与 30 条
  mismatch 全部被判成 direct/related，稀有类 F1 归零；
- 打开 CE 类别加权后（partial 权重 50.0、mismatch 7.9、uncertain 1,200），
  mismatch F1 从 0 升到 **0.6909**（略高于 teacher 的 0.6557），Macro-F1 0.4789、
  Accuracy 0.8469，均不低于 teacher；耗时 211 s（batch 4 × accum 8）；
- `partial_support` 仍为 0：train 只有 24 条、dev 只有 6 条，加权也无法从 6 个样本
  学到稳定边界；`uncertain` 全数据 0 条，无法训练；
- 结论：类别加权蒸馏把 aligner student 从“不可用”救回到“研究候选”，
  但 partial/uncertain 仍需独立人工数据；该 student 不进入生产，可作为轻量
  aligner 的后续起点；ONNX/量化流程仍以 verifier student 为准。

## 复现

```bash
python -m benchmarks.km_distill --task aligner \
  --teacher D:/ShiyuanData/models/km_a2c_lora_v0_1/merged \
  --student <MiniLMv2 snapshot> \
  --train D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --dev D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --output D:/ShiyuanData/models/km_minilm_aligner_cw_v0_1 \
  --epochs 2 --batch 4 --grad-accum 8 --lr 2e-5 --max-length 192 \
  --class-weights \
  --teacher-cache D:/ShiyuanData/evals/km_v0_1/teacher_probs_aligner.jsonl \
  --teacher-batch 8 --local-files-only
```
