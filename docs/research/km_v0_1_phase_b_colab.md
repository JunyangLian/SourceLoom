# SourceLoom-KM v0.1 Phase B：Colab 全参数训练说明

> 目的：在 Colab GPU 上跑 Verifier 与 Aligner 的 T1/T2/T3 对照，不在本地伪造训练结果。  
> 数据：`D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl`（14,573 条；verifier 7,084 / aligner 7,489；含公开 NLI 人工标签、中文维基 `llm_verified` 与 CMRC/SQuAD2 规则标签）。  
> 脚本：`core/benchmarks/km_train.py`、`km_eval.py`、`km_dataset.py`。  
> 可直接在 Colab 打开的入口：`docs/research/km_v0_1_colab_runbook.ipynb`（**尚未执行**）。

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

### 6. T3 全参数（主线）

```bash
python -m benchmarks.km_train --task verifier --mode full \
  --train /content/km_v0_1.jsonl --dev /content/km_v0_1.jsonl \
  --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
  --output /content/km_t3 --epochs 3 --batch 8 --grad-accum 4 \
  --lr 2e-5 --max-length 384 --seed 20261201 --export-onnx
```

显存不足时降 `--batch 4 --grad-accum 8`；保持有效 batch 32。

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

注意：`partial_support` 仅 30 条、`constraint_mismatch` 184 条，五类严重不均衡，
混淆矩阵必须逐类报告，不能用总体 Accuracy 代替。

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

## 三、必须记录

- 模型、数据 SHA256、超参数、种子、设备、步数、耗时；
- T0/T1/T2/T3 的 dev 与 frozen 指标、混淆矩阵；
- 失败案例与阈值校准（只在 dev 调）；
- ONNX 体积、CPU P50/P95、RSS；INT8 必须单独验证，不能沿用 v0.7 结论。

## 四、本地 smoke test（已完成）

用 16 条 train + 8 条 dev、CPU、冻结 Encoder、2 步跑通训练/评测/保存链路；
smoke 指标没有意义，不作为训练效果。确认脚本 API 可用后，正式训练在 Colab 进行。

## 五、当前限制

- 本地已完成 verifier T1/T2（RTX 3050 Ti 4GB）：T1 dev 0.8812/0.6443、frozen 0.818/0.611；
  T2 dev 0.9153/0.6741、frozen 0.81/0.605；T3 显存不足，仍需 Colab；
- 本地 aligner v3（query–claim + 年份冲突标签 + 类别加权）在 4 类上可用
  （dev 0.8439/0.4710，mismatch F1 0.6557），partial 仍为 0、uncertain 未生成，
  需补样本并在 Colab 重训；
- 数据：verifier 7,084（英文 NLI 5,000 human + 中文维基 2,040 llm + 44 诊断），
  aligner 7,489（CMRC2018/SQuAD2 规则标签，partial/mismatch 偏少）；
- aligner 无 frozen_test，最终验收仍缺人工 Gold；
- verifier frozen_test 是 SNLI 原始标签，不是 SourceLoom 专项人工 Gold；
- 若 Colab 不可用，保留本说明与数据，由用户运行；不伪造结果。
