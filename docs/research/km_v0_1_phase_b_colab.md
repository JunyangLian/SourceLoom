# SourceLoom-KM v0.1 Phase B：Colab 全参数训练说明

> 目的：在 Colab GPU 上跑 Verifier 与 Aligner 的 T1/T2/T3 对照，不在本地伪造训练结果。  
> 数据：`km_v0_1_verbpair.jsonl`（15,861 条，T2-p/ins2/T3 主线用）与
> `km_v0_1.jsonl`（14,573 条；verifier 7,084 / aligner 7,489；含公开 NLI 人工标签、
> 中文维基 `llm_verified` 与 CMRC/SQuAD2 规则标签）。  
> 脚本：`core/benchmarks/km_train.py`、`km_eval.py`、`km_dataset.py`。  
> 可直接在 Colab 打开的入口：`docs/research/km_v0_1_colab_runbook.ipynb`（**尚未执行**）。
> Kaggle T4 ×2 入口：`docs/research/km_v0_1_kaggle_runbook.ipynb`（单卡优先；
> 自动定位 `/kaggle/input/` 私有 Dataset、校验 SHA256、分阶段 checkpoint/续训/日志）。
> 2026-12-03 v2：单卡显式绑定（避免 DataParallel）、fp32 加载、best checkpoint、
> ONNX 设备/dynamo 修复、分阶段私有 Dataset 持久化；操作见
> `D:/ShiyuanData/kaggle_upload/操作指南.md`。
>
> **2026-12-02 执行顺序（用户决策）**：人工 Gold 已回收（300 verifier / 250 aligner，
> `km_gold_verifier.jsonl`、`km_gold_aligner.jsonl`，`human_verified`），可直接上传
> Colab；本地不再跑训练。Notebook 已同步 ins2、T3(384)、Aligner T3(128)、Gold 评测与
> 词嵌入 FP16 的现成命令。Gold 门禁结果（未达 0.95）见
> `docs/benchmarks/km_gold_verifier_v0_1.md`、`km_gold_aligner_v0_1.md`。
>
> **Colab 硬件**：优先 **T4 16 GB**；CPU 只适合评测；**v5e-1 TPU 不适用**（本仓库是
> PyTorch/Transformers + HF Trainer，没有 XLA 改造）。上传清单：
> `SourceLoom.bundle`、`km_v0_1_verbpair.jsonl`、`km_v0_1_clean.jsonl`、
> `km_gold_verifier.jsonl`、`km_gold_aligner.jsonl`、`SHA256SUMS.txt`
> （已生成在 `D:/ShiyuanData/colab_upload/`）。
>
> **Gold 方法学**：300/250 来自 development 子集，行级留出但文档/家族与 dev 重叠，
> 不是独立冻结集；Colab 调阈值前必须把同批 id 从 dev 剔除（Notebook 已加该步骤），
> 否则会自污染。

## 一、训练前检查

- 上传前先记录数据哈希（`sha256sum km_v0_1.jsonl` 或 `Get-FileHash`），并把哈希写进训练记录；
- 数据清单见 `docs/benchmarks/km_data_v0_1.md`；
- 44 条中文独立集只是 development 诊断，不能当最终盲测；
- frozen_test 是 SNLI 原始人工标签（英文），不是 SourceLoom 专项人工 Gold；
- 不上传任何用户私人文件；只上传合成/公开许可数据与本仓库脚本。

## 二、Colab 单元

### 1. 环境

```python
!nvidia-smi
!git clone https://github.com/JunyangLian/SourceLoom.git
%cd SourceLoom/core
!pip install -q "transformers==4.46.3" datasets peft onnx onnxruntime
```

### 2. 上传数据

把 `km_v0_1.jsonl` 上传到 `/content/km_v0_1.jsonl`（约 14.8 MB），或挂载 Drive：

```python
from google.colab import drive
drive.mount('/content/drive')
DATA = "/content/drive/MyDrive/SourceLoom/km_v0_1.jsonl"
```

