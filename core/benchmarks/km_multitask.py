"""多任务消融：共享编码器 + verifier / aligner 两个分类头。

目的：在同一训练循环、超参、数据与评测口径下比较
“单任务单头”与“多任务共享编码器”，避免把脚本差异当成多任务收益。

- 多任务时每步只取一个任务的一个 batch（交替），共享编码器更新；
- 每个 epoch 结束分别在 verifier / aligner 的 development 上评测；
- 按各任务 Macro-F1 的均值保存最佳检查点。

只使用公开规则标签数据，不涉及用户文件。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_train  # noqa: E402


def _load_records(path: Path, task: str, split: str) -> list[dict]:
    records = [record for record in km_dataset.load(path)
               if record["task"] == task and record["split"] == split]
    for record in records:
        errors = km_dataset.validate_record(record)
        if errors:
            raise ValueError(f"{record.get('id')}: {errors}")
    return records


class MultiTaskClassifier:
    """用组合而非继承，避免 transformers 自动改分类头。"""

    def __init__(self, model_name: str, tasks: list[str], *,
                 local_files_only: bool = True, cache: str = ""):
        import torch
        from transformers import AutoConfig, AutoModel, AutoTokenizer

        self.tasks = tasks
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_name, cache_dir=cache or None,
            local_files_only=local_files_only)
        self.encoder = AutoModel.from_pretrained(
            model_name, cache_dir=cache or None,
            local_files_only=local_files_only)
        config = AutoConfig.from_pretrained(
            model_name, cache_dir=cache or None,
            local_files_only=local_files_only)
        hidden = config.hidden_size
        self.dropout = torch.nn.Dropout(0.1)
        self.heads = torch.nn.ModuleDict({
            task: torch.nn.Linear(hidden, len(km_train.LABEL_ORDER[task]))
            for task in tasks
        })

    def to(self, device):
        self.encoder.to(device)
        self.dropout.to(device)
        self.heads.to(device)
        return self

    def train(self):
        self.encoder.train()
        self.dropout.train()
        self.heads.train()

    def eval(self):
        self.encoder.eval()
        self.dropout.eval()
        self.heads.eval()

    def parameters(self):
        yield from self.encoder.parameters()
        yield from self.heads.parameters()

    def state_dict(self):
        return {"encoder": self.encoder.state_dict(),
                "heads": self.heads.state_dict()}

    def load_state_dict(self, state):
        self.encoder.load_state_dict(state["encoder"])
        self.heads.load_state_dict(state["heads"])

    def logits(self, task: str, input_ids, attention_mask):
        import torch

        encoded = self.encoder(input_ids=input_ids,
                               attention_mask=attention_mask)
        pooled = encoded.last_hidden_state[:, 0]
        return self.heads[task](self.dropout(pooled))


def _encode(tokenizer, task: str, records: list[dict],
            max_length: int) -> list[dict]:
    rows = []
    for record in records:
        text_a, text_b = km_train._texts(record, task)
        encoded = tokenizer(text_a, text_b, truncation=True,
                            max_length=max_length)
        rows.append({"input_ids": encoded["input_ids"],
                     "attention_mask": encoded["attention_mask"],
                     "label": km_train.LABEL_ORDER[task].index(record["label"])})
    return rows


def _batch(rows: list[dict], indices: list[int], device: str):
    import torch

    ids = [rows[index]["input_ids"] for index in indices]
    masks = [rows[index]["attention_mask"] for index in indices]
    width = max(len(item) for item in ids)
    input_ids = torch.tensor(
        [item + [0] * (width - len(item)) for item in ids], dtype=torch.long,
        device=device)
    attention = torch.tensor(
        [item + [0] * (width - len(item)) for item in masks], dtype=torch.long,
        device=device)
    labels = torch.tensor([rows[index]["label"] for index in indices],
                          dtype=torch.long, device=device)
    return input_ids, attention, labels


def _class_weights(rows: list[dict], size: int, device: str):
    import torch

    counts = Counter(row["label"] for row in rows)
    total = sum(counts.values())
    weights = [total / (size * counts.get(index, 1)) for index in range(size)]
    return torch.tensor(weights, dtype=torch.float32, device=device)


def _evaluate(model, tokenizer, task: str, rows: list[dict], *,
              batch_size: int, max_length: int, device: str) -> dict:
    import torch

    model.eval()
    order = km_train.LABEL_ORDER[task]
    labels: list[int] = []
    preds: list[int] = []
    with torch.inference_mode():
        for start in range(0, len(rows), batch_size):
            chunk = rows[start:start + batch_size]
            input_ids, attention, gold = _batch(chunk, list(range(len(chunk))),
                                                device)
            logits = model.logits(task, input_ids, attention)
            labels.extend(gold.cpu().tolist())
            preds.extend(logits.argmax(dim=-1).cpu().tolist())
    return km_train._metrics(labels, preds, order)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="多任务消融训练")
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--task-list", default="verifier,aligner",
                        help="逗号分隔；单任务时只训练一个头")
    parser.add_argument("--model",
                        default="MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli")
    parser.add_argument("--cache", default="D:/ShiyuanData/models/hf")
    parser.add_argument("--output", default="")
    parser.add_argument("--json", default="")
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--class-weights", action="store_true")
    parser.add_argument("--seed", type=int, default=20261201)
    args = parser.parse_args(argv)

    import torch

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    tasks = [item.strip() for item in args.task_list.split(",") if item.strip()]
    if not tasks or any(task not in km_train.LABEL_ORDER for task in tasks):
        print("任务名必须是 verifier / aligner", file=sys.stderr)
        return 2

    data: dict[str, dict[str, list[dict]]] = {}
    model = MultiTaskClassifier(args.model, tasks, cache=args.cache)
    tokenizer = model.tokenizer
    for task in tasks:
        data[task] = {
            "train": _encode(tokenizer, task,
                             _load_records(Path(args.data), task, "train"),
                             args.max_length),
            "dev": _encode(tokenizer, task,
                           _load_records(Path(args.data), task, "development"),
                           args.max_length),
        }
        if not data[task]["train"] or not data[task]["dev"]:
            print(f"{task} 数据为空", file=sys.stderr)
            return 2

    device = torch.device(args.device if args.device != "cuda"
                          or torch.cuda.is_available() else "cpu")
    model.to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    weights = {}
    if args.class_weights:
        for task in tasks:
            weights[task] = _class_weights(
                data[task]["train"], len(km_train.LABEL_ORDER[task]), device)

    steps = {task: math.ceil(len(data[task]["train"]) / args.batch)
             for task in tasks}
    shortest = min(steps.values())
    # 交替任务，避免长任务把训练步数拉长到与单任务不可比。
    steps_per_epoch = shortest * len(tasks) if len(tasks) > 1 else shortest
    cursors = {task: 0 for task in tasks}
    started = time.perf_counter()
    history = []
    best_score = -1.0
    best_state = None

    for epoch in range(args.epochs):
        model.train()
        indices = {task: list(range(len(data[task]["train"]))) for task in tasks}
        for task in tasks:
            random.shuffle(indices[task])
        for step in range(steps_per_epoch):
            task = tasks[step % len(tasks)]
            start = cursors[task] * args.batch
            batch_indices = indices[task][start:start + args.batch]
            if not batch_indices:
                cursors[task] = 0
                start = 0
                batch_indices = indices[task][:args.batch]
            cursors[task] += 1
            if cursors[task] >= steps[task]:
                cursors[task] = 0
            input_ids, attention, labels = _batch(
                data[task]["train"], batch_indices, str(device))
            optimizer.zero_grad()
            logits = model.logits(task, input_ids, attention)
            loss = torch.nn.functional.cross_entropy(
                logits.float(), labels,
                weight=weights.get(task))
            loss.backward()
            optimizer.step()
            if (step + 1) % 25 == 0:
                print(f"[multi] epoch {epoch + 1} {step + 1}/"
                      f"{steps_per_epoch} {task} loss={loss.item():.4f}",
                      file=sys.stderr, flush=True)
        scores = {}
        for task in tasks:
            scores[task] = _evaluate(model, tokenizer, task, data[task]["dev"],
                                     batch_size=args.batch,
                                     max_length=args.max_length,
                                     device=str(device))
        mean_macro = sum(item["macro_f1"] for item in scores.values()) / len(scores)
        history.append({"epoch": epoch + 1, "mean_macro_f1": round(mean_macro, 4),
                        "tasks": scores})
        print(f"[multi] epoch {epoch + 1} "
              + " ".join(f"{task}={scores[task]['accuracy']}/"
                         f"{scores[task]['macro_f1']}" for task in tasks),
              file=sys.stderr, flush=True)
        if mean_macro > best_score:
            best_score = mean_macro
            best_state = {key: {name: value.detach().cpu().clone()
                                for name, value in state.items()}
                          for key, state in model.state_dict().items()}
    duration = round(time.perf_counter() - started, 1)

    if best_state is not None:
        model.load_state_dict(best_state)
    output = Path(args.output or
                  f"D:/ShiyuanData/models/km_multi_{'_'.join(tasks)}_v0_1")
    output.mkdir(parents=True, exist_ok=True)
    torch.save({"state_dict": model.state_dict(), "tasks": tasks,
                "label_order": {task: km_train.LABEL_ORDER[task]
                                for task in tasks}},
               output / "model.pt")
    tokenizer.save_pretrained(str(output))
    result = {
        "model": args.model, "tasks": tasks, "train_rows":
            {task: len(data[task]["train"]) for task in tasks},
        "dev_rows": {task: len(data[task]["dev"]) for task in tasks},
        "epochs": args.epochs, "batch": args.batch, "lr": args.lr,
        "max_length": args.max_length, "class_weights": args.class_weights,
        "seed": args.seed, "device": str(device),
        "steps_per_epoch": steps_per_epoch, "train_seconds": duration,
        "best_mean_macro_f1": round(best_score, 4),
        "history": history, "output": str(output),
    }
    target = Path(args.json or
                  f"D:/ShiyuanData/evals/km_v0_1/multi_{'_'.join(tasks)}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
