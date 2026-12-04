"""论文检索排序的轻量微调：给 (问题, 候选片段) 打分。

数据来自 `paper_pilot --command pairs`：每条包含 1 个正例与 1 个同篇困难负例
（同一指标不同数值 / 同一论文其它片段）。训练用二分类交叉熵，评测用组内
MRR 与 pairwise accuracy。只在 dev 上选最佳 checkpoint，test 只复评一次。

设计与 `km_train` 保持一致：模型 fp32 加载 + AMP、max_grad_norm=1.0、
按 dev MRR 保存最佳、支持断点恢复、结果写 metrics.json，不伪造数字。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_pairs(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def examples(rows: list[dict], split: str, query_field: str = "query") -> list[dict]:
    items = []
    for row in rows:
        if row.get("split") != split:
            continue
        group = row["id"].split("::")[0]
        for label, passage in ((1, row["positive"]["text"]),
                               (0, row["negative"]["text"])):
            items.append({"query": row.get(query_field) or row["query"],
                          "passage": passage, "label": label, "group": group})
    return items


class PairDataset:
    """最小数据集：tokenizer 编码后供 Trainer 使用。"""

    def __init__(self, items: list[dict], tokenizer, max_length: int):
        self.items = items
        self.tokenizer = tokenizer
        self.max_length = max_length

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, index: int) -> dict:
        item = self.items[index]
        encoded = self.tokenizer(item["query"], item["passage"],
                                 truncation=True, max_length=self.max_length)
        encoded["labels"] = item["label"]
        return encoded

    @property
    def groups(self) -> list[str]:
        return [item["group"] for item in self.items]


def grouped_metrics(scores: list[float], labels: list[int],
                    groups: list[str]) -> dict:
    """组内 MRR 与 pairwise accuracy（每组 1 正 1 负）。"""
    buckets: dict[str, list[tuple[float, int]]] = {}
    for score, label, group in zip(scores, labels, groups):
        buckets.setdefault(group, []).append((float(score), int(label)))
    ranks, pairs, correct = [], 0, 0
    for items in buckets.values():
        positives = [score for score, label in items if label == 1]
        negatives = [score for score, label in items if label == 0]
        if not positives or not negatives:
            continue
        positive = max(positives)
        rank = 1 + sum(1 for score in negatives if score >= positive)
        ranks.append(1 / rank)
        for negative in negatives:
            pairs += 1
            correct += 1 if positive > negative else 0
    return {
        "groups": len(ranks),
        "mrr": round(sum(ranks) / len(ranks), 4) if ranks else 0.0,
        "pairwise_accuracy": round(correct / pairs, 4) if pairs else 0.0,
    }


class PassageScorer:
    """给 (query, passage) 打正类概率，供重排实验复用训练好的 checkpoint。"""

    def __init__(self, model_dir: str | Path, max_length: int = 384,
                 batch: int = 32, local_files_only: bool = True):
        import torch
        from transformers import (AutoModelForSequenceClassification,
                                  AutoTokenizer)
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(
            str(model_dir), local_files_only=local_files_only)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            str(model_dir), num_labels=2, local_files_only=local_files_only)
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model.eval().to(self.device)
        self.max_length = max_length
        self.batch = batch

    def scores(self, query: str, passages: list[str]) -> list[float]:
        torch = self.torch
        out: list[float] = []
        with torch.no_grad():
            for start in range(0, len(passages), self.batch):
                chunk = passages[start:start + self.batch]
                encoded = self.tokenizer(
                    [query] * len(chunk), chunk, truncation=True,
                    max_length=self.max_length, padding=True,
                    return_tensors="pt")
                encoded = {key: value.to(self.device)
                           for key, value in encoded.items()}
                logits = self.model(**encoded).logits
                out.extend(torch.softmax(logits, dim=-1)[:, 1]
                           .float().cpu().tolist())
        return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="论文检索排序微调")
    parser.add_argument("--pairs", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--grad-accum", type=int, default=2)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--max-length", type=int, default=384)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--eval-only", action="store_true")
    parser.add_argument("--local-files-only", action="store_true")
    parser.add_argument("--cache", default="")
    args = parser.parse_args(argv)

    import torch
    from transformers import (AutoModelForSequenceClassification, AutoTokenizer,
                              DataCollatorWithPadding, Trainer,
                              TrainingArguments)

    rows = load_pairs(Path(args.pairs))
    train_items = examples(rows, "train")
    dev_items = examples(rows, "dev")
    test_items = examples(rows, "test")
    if not train_items or not dev_items:
        raise SystemExit("train/dev 为空：先运行 paper_pilot --command pairs")

    load_kwargs = {"local_files_only": args.local_files_only}
    if args.cache:
        load_kwargs["cache_dir"] = args.cache
    tokenizer = AutoTokenizer.from_pretrained(args.model, **load_kwargs)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.model, num_labels=2, torch_dtype=torch.float32, **load_kwargs)

    train_set = PairDataset(train_items, tokenizer, args.max_length)
    dev_set = PairDataset(dev_items, tokenizer, args.max_length)
    test_set = PairDataset(test_items, tokenizer, args.max_length) if test_items else None
    group_state = {"groups": dev_set.groups}

    def compute_metrics(prediction):
        logits = prediction.predictions
        labels = prediction.label_ids
        exp = torch.softmax(torch.tensor(logits), dim=-1)[:, 1].tolist()
        metrics = grouped_metrics(exp, labels.tolist(), group_state["groups"])
        return {"mrr": metrics["mrr"],
                "pairwise_accuracy": metrics["pairwise_accuracy"]}

    def predict_metrics(dataset):
        """同一个打分函数在给定候选集上的 MRR（用于训练前后对照）。"""
        prediction = trainer.predict(dataset)
        scores = torch.softmax(torch.tensor(prediction.predictions), dim=-1)[:, 1].tolist()
        return grouped_metrics(scores, prediction.label_ids.tolist(), dataset.groups)

    use_cuda = torch.cuda.is_available()
    output = Path(args.output)
    settings = dict(
        output_dir=str(output),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        warmup_ratio=0.1,
        max_grad_norm=1.0,
        fp16=use_cuda,
        logging_steps=10,
        save_strategy="epoch",
        load_best_model_at_end=True,
        metric_for_best_model="mrr",
        greater_is_better=True,
        save_total_limit=2,
        report_to=[],
        seed=args.seed,
        data_seed=args.seed,
        remove_unused_columns=False,
    )
    try:
        training_args = TrainingArguments(eval_strategy="epoch", **settings)
    except TypeError:  # 旧版 transformers 只认 evaluation_strategy
        training_args = TrainingArguments(evaluation_strategy="epoch", **settings)
    trainer = Trainer(model=model, args=training_args,
                      train_dataset=train_set, eval_dataset=dev_set,
                      data_collator=DataCollatorWithPadding(tokenizer),
                      compute_metrics=compute_metrics)
    started = time.perf_counter()
    baseline_dev = baseline_test = {}
    if not args.eval_only:
        # 训练前的同一个模型 = “现有排序基线”，与微调后在同一候选集上对比。
        baseline_dev = predict_metrics(dev_set)
        if test_set is not None:
            baseline_test = predict_metrics(test_set)
        trainer.train(resume_from_checkpoint=args.resume or None)
    dev_metrics = trainer.evaluate(dev_set, metric_key_prefix="dev")
    group_state["groups"] = test_set.groups if test_set else dev_set.groups
    test_metrics = (trainer.evaluate(test_set, metric_key_prefix="test")
                    if test_set else {})
    output.mkdir(parents=True, exist_ok=True)
    trainer.save_model(str(output / "best"))
    tokenizer.save_pretrained(str(output / "best"))
    payload = {
        "model": args.model,
        "pairs": str(args.pairs),
        "train_rows": len(train_items),
        "dev_rows": len(dev_items),
        "test_rows": len(test_items),
        "epochs": args.epochs,
        "batch": args.batch,
        "grad_accum": args.grad_accum,
        "lr": args.lr,
        "max_length": args.max_length,
        "seed": args.seed,
        "device": "cuda" if use_cuda else "cpu",
        "torch": torch.__version__,
        "duration_seconds": round(time.perf_counter() - started, 1),
        "baseline_dev": baseline_dev,
        "baseline_test": baseline_test,
        "dev": {key.replace("dev_", ""): value for key, value in dev_metrics.items()},
        "test": {key.replace("test_", ""): value for key, value in test_metrics.items()},
    }
    (output / "metrics.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