复现 T2-p 还需上传 `aligner_qa.jsonl`（约 11 MB，规则生成的 CMRC2018/SQuAD2
aligner 记录），路径示例 `/content/drive/MyDrive/SourceLoom/aligner_qa.jsonl`。
两份文件都不含用户私人数据。

### 3. T0 基线（训练前必须跑）

```bash
python -m benchmarks.km_eval \
  --data /content/km_v0_1.jsonl --split frozen_test \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --json /content/t0_frozen.json
```

记录 Accuracy、Macro-F1、混淆矩阵；T0 使用模型原生 3 类 NLI 头。

### 4. T1 冻结 Encoder

```bash
python -m benchmarks.km_train --task verifier --mode freeze \
  --train /content/km_v0_1.jsonl --dev /content/km_v0_1.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_t1 --epochs 3 --batch 8 --grad-accum 4 \
  --lr 1e-4 --max-length 384 --seed 20261201
```

### 5. T2 LoRA

```bash
python -m benchmarks.km_train --task verifier --mode lora \
  --train /content/km_v0_1.jsonl --dev /content/km_v0_1.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_t2 --epochs 3 --batch 8 --grad-accum 4 \
  --lr 2e-4 --max-length 384 --seed 20261201
```

LoRA 需要先 `merge_and_unload` 再导出 ONNX；脚本会跳过 LoRA 的直接导出。

### 5.1 T2-p：等量逐字/近复制对照（研究基线）

本地 T2 在独立 claim 上召回偏低（95% 精度下 0.238）。T2-p 从 aligner 的
`direct_support` train 记录构造同句逐字正例，并为含数字的句子生成“改一个数字”的
contradicted 对照，保证等量（本地 644/644）。增强只进 train，dev/frozen 不变。

```bash
# 需要额外上传 aligner_qa.jsonl（约 11 MB，CMRC2018/SQuAD2 规则数据）
python -m benchmarks.km_build_verbatim \
  --aligner /content/aligner_qa.jsonl --base /content/km_v0_1.jsonl \
  --limit-zh 1000 --limit-en 400 --paired-contradicted --require-pair \
  --out /content/verbatim_paired.jsonl \
  --merged-out /content/km_v0_1_verbpair.jsonl
python -m benchmarks.km_train --task verifier --mode lora \
  --train /content/km_v0_1_verbpair.jsonl --dev /content/km_v0_1_verbpair.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_t2p --epochs 3 --batch 8 --grad-accum 4 \
  --lr 2e-4 --max-length 384 --seed 20261201 --save-steps 100 --merge-lora
python -m benchmarks.km_eval --data /content/km_v0_1_verbpair.jsonl \
  --split development --model /content/km_t2p/merged --json /content/t2p_dev.json
python -m benchmarks.km_precision_eval --data /content/km_v0_1_verbpair.jsonl \
  --model /content/km_t2p/merged --splits development,frozen_test \
  --json /content/precision_t2p.json --report /content/precision_t2p.md
```

本地结果（研究基线，非生产，两个 seed）：dev 0.9153/0.9098、frozen 0.814/0.816；
独立 claim 0.5 阈值 P 0.7407/0.7143、R 0.9524；dev 阈值迁移 frozen P 0.9424/0.9459
（仍 <0.95）；独立 95% 召回 0.429/0.238、HANS 0.343/0.213，提升不稳定。
dev 0.97 只有 seed1 过线，seed2 需 0.98（frozen 0.9823、召回 0.638）。
T2-p 只替代 T2 作为后续对照起点，不改变“未达门禁”的结论。

### 6. T3 全参数（主线）

```bash
python -m benchmarks.km_train --task verifier --mode full \
  --train /content/km_v0_1.jsonl --dev /content/km_v0_1.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_t3 --epochs 3 --batch 8 --grad-accum 4 \
  --lr 2e-5 --max-length 384 --seed 20261201 --export-onnx
```

显存不足时降 `--batch 4 --grad-accum 8`；保持有效 batch 32。
4GB 本地实测：`--batch 1 --gradient-checkpointing --optim adafactor` 峰值 3.62 GB、
5 步跑通，但约 13 s/step（单 epoch 约 25 h），只适合验证可行性；
正式 T3 仍需 Colab（16 GB 级 GPU）。

