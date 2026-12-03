# SourceLoom-KM v0.1 Kaggle T4 实跑结果（2026-12-03）

数据来源：用户上传的 `archive.zip`（21 MB，85 个文件）；解压到
`D:/ShiyuanData/kaggle_results/archive/`。所有数字均取自
`results/*.json`、`models/*/metrics.json`、`models/*/trainer_log.json`、
`run_manifest.jsonl` 与 `logs/*.log`，未做任何补算或估计。

- 环境：Kaggle T4 ×2，`transformers 4.46.3`、`torch 2.11.0+cu130`；
- 数据：`km_v0_1_verbpair.jsonl`（train 12,966 / dev 2,395 / frozen 500）；
- 人工 Gold：verifier 300、aligner 250（`human_verified`，来自 dev 子集）；
- 结论：**Phase F 仍未通过**（`phase_f_gate.json` → `not_production`）。

## 1. 阶段耗时：单卡修复生效

| 阶段 | 耗时 | 备注 |
| --- | ---: | --- |
| preflight（2 步 + 保存 + ONNX） | 61 s | 通过 |
| ins2 LoRA（1 epoch / 192 / 6,963 行） | 149 s | 435 step，峰值 2.7 GB |
| T3 全参数（3 epoch / 384 / 6,963 行） | **778 s** | 651 step，约 **1.17 s/step**，峰值 8.1 GB |
| aligner LoRA（3 epoch / 128） | 332 s | 1,125 step |
| aligner 全参数（1 epoch / 128） | 334 s | 375 step，Adafactor + checkpointing |
| ONNX T3 / aligner | 352 / 353 s | 含 4 档变体 |
| 词嵌入 FP16 T3 / aligner | 204 / 171 s | 两次导出 |

上一轮 T3 是 324 step / 156 min / 28.7 s/step；本轮同样数据量 1.17 s/step，
**约 24 倍步速提升**，根因（`n_gpu>1` 触发 `nn.DataParallel`）已确认修复。

### 1.1 吞吐 benchmark（20 步，`results/benchmark.json`）

| 配置 | samples/s | 峰值显存 |
| --- | ---: | ---: |
| 单卡 b4 × a8 + checkpointing | 14.13 | 5,364 MB |
| 单卡 b8 × a4 无 checkpointing | **20.25** | 8,133 MB |
| DDP2 b4 × a4 无 checkpointing | 20.58 | 7,417 MB |

按“只接受单卡、至少快 15%”策略选 `b8 × a4`：比基线快 43%，DDP 只多 1.6%
却要双卡通信，未采用。

## 2. 标签覆盖：三个类根本没有训练样本

| 任务 | split | 各类样本数 |
| --- | --- | --- |
| verifier | train | supported 2,912 / contradicted 2,891 / insufficient 1,160 / **ambiguous 0** |
| verifier | development | 387 / 371 / 151 / **0** |
| verifier | frozen_test | 174 / 164 / 162 / **0** |
| verifier | 人工 Gold | 106 / 99 / 89 / **6** |
| aligner | train | direct 2,906 / related 2,921 / mismatch 152 / partial 24 / **uncertain 0** |
| aligner | development | 660 / 790 / 30 / 6 / **0** |
| aligner | 人工 Gold | 100 / 80 / 53 / 15 / **2** |

直接后果：

- verifier 的 `ambiguous` 只在 Gold 里有 6 条，训练/dev 都是 0 → 模型不可能预测该类；
  任何“四分类”指标里的 `macro_f1=0.6757` 都是被这个空类摊薄的，真实可用指标是
  `macro_f1_present=0.9010`；
- aligner 的 `uncertain` 训练 0 条，`partial_support` 训练仅 24 条 → Gold 上两类召回必然为 0；
- 训练时的类别权重按“缺失类按 1 条算”得到 partial 50×、uncertain 1200×，
  在样本数为 0/24 时只会放大噪声，不能替代数据。

## 3. Verifier：dev 在涨，Gold 不动

| 模型 | dev（909）Acc | dev Macro-F1(有样本类) | frozen（500）Acc | Gold（300）Acc |
| --- | ---: | ---: | ---: | ---: |
| T0 零样本 | 0.8680 | 0.8485 | 0.8180 | 0.7933* |
| ins2 LoRA | 0.9065 | 0.8903 | 0.8080 | 0.7967 |
| T3 全参数 384/3ep | **0.9175** | **0.9010** | **0.8240** | 0.8000 |

\* T0 的 Gold 数字沿用上一轮同配置报告，用于对照；本轮只重跑了 T3/ins2 的 Gold。

- dev 比上一轮 T3（128/1ep）的 0.9131 只高 0.4 pt，Gold 完全持平（0.8000），
  且 insufficient 召回从 0.6067 降到 0.5618；
