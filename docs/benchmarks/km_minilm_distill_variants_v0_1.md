# MiniLM Verifier 蒸馏变体对比（Phase C/D）

目标：在 107M MiniLM 上接近 mDeBERTa teacher，同时满足 `supported` 的 95% 精度门禁。
三个变体使用同一 student（`multilingual-MiniLMv2-L6-mnli-xnli`）、同一 seed 与蒸馏损失
（CE + T²·KL，T=2.0，alpha=0.7），只改变 teacher、训练数据与类别加权。

| 变体 | teacher | 训练数据 | 类别加权 | dev Acc / Macro-F1 | frozen Acc / Macro-F1 |
| --- | --- | --- | --- | ---: | ---: |
| MiniLM-T2（原基线） | T2 | km_v0_1（5,675） | 否 | 0.8174 / 0.5766 | 0.622 / 0.4437 |
| MiniLM-T2p | T2-p | verbpair（6,963） | 否 | 0.7415 / 0.4064 | 未评测 |
| **MiniLM-T2p-cw** | T2-p | verbpair（6,963） | 是 | **0.8383 / 0.6138** | **0.686 / 0.5130** |

`supported` 为正类的门禁指标（`km_precision_eval`，in-sample 扫描）：

| 变体 | dev 95% 精度召回 | frozen 95% 精度召回 | dev 阈值→frozen P / R | 独立 claim 95% 召回 | HANS 95% 召回 |
| --- | ---: | ---: | ---: | ---: | ---: |
| MiniLM-T2 | 0.6357 | 0.0057 | 0.8381 / 0.5057 | 0.0952 | 不可达 |
| MiniLM-T2p-cw | 0.5995 | 0.0690 | 0.8854 / 0.4885 | 0.0952 | 0.0067 |

## 结论

- T2-p teacher + 逐字数据 + 类别加权是三者中 **argmax 最好**的学生：
  dev +2.1 Acc / +3.7 Macro-F1，frozen +6.4 Acc / +6.9 Macro-F1；
- 但这没有转化为门禁能力：dev 95% 精度召回反而从 0.636 降到 0.600，
  独立 claim 仍只有 0.095，HANS 只有 0.007；
- 学生的 `supported` 概率分布过平（0.5 阈值下几乎不判正），且 PR 排序在
  独立/域外样本上很差；温度缩放是单调变换，无法改变 PR 曲线，因此不能靠校准修复；
- 结论：MiniLM 学生仍不能作为 verifier 交付候选；保留 T2p-cw 作为“最佳 argmax
  轻量学生”研究产物，ONNX/量化与生产门禁继续以 mDeBERTa 结论为准。

## 复现

```bash
python -m benchmarks.km_distill --task verifier \
  --teacher D:/ShiyuanData/models/km_t2p_lora_v0_1/merged \
  --student <MiniLMv2 snapshot> \
  --train D:/ShiyuanData/evals/km_v0_1/km_v0_1_verbpair.jsonl \
  --dev D:/ShiyuanData/evals/km_v0_1/km_v0_1_verbpair.jsonl \
  --output D:/ShiyuanData/models/km_minilm_verifier_t2p_cw_v0_1 \
  --epochs 1 --batch 4 --grad-accum 8 --lr 2e-5 --max-length 192 --class-weights \
  --teacher-cache D:/ShiyuanData/evals/km_v0_1/teacher_probs_t2p.jsonl \
  --local-files-only
```

报告：`km_precision_minilm_v0_1.md`、`km_precision_minilm_t2p_cw_v0_1.md`、
`km_minilm_t2p_cw_frozen_v0_1.md`、`km_precision_minilm_t2p_cw_controlled_v0_1.md`、
`km_precision_minilm_t2p_cw_ood_v0_1.md`。