2026-12-02 全量 T3 实测（train 6,963，435 步）：

| 配置 | 结果 |
| --- | --- |
| 192 长度、fp16、batch 1×16 | 13 步后中止：显存逼近 4 GB 触发 WDDM 分页，步时 50–114 s，推算约 7 h/epoch |
| **128 长度、fp16、batch 2×8** | **19.2 分钟跑完，峰值 3,629 MB**；dev Acc 0.9021 / Macro-F1 0.663，frozen 0.8220 / 0.6145 |

128 长度命令（本地已验证，`--save-steps` 取大值可避免在剩余 4 GB 磁盘上写 checkpoint）：

```bash
python -m benchmarks.km_train --task verifier --mode full \
  --train D:/ShiyuanData/evals/km_v0_1/km_v0_1_verbpair.jsonl \
  --dev D:/ShiyuanData/evals/km_v0_1/km_v0_1_verbpair.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --cache D:/ShiyuanData/models --local-files-only \
  --output D:/ShiyuanData/models/km_t3_full128_v0_1 \
  --epochs 1 --batch 2 --grad-accum 8 --lr 2e-5 --max-length 128 \
  --seed 20261201 --gradient-checkpointing --optim adafactor --save-steps 10000
```

全量 T3 在 dev 0.97 阈值迁移 frozen 为 P 0.9593 / R 0.6782（Wilson 0.9084），
T0+T3 的 max 集成 0.9737 / 0.6379（Wilson 0.9255），仍低于统计门槛；
1 epoch / 128 长度只是本地可行配置，不能替代 Colab 的 384 长度多 epoch 训练。
评测该模型时 `km_eval` / `km_precision_eval` / `km_advisory_eval` 都要加
`--max-length 128`，否则训练与评测的长度分布不一致。
192 及以上长度仍应只在 Colab 跑。

本地已补一个 **T3 pilot**（不是收敛结果）：从 `km_v0_1_verbpair.jsonl` 分层抽
1,999 条 verifier train，dev/frozen 不变，LoRA 与全参数都跑 1 epoch、124 步。
LoRA dev 0.8680 / frozen 0.8280，全参数 dev 0.8537 / frozen 0.8160；LoRA 在 dev
最佳阈值迁移 frozen 的精度 0.9531，全参数 0.9412（未过 0.95）。同数据同步数下
全参数没有收益，且两者都低于全量 T2-p（dev 0.9153），说明数据量比训练模式更关键。
该 pilot 只用于决定是否值得在 Colab 跑 T3，不作为 Phase B 最终结论。

### 6.1 Aligner（五分类，独立 Encoder）

Aligner 没有 frozen_test，先在 development 上对照；人工 Gold 补齐后再做冻结验收。

```bash
python -m benchmarks.km_train --task aligner --mode lora \
  --train /content/km_v0_1.jsonl --dev /content/km_v0_1.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_a2 --epochs 3 --batch 8 --grad-accum 4 \
  --lr 2e-4 --max-length 256 --seed 20261201 --class-weights
python -m benchmarks.km_train --task aligner --mode full \
  --train /content/km_v0_1.jsonl --dev /content/km_v0_1.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_a3 --epochs 3 --batch 8 --grad-accum 4 \
  --lr 2e-5 --max-length 256 --seed 20261201 --class-weights --export-onnx
python -m benchmarks.km_eval --task aligner \
  --data /content/km_v0_1.jsonl --split development \
  --model /content/km_a3 --json /content/a3_dev.json
```

注意：aligner 训练与推理只使用 `query` 与候选知识 `claim`（对应
`query_constraints.align_atom`），不把长证据拼进模型输入；本地 v1 拼接证据后被截断，
dev 只有 0.5681 / 0.2304，已改为纯 query–atom 并用 `--class-weights` 重训。

注意：`partial_support` 仅 30 条、`constraint_mismatch` 182 条，五类严重不均衡，
混淆矩阵必须逐类报告，不能用总体 Accuracy 代替。