- **继续加长度/加 epoch 不是有效杠杆**：train loss 降到 0.06，eval loss 从 0.3126
  升到 0.4459，典型过拟合，但 Gold 指标没有变好。

### 3.1 Gold 混淆矩阵（T3 384，argmax）

```text
             pred S  pred C  pred I  pred A
gold S          99       4       3       0
gold C           7      91       1       0
gold I          19      20      50       0
gold A           3       3       0       0
```

分领域：

| 领域 | n | Acc | Macro-F1(有样本类) | 主要问题 |
| --- | ---: | ---: | ---: | --- |
| controlled | 44 | 0.7045 | 0.5786 | insufficient 召回 0.1429（7 条只对 1 条） |
| multi_nli | 154 | 0.7532 | 0.5763 | insufficient 59 条里 40 条被判成 supported/contradicted |
| wikipedia | 102 | 0.9118 | 0.6295 | 主要错在 insufficient→supported |

### 3.2 95% 精度门禁（`phase_f_gate.json`）

阈值在 dev（349 条，已剔除 Gold 文档）上选，再迁移到 Gold：

| 口径 | 阈值 | Precision | Recall | Wilson 95% 下界 | 行数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 合并 frozen（500 SNLI + 300 Gold） | 0.99756 | 0.9163 | 0.7429 | 0.8730 | 800 |
| **仅人工 Gold（300）** | 0.99756 | **0.8505** | 0.8585 | **0.7708** | 300 |
| Gold，阈值 0.95 | 0.95 | 0.7951 | 0.9151 | 0.7150 | 300 |
| Gold，阈值 0.99 | 0.99 | 0.8103 | 0.8868 | 0.7295 | 300 |

- 目标 0.95，最好口径 0.8505，Wilson 下界 0.7708 → **未通过**；
- 合并口径的 0.9163 被 500 条 SNLI（较易）抬高，不能当门禁依据；
  本次已把门禁 cell 改为**只在 300 条人工 Gold 上算**，并同时记录合并口径；
- 集成策略（T0 + T3，`results/ensemble_gold.json`，合并 800 条）最高 P 0.9346、
  Wilson 下界 0.8932，同样不达标。

## 4. Aligner：partial / uncertain 完全不可用

| 模型 | dev（1,486）Acc | dev Macro-F1(有样本类) | Gold（250）Acc | Gold Macro-F1(有样本类) |
| --- | ---: | ---: | ---: | ---: |
| a2 LoRA 3ep | 0.8809 | 0.6329 | — | — |
| a3 全参数 1ep | **0.8984** | **0.6667** | 0.8000 | 0.4824 |

Gold 分领域：cmrc2018 n=138 Acc 0.8696；squad_v2 n=112 Acc 0.7143。

| 类 | Gold 条数 | Precision | Recall | 主要去向 |
| --- | ---: | ---: | ---: | --- |
| direct_support | 100 | 0.8288 | 0.9200 | — |
| partial_support | 15 | 0.0 | **0.0** | 8 → direct，7 → related |
| related_only | 80 | 0.7290 | 0.9750 | — |
| constraint_mismatch | 53 | 0.9375 | 0.5660 | 9 → direct，14 → related |
| uncertain | 2 | 0.0 | **0.0** | 1 → related，1 → mismatch |

`squad_v2` 的 `constraint_mismatch` 召回只有 0.2083（24 条里对 5 条），
说明“约束不匹配”主要靠 direct/related 两类的表面相似性在撑，细粒度约束没学到。

## 5. 部署：FP32 可用、INT8 不可用、FP16 图 CPU 不支持

`results/onnx_t3.json` / `onnx_a3.json`（CPU EP，batch 1，T3 384 / aligner 128）：

| 变体 | 体积 | T3 P50 | aligner P50 | 与 PyTorch 一致率 | T3 Acc | aligner Acc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PyTorch fp32（GPU） | 2.23 GB | 118 ms | 151 ms | — | 0.920 | 0.900 |
| ONNX FP32 | 1.116 GB | 595 ms | 174 ms | 1.00 | 0.920 | 0.900 |
| ONNX FP16 | — | 加载失败 | 加载失败 | — | — | — |
| ONNX INT8 动态 | 339 MB | 608 ms | 166 ms | 0.76 | 0.747 | 0.590 |
| ONNX INT8 选择性 | 917 MB | 603 ms | 179 ms | 0.74 | 0.730 | 0.620 |
| ONNX INT8 静态 QDQ | — | 失败 | 失败 | — | — | — |
| 词嵌入 FP16（T3） | 731 MB | 604 ms | — | 1.00 | 0.920 | — |

- **INT8 不可用**：体积降到 339 MB，但一致率 0.74–0.76、准确率掉 17–31 pt，
  且 CPU 延迟没有改善（608 ms vs 595 ms）；
