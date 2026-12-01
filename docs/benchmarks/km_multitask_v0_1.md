# SourceLoom-KM 多任务消融（Phase C）

同一训练循环、超参、数据与评测口径下，比较单任务单头与共享编码器双头：

- 模型：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`（107M），全参数训练；
- train：verifier 5,675 / aligner 6,003；dev：verifier 909 / aligner 1,486；
- 2 epoch、batch 32、lr 2e-5、max_length 256、逆频率类别权重、seed 20261201；
- 多任务每步交替一个任务的一个 batch，共享编码器更新；
- 按各任务 Macro-F1 均值保存最佳检查点（两个单任务组也只有 2 个 epoch，避免早停差异）。

| 训练方式 | verifier Acc / Macro-F1 | aligner Acc / Macro-F1 | 训练耗时 |
| --- | ---: | ---: | ---: |
| 只训 verifier | **0.8383 / 0.6135**（epoch 1） | - | 229.2 s |
| 只训 aligner | - | 0.7934 / 0.4048（epoch 2） | 111.3 s |
| 共享编码器双任务 | **0.8471 / 0.6184**（epoch 2） | **0.8277 / 0.4534**（epoch 2） | **145.2 s** |

## 结论

- 多任务在两个任务上都优于各自的单任务训练：verifier Macro-F1 +0.0049、
  aligner +0.0486（Acc +0.0343），且总训练时间约为两个单任务之和的 43%；
- 提升幅度对 verifier 很小（0.6135 → 0.6184），不能据此认为多任务解决类别不均衡；
- aligner 的 `partial_support` / `uncertain` 在 dev 中仅 6 / 0 条，提升主要来自
  direct/related/mismatch 三类，稀有类仍不可用；
- 训练 2 epoch 后单任务 verifier 在第 2 epoch 已回落（0.6135 → 0.6064），
  多任务仍在上升（0.6050 → 0.6184），提示共享信号有轻微正则效果，但样本只有 2 个 epoch；
- 仍低于 mDeBERTa aligner v3（0.8439 / 0.4710）与 T2 verifier（0.9153 / 0.6741），
  本表只用于“单任务 vs 多任务”的消融，不代表生产可用。

## 限制

- dev 标签是规则/弱标注，不是人工 Gold；`ambiguous` 在 dev 中 0 条，Macro-F1 含一个空类；
- 单任务与多任务都未调参，epoch 数固定为 2，best epoch 选择方式一致；
- MiniLM 结果不能外推到 mDeBERTa；4GB 显存下 mDeBERTa 全参数多任务未尝试（与 T3 同一瓶颈）。

复现：

```powershell
cd core
python -m benchmarks.km_multitask --task-list verifier --class-weights `
  --json D:/ShiyuanData/evals/km_v0_1/multi_verifier.json
python -m benchmarks.km_multitask --task-list aligner --class-weights `
  --json D:/ShiyuanData/evals/km_v0_1/multi_aligner.json
python -m benchmarks.km_multitask --task-list verifier,aligner --class-weights `
  --json D:/ShiyuanData/evals/km_v0_1/multi_both.json
```