### 6.2 MiniLM 蒸馏（verifier / aligner）

teacher 用已训好的 mDeBERTa（本地 T2/T2-p/aligner v3），student 为
`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`（107M）。teacher 软标签缓存到
JSONL，训练时只加载 student。

```bash
# verifier：teacher 可换成 T2-p
python -m benchmarks.km_distill --task verifier \
  --teacher /content/km_t2p/merged --train /content/km_v0_1_verbpair.jsonl \
  --dev /content/km_v0_1_verbpair.jsonl \
  --output /content/km_minilm_verifier --epochs 1 --batch 4 --grad-accum 8 \
  --lr 2e-5 --max-length 192 --teacher-cache /content/teacher_probs.jsonl

# aligner：5 类，query–claim 输入
python -m benchmarks.km_distill --task aligner \
  --teacher /content/km_a3 --train /content/km_v0_1.jsonl \
  --dev /content/km_v0_1.jsonl \
  --output /content/km_minilm_aligner --epochs 2 --batch 4 --grad-accum 8 \
  --lr 2e-5 --max-length 192 --class-weights \
  --teacher-cache /content/teacher_probs_aligner.jsonl
```

本地 aligner 蒸馏：无加权 Macro-F1 0.3403；类别加权后 0.4789（mismatch F1 0.6909，
partial 仍 0），说明类别加权是必要项。

注意：`km_distill` 目前只支持 CE + KL 蒸馏，不包含 hidden-state 对齐；若 student
仍明显低于 teacher，应优先检查蒸馏轮数/学习率，而不是直接上 QAT。

### 6.3 Aligner 排序学习（LTR，Phase C）

同一 query 下给候选 claim 排序；标签序 direct 3 > partial 2 > related 1 >
mismatch 0。`--pair-weights --weight-mode boost` 只提升稀有标签对权重，不压低多数对。

```bash
python -m benchmarks.km_rank \
  --data /content/km_v0_1.jsonl --cache /content/hf \
  --epochs 2 --groups-per-step 8 --lr 2e-5 --max-length 128 \
  --pair-weights --weight-mode boost --device cuda \
  --output /content/km_ranker --json /content/ranker.json \
  --report /content/ranker.md
```

本地结果（CPU，规则标签 dev 567 组，两个 seed 20261201/20261202）：
pairwise 0.9402 / 0.9273、NDCG@3 0.9841 / 0.9824、direct>related 0.9464 / 0.9411、
related>mismatch 0.7692 / 0.5769。整体优于原 LTR，但 mismatch 排序方差大，
不能稳定超过 aligner v3 的 0.7692，暂不采纳为生产重排器；
`balance` 模式会压低多数对，不要使用。仍缺人工 Gold 与 aligner 冻结集。

### 6.4 ins2：Insufficient 2× 采样（当前最佳点估计配方）

T2-p 的 frozen 阈值迁移精度是 0.9424 / 0.9459，过不了 0.95。把 insufficient 的采样
频率提高 2 倍（不加类别权重），其余超参与 T2-p 相同：

```bash
python -m benchmarks.km_train --task verifier --mode lora \
  --train /content/km_v0_1_verbpair.jsonl --dev /content/km_v0_1_verbpair.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_ins2 --epochs 1 --batch 1 --grad-accum 16 \
  --lr 2e-4 --max-length 192 --seed 20261201 \
  --sampler-boost-label insufficient --sampler-boost-factor 2 \
  --fp32 --merge-lora
```

本地 3 seed 结果（dev 调阈值 → frozen）：

| dev 目标 | seed1 | seed2 | seed3 | 说明 |
| ---: | ---: | ---: | ---: | --- |
| 0.95 | 0.9549 / 0.7299 | 0.9500 / 0.7644 | 0.9342 / 0.8161 | 2/3 过点估计 |
| 0.97 | 0.9813 / 0.6034 | 0.9821 / 0.6322 | 0.9752 / 0.6782 | 3/3 过点估计 |

