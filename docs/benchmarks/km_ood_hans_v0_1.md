# SourceLoom-KM 域外测试：HANS（MIT）

- 数据集：HANS `heuristics_evaluation_set.jsonl`（30,000 条；entailment /
  non-entailment 各 15,000；3 种启发式各 10,000）；
- 许可证：**MIT**（`tommccoy1/hans` 仓库 README 明确声明）；
- 源文件 SHA256：`15F2DBC5439D15138D8E7AF6A10B202A421A5E0632E7FD4E0126B4295A6BAFCE`；
- 抽样文件 SHA256：`341AE040B764D4A5FEF62CEA527A5354463BC4FC8D1491B1518AD07324E4C407`；
- 抽样：按（标签, 启发式）每组 100 条，共 600 条（3 × 2 × 100），确定性；
- 映射：entailment→`supported`，non-entailment→`insufficient`；
- 标签来源：数据集作者按模板人工构造，记为 `human_verified`，
  `annotator=hans_authors`；不是 SourceLoom 专项人工 Gold；
- 跨 split 检查：与 train 的 40 字 shingle 重叠 **0**（`km_leak_check_ood_v0_1.md`）；
- 合并数据：`km_v0_1_ood.jsonl`（15,159 条），`km_dataset --check` 通过。

## 结果（`supported` 为正类，二分类）

| 模型 | 阈值 0.5 P / R | 95% 精度下最高召回（in-sample） | 该阈值 |
| --- | ---: | ---: | ---: |
| T0 零样本 mDeBERTa | 0.6534 / 0.9867 | 0.0800 | 0.9971 |
| T2-p 微调 | 0.6485 / 0.9900 | 0.3433 | 0.9978 |

- 两个模型在 0.5 阈值上都把大量 non-entailment 判成 supported（约 35% 假阳性），
  说明句法启发式（词重叠、子序列、成分结构）是当前模型的系统性盲区；
- T2-p 在 95% 精度区间比 T0 好（召回 0.343 vs 0.080），但代价是阈值 0.998、
  只覆盖 108/600 条；0.5 阈值附近两者几乎相同；
- 这是 in-sample 阈值扫描，不能当作可迁移阈值；HANS 只有二分类，
  non-entailment 不等于“中立”，因此不报告三分类指标；
- 结论：域外泛化**未通过**。当前模型在词面重叠/语序变化下会把“不相关”当成
  “支持”，与生产所需的 95% 精度相差很远。

## 复现

```bash
curl -L -o hans_eval.jsonl \
  https://raw.githubusercontent.com/tommccoy1/hans/master/heuristics_evaluation_set.jsonl
python -m benchmarks.km_import_hans \
  --source D:/ShiyuanData/evals/km_v0_1/hans_eval.jsonl \
  --out D:/ShiyuanData/evals/km_v0_1/hans_ood.jsonl --per-group 100 \
  --base D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --merged-out D:/ShiyuanData/evals/km_v0_1/km_v0_1_ood.jsonl
python -m benchmarks.km_dataset \
  --check D:/ShiyuanData/evals/km_v0_1/km_v0_1_ood.jsonl
python -m benchmarks.km_leak_check \
  --data D:/ShiyuanData/evals/km_v0_1/km_v0_1_ood.jsonl \
  --splits out_of_domain_test \
  --json D:/ShiyuanData/evals/km_v0_1/leak_check_ood.json \
  --report ../docs/benchmarks/km_leak_check_ood_v0_1.md
python -m benchmarks.km_precision_eval \
  --data D:/ShiyuanData/evals/km_v0_1/km_v0_1_ood.jsonl \
  --model <model> --splits out_of_domain_test --device cuda \
  --json <json> --report <md>
```

报告：`km_precision_t0_ood_v0_1.md`、`km_precision_t2p_ood_v0_1.md`。