- **FP16 图**在 CPU EP 上直接加载失败（`tensor(float16)` 类型不匹配），属预期限制；
- **词嵌入 FP16 是唯一无损压缩**：1.116 GB → 731 MB，预测完全一致，延迟不变
  （CPU 受计算而非带宽限制）；
- **静态 QDQ 失败原因已定位**：导出图剪掉了未使用的 `token_type_ids`，校准数据却仍塞三个键，
  `quantize_static` 报 `Invalid input name: token_type_ids`；已在
  `km_onnx_bench._int8_static` 中按图输入名过滤校准数据（新增 `_input_names` 与单测）；
- **`embedfp16_a3.json` 是无效结果**：Notebook 调用漏了 `--task aligner`，脚本按 verifier
  四分类映射评测 aligner 模型，得 Acc 0.4067 无意义；Notebook 已补参数，需在 Kaggle 重跑
  （约 3 分钟）。

## 6. 数据审计信号

- `results/gold_debug/report.md`：`km_dataset` 审计 `校验：失败`，把 Gold 并入后报
  `doc_leak 251 / family_leak 179`（仅 Gold V）、`480 / 408`（Gold V + A）；
  单独审计 BASE 与 GOLD_V、GOLD_A 均为 `ok=true`；
- 原因：Gold 是用 `km_dev_000…` 新 id 从 dev 原文重写的 claim，doc_id/family_id
  仍是 rice/trial/pump 等 dev 文档；按 id 去重抓不到文档级重叠；
- 实际评测文件 `km_eval_gold_verifier_clean.jsonl` 的 dev（349 条）与 Gold 文档重叠为 **0**，
  因此**阈值选择本身没有被 Gold 污染**，但“Gold 是独立冻结集”仍不成立；
- `frozen_test` 的 500 条是 SNLI 原始人工标签，不是 SourceLoom 专项人工 Gold。

## 7. 失败案例（T3 384，Gold）

1. **数值矛盾漏判**（contradicted → supported，P=0.9985）
   - 原文：“第二套人民币和第一套人民币折合比率为1：10000。”
   - claim：“第二套人民币和第一套人民币折合比率为1：1000。”
2. **insufficient 被判成 supported**（P=0.9991）
   - 原文：“总面积3.32万平方公里，占全省陆地面积的99.7％。”
   - claim：“海南岛陆地面积是3.32万平方公里，在全省陆地面积中占到99.7%。”
   （主体未在原文出现，属不可判定，但模型按字面重合给了满分）
3. **抽取式复述被拒**（supported → not_supported，P=0.4367，controlled）
   - 原文：“A 品种平均亩产 620 公斤，B 品种平均亩产 580 公斤……”
   - claim：“B 品种平均亩产 580 公斤。”
4. **ambiguous 从未被预测**（6 条全部落在 supported/contradicted）
   - 例：原文 “Employers are still driving, and that's all that counts.”
     claim “Employers have continued to operate motor vehicles…” → P=0.999

## 8. 结论与下一步

**结论**

- 单卡修复 + b8×a4 + 最佳 checkpoint：T3 从 156 min 降到 13 min，显存 8.1 GB 可控；
- 质量上 T3 相对 T0 只在 dev 上 +5 pt，Gold 上 0.80 vs 0.79，**没有实质突破**；
- 95% 精度门禁最好 0.8505（Wilson 0.7708），**Phase F 维持 `not_production`**；
- Aligner 的 partial/uncertain 召回为 0，不能对外宣称五分类能力；
- 部署侧只有 FP32 ONNX 与词嵌入 FP16 可用；INT8 当前版本不可用。

**下一步（按收益排序，均需真实数据/实测）**

1. 补类：verifier `ambiguous`、aligner `uncertain`/`partial_support` 各补 ≥100 条训练样本
   （规则/对比构造 + 人工复核）；在补齐前，对外只暴露三类 + “不确定”兜底，不报四/五分类指标；
2. 修 controlled 域的 insufficient 召回（当前 0.1429）：用已有
   `km_build_numeric_conflicts` 增补数值/否定/主体替换的困难负样本，只进 train；
3. 静态 QDQ 重跑（代码已修）；若仍掉点，部署方案固定为 FP32 ONNX（1.1 GB）
   或词嵌入 FP16（731 MB），不再尝试动态 INT8；
4. 建真正的独立冻结集：从 train/dev 之外的文档抽 200–400 条人工标注，替换当前
   “dev 子集 Gold”，再复算门禁；
5. 复跑 `embed_fp16_aligner`（Notebook 已补 `--task aligner`），拿到合法数字后再写部署结论。

**未验证 / 不得声称**

- 四分类（含 ambiguous）与五分类（含 uncertain）能力；
- 95% 精度达标；
- INT8 / FP16 ONNX 可用于生产；
- 独立冻结集上的泛化。