- 推荐在 Colab 上按 **dev 0.97** 选阈值，再报告 frozen 的 P/R 与 Wilson 下界；
- Wilson 下界目前只有 0.929–0.937，每个 seed 仍有 2–3 个高置信过度蕴含错误，
  **不能宣称统计上达到 95%**；
- 离线/无网环境合并 LoRA 时加 `--local-files-only`，并设置
  `HF_HUB_OFFLINE=1`，否则 `PeftModel.from_pretrained` 会反复重试下载 base model。

### 7. 训练后评测

```bash
python -m benchmarks.km_eval \
  --data /content/km_v0_1.jsonl --split development \
  --model /content/km_t3 --json /content/t3_dev.json
python -m benchmarks.km_eval \
  --data /content/km_v0_1.jsonl --split frozen_test \
  --model /content/km_t3 --json /content/t3_frozen.json
```

`km_eval` 会按模型 `id2label` 自动映射 3 类/4 类头。

95% 精度门禁不能只看 `km_eval` 的 Accuracy。用 `km_precision_eval` 做 PR 扫描与
dev→frozen 阈值迁移，并用 `--rows-out` 留下逐行 `label/prob/pred` 供失败案例复盘：

```bash
python -m benchmarks.km_precision_eval \
  --data /content/km_v0_1_verbpair.jsonl --model /content/km_t3 \
  --splits development,frozen_test \
  --rows-out /content/t3_rows.jsonl \
  --json /content/precision_t3.json --report /content/precision_t3.md
```

零样本 T0 也要生成一份同数据、同 split 的 `--rows-out`，才能做集成：

```bash
python -m benchmarks.km_precision_eval \
  --data /content/km_v0_1_verbpair.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --splits development,frozen_test \
  --rows-out /content/t0_rows.jsonl --json /content/precision_t0.json
python -m benchmarks.km_ensemble_eval \
  --t0-rows /content/t0_rows.jsonl --t2p-rows /content/t3_rows.jsonl \
  --target 0.95 --json /content/ensemble.json --report /content/ensemble.md
```

`km_ensemble_eval` 在 development 上按策略（`t0/t2p/min/max/avg`）选阈值，
再报告 frozen 的 P/R 与 Wilson 95% 下界。本地经验：`max` 的点估计能到
0.9531/0.7011，但 Wilson 下界只有 0.9015，因此**点估计过线不等于统计证明**
（见 `km_ensemble_gate_v0_1.md`）。

## 三、必须记录

- 模型、数据 SHA256、超参数、种子、设备、步数、耗时；
- T0/T1/T2/T3 的 dev 与 frozen 指标、混淆矩阵；
- 失败案例与阈值校准（只在 dev 调）；
- 跨 split 40 字 shingle 泄漏检查（`km_leak_check`），以及剔除重叠后的复核；
- 95% 精度门禁：`km_precision_eval` 的 PR 扫描、dev→frozen 阈值迁移与精度余量；
- **精度点估计 + Wilson 95% 下界同时报告**；下界未过 0.95 时不得写“达到 95%”；
- ONNX 体积、CPU P50/P95、RSS；INT8 必须单独验证，不能沿用 v0.7 结论。

## 四、本地 smoke test（已完成）

用 16 条 train + 8 条 dev、CPU、冻结 Encoder、2 步跑通训练/评测/保存链路；
smoke 指标没有意义，不作为训练效果。确认脚本 API 可用后，正式训练在 Colab 进行。

## 五、当前限制

- 本地已完成 verifier T1/T2（RTX 3050 Ti 4GB）：T1 dev 0.8812/0.6443、frozen 0.818/0.611；
  T2 dev 0.9153/0.6741、frozen 0.81/0.605；
- **全量 T3 全参数（128 长度、1 epoch、fp16）**：19.2 分钟、峰值 3,629 MB，
  dev 0.9021 / 0.663、frozen 0.8220 / 0.6145；dev 0.97 迁移 frozen P 0.9593 / R 0.6782
  （Wilson 0.9084），T0+T3 max 集成 0.9737 / 0.6379（Wilson 0.9255），仍未统计达标；
  独立 44 条 in-sample 95% 召回 0.5238（11/0，T2-p 0.429/0.238），目前最好但仍不足以交付；
  HANS 域外 95% 精度召回仅 0.0033（T2-p 0.3433），128 长度下塌缩为 supported；
  192 长度在 4 GB 上因 WDDM 分页中止（约 7 h/epoch），384/多 epoch 仍需 Colab；
