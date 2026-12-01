# SourceLoom-KM v0.1 Phase B：Colab 全参数训练说明

> 目的：在 Colab GPU 上跑 Verifier 的 T1/T2/T3 对照，不在本地伪造训练结果。  
> 数据：`D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl`（7,084 条；train 5,675 / development 909 / frozen_test 500，含公开 NLI 人工标签与中文维基 `llm_verified` 样本）。  
> 脚本：`core/benchmarks/km_train.py`、`km_eval.py`、`km_dataset.py`。

## 一、训练前检查

- 数据 SHA256 见 `docs/benchmarks/km_data_v0_1.md`；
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

把 `km_v0_1.jsonl` 上传到 `/content/km_v0_1.jsonl`（约 4.1 MB），或挂载 Drive：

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

- 首批 5,000 条主要是英文 MultiNLI/SNLI；中文仅 44 条诊断；
- 无 Aligner 数据，Aligner 训练未开始；
- frozen_test 是 SNLI 原始标签，不是 SourceLoom 专项人工 Gold；
- 若 Colab 不可用，保留本说明与数据，由用户运行；不伪造结果。
