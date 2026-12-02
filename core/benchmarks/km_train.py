"""SourceLoom-KM v0.1 可配置训练脚本（Verifier / Aligner）。

面向 Colab GPU 或本地 GPU/CPU：
- T1 冻结 Encoder、T2 LoRA、T3 全参数；
- 只读取 km_dataset schema 的 JSONL；训练/开发集分别传入；
- 输出指标、混淆矩阵、标签顺序、环境信息与可选 ONNX；
- 不在脚本内造假结果；没有数据或没有 GPU 时如实失败/降级。

示例：
    python -m benchmarks.km_train --task verifier --mode full \
        --train km_train.jsonl --dev km_dev.jsonl \
        --model MoritzLaurer/mDeBERTa-v3-base-mnli-xnli \
        --output D:/ShiyuanData/models/km_verifier_v0_1 --epochs 3
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

LABEL_ORDER = {
    "verifier": ["supported", "contradicted", "insufficient", "ambiguous"],
    "aligner": ["direct_support", "partial_support", "related_only",
                "constraint_mismatch", "uncertain"],
}


def select_records(path: Path, task: str,
                   splits: set[str]) -> list[dict]:
    records = [record for record in km_dataset.load(path)
               if record.get("task") == task
               and record.get("split") in splits]
    for record in records:
        errors = km_dataset.validate_record(record)
        if errors:
            raise ValueError(f"{record.get('id')}: {errors}")
        if record["label"] not in LABEL_ORDER[task]:
            raise ValueError(f"{record.get('id')}: bad label")
    return records


def _texts(record: dict, task: str) -> tuple[str, str]:
    if task == "verifier":
        return record["premise"], record["claim"]
    # Aligner 在软件里只做 query–atom 对齐（query_constraints.align_atom），
    # 训练也只用 query 与候选知识，避免长证据被截断后掩盖标签信号。
    return record.get("query") or "", record["claim"]


def class_weights(counts: Counter, labels: list[str],
                  cap: float = 0.0) -> list[float]:
    """按逆频率计算类别权重；cap>0 时截断极大权重，避免单例类别主导梯度。"""
    total = sum(counts.values())
    values = [total / (len(labels) * counts.get(label, 1)) for label in labels]
    if cap > 0:
        values = [min(value, cap) for value in values]
    return values


def sampling_weights(labels: list[str], boost_label: str = "",
                     factor: float = 1.0) -> list[float]:
    """自然频率采样权重；对 boost_label 乘 factor，用于提高稀有类出现频率。"""
    if not boost_label or factor <= 1.0:
        return [1.0 for _ in labels]
    return [factor if label == boost_label else 1.0 for label in labels]


def _metrics(labels: list[int], preds: list[int],
             order: list[str]) -> dict:
    size = len(order)
    confusion = [[0] * size for _ in range(size)]
    for label, pred in zip(labels, preds):
        confusion[label][pred] += 1
    correct = sum(confusion[index][index] for index in range(size))
    per_class = []
    f1_scores = []
    for index in range(size):
        tp = confusion[index][index]
        fp = sum(confusion[row][index] for row in range(size)) - tp
        fn = sum(confusion[index]) - tp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) \
            if precision + recall else 0.0
        per_class.append({"label": order[index], "precision": round(precision, 4),
                          "recall": round(recall, 4), "f1": round(f1, 4)})
        f1_scores.append(f1)
    present = [index for index in range(size) if sum(confusion[index]) > 0]
    macro_present = (sum(f1_scores[index] for index in present) / len(present)
                     if present else 0.0)
    return {
        "accuracy": round(correct / len(labels), 4) if labels else None,
        "macro_f1": round(sum(f1_scores) / size, 4),
        "macro_f1_present": round(macro_present, 4),
        "per_class": per_class,
        "confusion": confusion,
        "labels": order,
    }


def _freeze_encoder(model) -> int:
    trainable = 0
    for name, parameter in model.named_parameters():
        if name.startswith("classifier") or name.startswith("pre_classifier"):
            parameter.requires_grad = True
            trainable += parameter.numel()
        else:
            parameter.requires_grad = False
    return trainable


def _lora(model, *, r: int = 8, alpha: int = 16):
    from peft import LoraConfig, get_peft_model

    names = {name for name, _ in model.named_modules()}
    if any(name.endswith("query_proj") for name in names):
        targets = ["query_proj", "value_proj"]
    else:
        targets = ["query", "value"]
    config = LoraConfig(task_type="SEQ_CLS", r=r, lora_alpha=alpha,
                        lora_dropout=0.05, target_modules=targets,
                        bias="none")
    return get_peft_model(model, config)


class LengthBucketSampler(torch.utils.data.Sampler):
    """按 token 长度分桶的采样器；只在单卡训练使用。

    先把样本按长度排序，切成 mega-batch 后打乱 mega-batch 顺序，再在每个
    mega-batch 内打乱。这样同一 batch 内长度接近，减少 padding。
    """

    def __init__(self, lengths: list[int], mega_batch: int, seed: int = 0):
        import torch

        self.lengths = torch.tensor(lengths, dtype=torch.long)
        self.mega_batch = max(1, mega_batch)
        self.seed = seed
        self.calls = 0

    def __iter__(self):
        import torch

        generator = torch.Generator()
        generator.manual_seed(self.seed + self.calls)
        self.calls += 1
        order = torch.argsort(self.lengths)
        chunks = [order[start:start + self.mega_batch]
                  for start in range(0, len(order), self.mega_batch)]
        for index in torch.randperm(len(chunks), generator=generator).tolist():
            chunk = chunks[index]
            yield from chunk[torch.randperm(len(chunk),
                                            generator=generator)].tolist()

    def __len__(self) -> int:
        return len(self.lengths)


def _export_onnx(model, tokenizer, output: Path, max_length: int) -> dict:
    import torch

    sample = tokenizer("示例原文。", "示例陈述。", truncation=True,
                       max_length=32, return_tensors="pt")
    device = next(model.parameters()).device
    sample = {key: value.to(device) for key, value in sample.items()}
    target = output / "model.onnx"
    kwargs = {
        "input_names": ["input_ids", "attention_mask", "token_type_ids"],
        "output_names": ["logits"],
        "dynamic_axes": {
            "input_ids": {0: "batch", 1: "sequence"},
            "attention_mask": {0: "batch", 1: "sequence"},
            "token_type_ids": {0: "batch", 1: "sequence"},
            "logits": {0: "batch"},
        },
        "opset_version": 17,
        "do_constant_folding": True,
    }
    inputs = (sample["input_ids"], sample["attention_mask"],
              sample.get("token_type_ids",
                         torch.zeros_like(sample["input_ids"])))
    try:
        # torch>=2.5 的 dynamo 导出需要 onnxscript；旧式导出更稳定
        torch.onnx.export(model, inputs, str(target), dynamo=False, **kwargs)
    except TypeError:
        torch.onnx.export(model, inputs, str(target), **kwargs)
    return {"path": str(target), "bytes": target.stat().st_size}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SourceLoom-KM 训练")
    parser.add_argument("--task", choices=("verifier", "aligner"),
                        default="verifier")
    parser.add_argument("--mode", choices=("full", "freeze", "lora"),
                        default="full")
    parser.add_argument("--train", required=True)
    parser.add_argument("--dev", required=True)
    parser.add_argument("--model",
                        default="MoritzLaurer/mDeBERTa-v3-base-mnli-xnli")
    parser.add_argument("--output", required=True)
    parser.add_argument("--epochs", type=float, default=3)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--max-length", type=int, default=384)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--cache", default="")
    parser.add_argument("--local-files-only", action="store_true")
    parser.add_argument("--export-onnx", action="store_true")
    parser.add_argument("--fp32", action="store_true",
                        help="GPU 上用 fp32 训练（DeBERTa-v3 在 fp16 下可能不稳定）")
    parser.add_argument("--merge-lora", action="store_true",
                        help="LoRA 训练后合并为完整模型，便于 km_eval/ONNX")
    parser.add_argument("--save-steps", type=int, default=0,
                        help="按步保存/评测；0 表示按 epoch")
    parser.add_argument("--resume", action="store_true",
                        help="从 output/checkpoints 最新检查点继续")
    parser.add_argument("--class-weights", action="store_true",
                        help="按训练集逆频率加权损失，缓解类别不均衡")
    parser.add_argument("--weight-cap", type=float, default=0.0,
                        help="类别权重上限；0 表示不截断（建议 20–50 抑制单例类别）")
    parser.add_argument("--sampler-boost-label", default="",
                        help="提高该标签的采样频率（如 constraint_mismatch）")
    parser.add_argument("--sampler-boost-factor", type=float, default=1.0,
                        help="采样频率倍数；<=1 表示不启用")
    parser.add_argument("--gradient-checkpointing", action="store_true",
                        help="梯度检查点，降低显存（慢一些）")
    parser.add_argument("--optim", choices=("adamw_torch", "adafactor",
                                           "adamw_bnb_8bit"),
                        default="adamw_torch",
                        help="优化器；4GB 显存可用 adafactor")
    parser.add_argument("--logging-steps", type=int, default=20)
    parser.add_argument("--dataloader-workers", type=int, default=2)
    parser.add_argument("--length-bucket", action="store_true",
                        help="单卡按长度分桶采样，减少 padding（不要与 DDP 同用）")
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    args = parser.parse_args(argv)

    import torch
    from transformers import (AutoModelForSequenceClassification,
                              AutoTokenizer, Trainer, TrainingArguments)

    order = LABEL_ORDER[args.task]
    label_map = {label: index for index, label in enumerate(order)}
    train_records = select_records(Path(args.train), args.task, {"train"})
    dev_records = select_records(Path(args.dev), args.task, {"development"})
    if not train_records:
        print("训练集为空", file=sys.stderr)
        return 2
    if not dev_records:
        print("开发集为空", file=sys.stderr)
        return 2

    load_kwargs = {"local_files_only": args.local_files_only}
    if args.cache:
        load_kwargs["cache_dir"] = args.cache
    model_kwargs = {**load_kwargs, "torch_dtype": torch.float32}
    tokenizer = AutoTokenizer.from_pretrained(args.model, **load_kwargs)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.model, num_labels=len(order), ignore_mismatched_sizes=True,
        **model_kwargs)
    if args.mode == "freeze":
        _freeze_encoder(model)
    elif args.mode == "lora":
        model = _lora(model)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    class Dataset(torch.utils.data.Dataset):
        def __init__(self, records, with_lengths: bool = False):
            self.records = records
            self.lengths = None
            if with_lengths:
                self.lengths = []
                for record in records:
                    text_a, text_b = _texts(record, args.task)
                    self.lengths.append(len(tokenizer(
                        text_a, text_b, truncation=True,
                        max_length=args.max_length)["input_ids"]))

        def __len__(self):
            return len(self.records)

        def __getitem__(self, index):
            record = self.records[index]
            text_a, text_b = _texts(record, args.task)
            encoded = tokenizer(text_a, text_b, truncation=True,
                                max_length=args.max_length)
            encoded["labels"] = label_map[record["label"]]
            return encoded

    def compute_metrics(eval_prediction):
        logits, labels = eval_prediction
        preds = logits.argmax(axis=-1).tolist()
        return _metrics(labels.tolist(), preds, order)

    training_args = TrainingArguments(
        output_dir=str(output / "checkpoints"),
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        evaluation_strategy="steps" if args.save_steps else "epoch",
        eval_steps=args.save_steps or None,
        save_strategy="steps" if args.save_steps else "epoch",
        save_steps=args.save_steps or 500,
        load_best_model_at_end=True,
        metric_for_best_model="macro_f1",
        greater_is_better=True,
        logging_steps=args.logging_steps,
        save_total_limit=2,
        seed=args.seed,
        fp16=torch.cuda.is_available() and not args.fp32,
        gradient_checkpointing=args.gradient_checkpointing,
        optim=args.optim,
        max_grad_norm=args.max_grad_norm,
        dataloader_num_workers=args.dataloader_workers,
        report_to=[],
    )
    weights = None
    if args.class_weights:
        counts = Counter(record["label"] for record in train_records)
        weights = torch.tensor(
            class_weights(counts, order, cap=args.weight_cap),
            dtype=torch.float32)
    sampler = None
    if args.sampler_boost_label and args.sampler_boost_factor > 1.0:
        from torch.utils.data import WeightedRandomSampler

        values = sampling_weights(
            [record["label"] for record in train_records],
            boost_label=args.sampler_boost_label,
            factor=args.sampler_boost_factor)
        sampler = WeightedRandomSampler(
            torch.tensor(values, dtype=torch.double),
            num_samples=len(values), replacement=True,
            generator=torch.Generator().manual_seed(args.seed))

    if args.length_bucket and sampler is not None:
        raise ValueError("--length-bucket 与 --sampler-boost 不能同时使用")
    if args.length_bucket and torch.distributed.is_initialized():
        raise ValueError("--length-bucket 只支持单卡")
    train_dataset = Dataset(train_records, with_lengths=args.length_bucket)
    dev_dataset = Dataset(dev_records)
    length_sampler = None
    if args.length_bucket:
        length_sampler = LengthBucketSampler(
            train_dataset.lengths, mega_batch=args.batch * 50,
            seed=args.seed)

    class KmTrainer(Trainer):
        def __init__(self, *args, loss_weights=None, train_sampler=None,
                     length_sampler=None, **kwargs):
            super().__init__(*args, **kwargs)
            self.loss_weights = loss_weights
            self.train_sampler = train_sampler
            self.length_sampler = length_sampler

        def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
            if self.loss_weights is None:
                outputs = model(**inputs)
                loss = outputs.loss
            else:
                labels = inputs.pop("labels")
                outputs = model(**inputs)
                loss = torch.nn.functional.cross_entropy(
                    outputs.logits.float(), labels,
                    weight=self.loss_weights.to(outputs.logits.device))
            return (loss, outputs) if return_outputs else loss

        def _get_train_sampler(self):
            if self.length_sampler is not None:
                return self.length_sampler
            if self.train_sampler is not None:
                return self.train_sampler
            return super()._get_train_sampler()

    trainer = KmTrainer(model=model, args=training_args,
                        train_dataset=train_dataset,
                        eval_dataset=dev_dataset,
                        tokenizer=tokenizer, compute_metrics=compute_metrics,
                        loss_weights=weights, train_sampler=sampler,
                        length_sampler=length_sampler)
    started = time.perf_counter()
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    trainer.train(resume_from_checkpoint=True if args.resume else None)
    metrics = trainer.evaluate()
    duration = round(time.perf_counter() - started, 1)
    is_main = trainer.is_world_process_zero()

    result = {
        "task": args.task, "mode": args.mode, "model": args.model,
        "train_rows": len(train_records), "dev_rows": len(dev_records),
        "label_order": order, "seed": args.seed,
        "epochs": args.epochs, "batch": args.batch,
        "grad_accum": args.grad_accum, "lr": args.lr,
        "max_length": args.max_length, "max_steps": args.max_steps,
        "fp32": args.fp32, "load_dtype": "float32",
        "save_steps": args.save_steps,
        "resumed": args.resume,
        "world_size": trainer.args.world_size,
        "class_weights": None if weights is None else weights.tolist(),
        "weight_cap": args.weight_cap,
        "sampler_boost": {"label": args.sampler_boost_label,
                          "factor": args.sampler_boost_factor},
        "length_bucket": args.length_bucket,
        "logging_steps": args.logging_steps,
        "dataloader_workers": args.dataloader_workers,
        "max_grad_norm": args.max_grad_norm,
        "duration_seconds": duration,
        "gradient_checkpointing": args.gradient_checkpointing,
        "optim": args.optim,
        "peak_memory_mb": (round(torch.cuda.max_memory_allocated() / 1024 / 1024, 1)
                           if torch.cuda.is_available() else None),
        "device": "cuda" if torch.cuda.is_available() else "cpu",
        "torch": torch.__version__,
        "best_checkpoint": trainer.state.best_model_checkpoint,
        "global_step": trainer.state.global_step,
        "metrics": metrics,
        "onnx": {"status": "skipped" if not args.export_onnx else "pending"},
    }

    if is_main:
        trainer.save_model(str(output))
        tokenizer.save_pretrained(str(output))
        (output / "trainer_log.json").write_text(
            json.dumps(trainer.state.log_history, ensure_ascii=False, indent=2),
            encoding="utf-8")
        # 先落盘训练指标；ONNX 失败不能触发重复训练
        (output / "metrics.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    trainer_model = trainer.model
    if args.mode == "lora" and args.merge_lora:
        if is_main:
            from peft import PeftModel

            del trainer
            torch.cuda.empty_cache()
            base = AutoModelForSequenceClassification.from_pretrained(
                args.model, num_labels=len(order),
                ignore_mismatched_sizes=True, **model_kwargs)
            merged = PeftModel.from_pretrained(base, str(output))
            merged = merged.merge_and_unload()
            merged_dir = output / "merged"
            merged.save_pretrained(str(merged_dir))
            tokenizer.save_pretrained(str(merged_dir))
            result["merged"] = str(merged_dir)
            trainer_model = merged
            (output / "metrics.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2),
                encoding="utf-8")

    if args.export_onnx and is_main:
        if args.mode == "lora" and not args.merge_lora:
            result["onnx"] = {"status": "skipped",
                              "reason": "先 merge_and_unload 再导出"}
        else:
            try:
                result["onnx"] = _export_onnx(trainer_model, tokenizer,
                                              output, args.max_length)
            except Exception as exc:  # noqa: BLE001
                result["onnx"] = {"status": "failed",
                                  "error": f"{type(exc).__name__}: {exc}"[:300]}
                print(f"ONNX 导出失败（训练已完成，不重训）: {exc}",
                      file=sys.stderr)
        (output / "metrics.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if is_main:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