- **T3 pilot（1,999 条、1 epoch、LoRA vs 全参数）**：LoRA dev 0.8680 / frozen 0.8280，
  全参数 dev 0.8537 / frozen 0.8160；同数据同步数下全参数没有收益，说明数据量
  比训练模式更关键，Colab 上跑 T3 前应先扩数据；
- T2-p 等量逐字/近复制对照（1,288 条增强，644/644）：dev 0.9153/0.6735、
  frozen 0.814/0.6078，独立 claim 0.5 阈值 P 0.7407/R 0.9524；两 seed 的 dev→frozen
  精度迁移只有 0.9424 / 0.9459，**未过 0.95**；
- **ins2（insufficient 2× 采样）三 seed**：dev 0.95 时 frozen 0.9549/0.9500/0.9342
  （2/3 过点估计），dev 0.97 时 0.9813/0.9821/0.9752（3/3 过点估计）；
  Wilson 下界仅 0.929–0.937，仍有 2–3 个高置信过度蕴含错误，**不能宣称统计达标**；
- 本地 aligner v3（query–claim + 年份冲突 + 类别加权）dev 0.8439/0.4710、
  mismatch F1 0.6557，但 9 次训练里 4 次 mismatch F1 为 0–0.065，呈双峰；
  去掉 partial（v6）、截断类别权重（v7）、2 epoch（v8）均未消除双峰；
  boost 2 + 类别权重在 3/3 seed 上都学到 mismatch（F1 0.568–0.676），
  但精度仅 0.42–0.57，是研究稳定化配方而非生产指标；
- **Aligner T3 全参数（128 长度、1 epoch、类别权重）**：2 seed 的 mismatch F1
  0.7714 / 0.8276、Acc 0.8647–0.8863，未出现双峰，是目前最好的 aligner 配方；
  第三 seed 因显存分页中止，partial/uncertain 仍为 0，仍需人工冻结集；
- 困难负样本负迁移：HotpotQA 干净切分（train 3,764 / dev 1,003）与 131 条数值冲突
  增强都让 mismatch 精度/总体 Acc 下降（数值冲突 P 0.36、Acc 0.749–0.789），
  继续扩大规则变体不是解法，需要人工冲突样本或显式约束输入；
- LTR（pairwise boost）两个 seed：pairwise 0.9402/0.9273、NDCG@3 0.9841/0.9824，
  related>mismatch 仅 0.7692/0.5769，方差大，不采纳为生产重排器；
- 数据：verifier 7,084（英文 NLI 5,000 human + 中文维基 2,040 llm + 44 诊断），
  aligner 7,489（CMRC2018/SQuAD2 规则标签，partial/mismatch 偏少）；LLM 抽检
  30 条 rule partial 有 8 条实为 direct（一致率 0.667），partial 标签不可用于训练/验收；
- MiniLM 蒸馏（verifier，teacher=T2）：dev 0.8174/0.5766、frozen 0.622/0.4437；
  aligner 蒸馏类别加权后 Macro-F1 0.4789，partial 仍为 0；
- ONNX 复核：动态 INT8 可生成（102.5 MB）但 Acc 0.5133、静态 QDQ 0.35，
  确认量化的瓶颈是权重量化误差而不是内存；
- aligner 无 frozen_test，最终验收仍缺人工 Gold；
- verifier frozen_test 是 SNLI 原始标签，不是 SourceLoom 专项人工 Gold；LLM 预审
  500 条一致率仅 0.804、contradicted 0.592（67/164 判 insufficient），说明 SNLI 中
  大量 contradiction 实为 “not entailed”，与 SourceLoom 定义不一致，95% 门禁参照本身不干净；
- 若 Colab 不可用，保留本说明与数据，由用户运行；不伪造结果。
