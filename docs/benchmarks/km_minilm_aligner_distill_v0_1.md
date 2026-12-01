# MiniLM 蒸馏：Aligner（5 类，失败）

- Teacher：`D:/ShiyuanData/models/km_a2c_lora_v0_1/merged`（mDeBERTa-v3-base，278.2M）；
- Student：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`（107.0M，6 层 / 384 隐层）；
- 数据：`km_v0_1_clean.jsonl`，train 6,003 / development 1,476（5 类）；
- 超参：2 epoch、batch 2 × grad-accum 16（有效 32）、lr 2e-5、max_length 192、
  T=2.0、alpha=0.7、seed 20261201、CUDA fp16；
- 耗时：1,178.2 s（RTX 3050 Ti 4GB，与用户任务共享 GPU）；
- 产物：`D:/ShiyuanData/models/km_minilm_aligner_v0_1`（含 metrics.json）。

## Development 指标

| 指标 | MiniLM 蒸馏 | Teacher（aligner v3） | 多任务 MiniLM（verifier+aligner） |
| --- | ---: | ---: | ---: |
| Accuracy | 0.8388 | 0.8439 | 0.8277 |
| Macro-F1 | **0.3403** | 0.4710 | 0.4534 |

逐类：

| 标签 | Precision | Recall | F1 |
| --- | ---: | ---: | ---: |
| direct_support | 0.8072 | 0.8960 | 0.8493 |
| partial_support | 0.0 | 0.0 | 0.0 |
| related_only | 0.8763 | 0.8295 | 0.8523 |
| constraint_mismatch | 0.0 | 0.0 | 0.0 |
| uncertain | - | - | - |

混淆矩阵（行=金标，列=预测，顺序同上）：

| 金标 \ 预测 | direct | partial | related | mismatch | uncertain |
| --- | ---: | ---: | ---: | ---: | ---: |
| direct_support | 586 | 0 | 68 | 0 | 0 |
| partial_support | 0 | 0 | 6 | 0 | 0 |
| related_only | 134 | 0 | 652 | 0 | 0 |
| constraint_mismatch | 6 | 6 | 18 | 0 | 0 |
| uncertain | 0 | 0 | 0 | 0 | 0 |

## 结论

- Accuracy 与 teacher 接近（0.8388 vs 0.8439），但 **Macro-F1 从 0.4710 掉到 0.3403**：
  小模型把所有 `partial_support`（6 条）与 `constraint_mismatch`（30 条）都预测成
  direct/related，稀有类 F1 归零；
- 与多任务 MiniLM（0.4534）相比也更差，说明“单任务 + 蒸馏”没有自动解决稀有类；
- 原因不是蒸馏链路错误，而是 (a) 5 类训练数据只有 6,003 条、mismatch 仅 152 条、
  partial 仅 24 条；(b) 当前 `km_distill` 只有 CE + KL，没有类别加权/过采样；
- 该 student 不能作为 aligner 的交付候选；下一步应先做类别加权蒸馏或过采样，
  再比较是否值得；在此之前不进入 ONNX/量化流程。

## 复现

```bash
python -m benchmarks.km_distill --task aligner \
  --teacher D:/ShiyuanData/models/km_a2c_lora_v0_1/merged \
  --student <MiniLMv2 snapshot> \
  --train D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --dev D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --output D:/ShiyuanData/models/km_minilm_aligner_v0_1 \
  --epochs 2 --batch 2 --grad-accum 16 --lr 2e-5 --max-length 192 \
  --teacher-cache D:/ShiyuanData/evals/km_v0_1/teacher_probs_aligner.jsonl \
  --teacher-batch 8 --local-files-only
```
