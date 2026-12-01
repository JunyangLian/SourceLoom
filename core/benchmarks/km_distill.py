"""知识蒸馏：mDeBERTa（teacher）→ MiniLM 107M（student），支持 verifier/aligner。

- 只读 km_dataset schema 的数据；
- teacher 软标签缓存到 JSONL，训练时不加载 teacher，节省显存；
- student 全参数训练，损失 = (1-alpha)·CE + alpha·T²·KL；
- 输出 metrics.json、模型与 tokenizer；不伪造结果。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_train  # noqa: E402


def _records(path: Path, task: str, split: str) -> list[dict]:
    return km_train.select_records(path, task, {split})


def _teacher_probs(teacher_name: str, tokenizer, records: list[dict], *,
                   task: str, max_length: int, cache: str,
                   local_files_only: bool, batch_size: int = 16) -> dict:
    import torch
    from transformers import AutoModelForSequenceClassification

    model = AutoModelForSequenceClassification.from_pretrained(
        teacher_name, cache_dir=cache, local_files_only=local_files_only)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device).eval()
    probs: dict[str, list[float]] = {}
    with torch.inference_mode():
        for start in range(0, len(records), batch_size):
            chunk = records[start:start + batch_size]
            texts = [km_train._texts(record, task) for record in chunk]
            encoded = tokenizer([item[0] for item in texts],
                                [item[1] for item in texts],
                                truncation=True, max_length=max_length,
                                padding=True, return_tensors="pt")
            encoded = {key: value.to(device)
                       for key, value in encoded.items()}
            logits = model(**encoded).logits.float()
            for record, row in zip(chunk, logits.softmax(dim=-1).cpu().tolist()):
                probs[str(record["id"])] = row
    del model
    return probs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KM verifier 蒸馏")
    parser.add_argument("--teacher", required=True)
    parser.add_argument("--student",
                        default="MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli")
    parser.add_argument("--train", required=True)
    parser.add_argument("--dev", required=True)
    parser.add_argument("--task", choices=("verifier", "aligner"),
                        default="verifier")
    parser.add_argument("--output", required=True)
    parser.add_argument("--epochs", type=float, default=1)
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--max-length", type=int, default=192)
    parser.add_argument("--temperature", type=float, default=2.0)
    parser.add_argument("--alpha", type=float, default=0.7)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--save-steps", type=int, default=0)
    parser.add_argument("--fp32", action="store_true")
    parser.add_argument("--cache", default="D:/ShiyuanData/models")
    parser.add_argument("--local-files-only", action="store_true")
    parser.add_argument("--teacher-cache",
                        default="D:/ShiyuanData/evals/km_v0_1/teacher_probs.jsonl")
    parser.add_argument("--teacher-batch", type=int, default=8,
                        help="teacher 打软标签的批大小，显存紧张时调小")
    parser.add_argument("--class-weights", action="store_true",
                        help="CE 按训练集逆频率加权，缓解 aligner 五类不均衡")
    args = parser.parse_args(argv)

    import torch
    from transformers import (AutoModelForSequenceClassification,
                              AutoTokenizer, Trainer, TrainingArguments)

    order = km_train.LABEL_ORDER[args.task]
    label_map = {label: index for index, label in enumerate(order)}
    train_records = _records(Path(args.train), args.task, "train")
    dev_records = _records(Path(args.dev), args.task, "development")
    if not train_records or not dev_records:
        print("训练/开发集为空", file=sys.stderr)
        return 2

    load_kwargs = {"local_files_only": args.local_files_only}
    if args.cache:
        load_kwargs["cache_dir"] = args.cache
    student_tokenizer = AutoTokenizer.from_pretrained(args.student,
                                                      **load_kwargs)
    cache_path = Path(args.teacher_cache)
    if cache_path.exists():
        probs = {row["id"]: row["probs"] for row in
                 (json.loads(line) for line in
                  cache_path.read_text(encoding="utf-8").splitlines()
                  if line.strip())}
    else:
        teacher_tokenizer = AutoTokenizer.from_pretrained(
            args.teacher, **load_kwargs)
        probs = _teacher_probs(
            args.teacher, teacher_tokenizer, train_records + dev_records,
            task=args.task, max_length=args.max_length, cache=args.cache,
            local_files_only=args.local_files_only,
            batch_size=args.teacher_batch)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text("\n".join(
            json.dumps({"id": key, "probs": value}, ensure_ascii=False)
            for key, value in probs.items()) + "\n", encoding="utf-8")
    missing = [record["id"] for record in train_records + dev_records
               if str(record["id"]) not in probs]
    if missing:
        print(f"teacher 缓存缺失 {len(missing)} 条", file=sys.stderr)
        return 2

    model = AutoModelForSequenceClassification.from_pretrained(
        args.student, num_labels=len(order), ignore_mismatched_sizes=True,
        **load_kwargs)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    class Dataset(torch.utils.data.Dataset):
        def __init__(self, records):
            self.records = records

        def __len__(self):
            return len(self.records)

        def __getitem__(self, index):
            record = self.records[index]
            text_a, text_b = km_train._texts(record, args.task)
            encoded = student_tokenizer(text_a, text_b, truncation=True,
                                        max_length=args.max_length)
            encoded["labels"] = label_map[record["label"]]
            encoded["teacher"] = torch.tensor(
                probs[str(record["id"])], dtype=torch.float32)
            return encoded

    def compute_metrics(eval_prediction):
        logits, labels = eval_prediction
        return km_train._metrics(labels.tolist(),
                                 logits.argmax(axis=-1).tolist(), order)

    def collate(features):
        teacher = torch.stack([feature.pop("teacher")
                               for feature in features])
        labels = torch.tensor([feature.pop("labels")
                               for feature in features])
        batch = student_tokenizer.pad(features, padding=True,
                                      return_tensors="pt")
        batch["labels"] = labels
        batch["teacher"] = teacher
        return batch

    temperature = args.temperature
    alpha = args.alpha
    weights = None
    if args.class_weights:
        from collections import Counter

        counts = Counter(record["label"] for record in train_records)
        total = sum(counts.values())
        weights = torch.tensor(
            [total / (len(order) * counts.get(label, 1)) for label in order],
            dtype=torch.float32)

    class DistillTrainer(Trainer):
        def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
            teacher = inputs.pop("teacher")
            labels = inputs.pop("labels")
            outputs = model(**inputs)
            logits = outputs.logits.float()
            weight = None if weights is None else weights.to(logits.device)
            ce = torch.nn.functional.cross_entropy(logits, labels,
                                                   weight=weight)
            log_probs = torch.nn.functional.log_softmax(
                logits / temperature, dim=-1)
            soft = torch.nn.functional.softmax(
                teacher / temperature, dim=-1)
            kd = torch.nn.functional.kl_div(
                log_probs, soft, reduction="batchmean") * temperature ** 2
            loss = (1 - alpha) * ce + alpha * kd
            return (loss, outputs) if return_outputs else loss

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
        load_best_model_at_end=not args.save_steps,
        metric_for_best_model="macro_f1",
        greater_is_better=True,
        logging_steps=20,
        save_total_limit=2,
        seed=args.seed,
        fp16=torch.cuda.is_available() and not args.fp32,
        report_to=[],
    )
    trainer = DistillTrainer(model=model, args=training_args,
                             train_dataset=Dataset(train_records),
                             eval_dataset=Dataset(dev_records),
                             tokenizer=student_tokenizer,
                             data_collator=collate,
                             compute_metrics=compute_metrics)
    started = time.perf_counter()
    trainer.train()
    metrics = trainer.evaluate()
    duration = round(time.perf_counter() - started, 1)
    trainer.save_model(str(output))
    student_tokenizer.save_pretrained(str(output))
    result = {
        "teacher": args.teacher, "student": args.student,
        "task": args.task, "train_rows": len(train_records),
        "dev_rows": len(dev_records), "label_order": order,
        "epochs": args.epochs, "batch": args.batch,
        "grad_accum": args.grad_accum, "lr": args.lr,
        "max_length": args.max_length, "temperature": temperature,
        "alpha": alpha, "seed": args.seed, "fp32": args.fp32,
        "class_weights": None if weights is None else weights.tolist(),
        "duration_seconds": duration,
        "device": "cuda" if torch.cuda.is_available() else "cpu",
        "metrics": metrics,
    }
    (output / "metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
