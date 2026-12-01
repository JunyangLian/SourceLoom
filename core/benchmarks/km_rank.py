"""Aligner 的 Learning to Rank：同一 query 下给候选知识排序。

数据：`km_dataset` 的 aligner 记录，按 query 分组；序数分数：
direct_support=3、partial_support=2、related_only=1、constraint_mismatch=0。

- 训练目标：组内 pairwise logistic loss（分数差与标签序一致）；
- 评测：dev 组的 pairwise accuracy 与 NDCG@3；
- 可选 `--baseline-model`：用 5 类 aligner 的期望分数做同一评测，作为对照。

只读公开规则标签数据，不涉及用户文件。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

SCORE = {"direct_support": 3, "partial_support": 2,
         "related_only": 1, "constraint_mismatch": 0}


def groups(records: list[dict]) -> list[list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for record in records:
        grouped.setdefault(record["query"], []).append(record)
    return [items for items in grouped.values()
            if any(item["label"] in SCORE for item in items)
            and len({item["label"] for item in items}) > 1]


def pairwise_accuracy(groups_: list[list[dict]],
                      scores: list[list[float]]) -> float:
    correct = total = 0
    for items, values in zip(groups_, scores):
        for left in range(len(items)):
            for right in range(left + 1, len(items)):
                delta = SCORE[items[left]["label"]] - SCORE[items[right]["label"]]
                if delta == 0:
                    continue
                total += 1
                if (values[left] - values[right]) * delta > 0:
                    correct += 1
    return round(correct / total, 4) if total else 0.0


def pairwise_by_type(groups_: list[list[dict]],
                     scores: list[list[float]]) -> dict:
    """按“高分标签>低分标签”拆分 pairwise 准确率，暴露 minority 类别表现。"""
    counts: dict[str, list[int]] = {}
    for items, values in zip(groups_, scores):
        for left in range(len(items)):
            for right in range(left + 1, len(items)):
                delta = SCORE[items[left]["label"]] - SCORE[items[right]["label"]]
                if delta == 0:
                    continue
                high, low = ((items[left], items[right]) if delta > 0
                             else (items[right], items[left]))
                key = f"{high['label']}>{low['label']}"
                bucket = counts.setdefault(key, [0, 0])
                bucket[0] += int((values[left] - values[right]) * delta > 0)
                bucket[1] += 1
    return {key: {"accuracy": round(correct / total, 4), "pairs": total}
            for key, (correct, total) in sorted(counts.items())}


def pair_type_weights(groups_: list[list[dict]], *,
                      cap: float = 10.0, mode: str = "balance") -> dict[str, float]:
    """按标签对逆频率给 pairwise 损失加权。

    mode=balance：逆频率同时压低多数对、提升少数对；
    mode=boost：只用 max(1, 逆频率) 提升少数对，不压低多数对。
    """
    counts: dict[str, int] = {}
    for items in groups_:
        for left in range(len(items)):
            for right in range(left + 1, len(items)):
                delta = SCORE[items[left]["label"]] - SCORE[items[right]["label"]]
                if not delta:
                    continue
                high, low = ((items[left], items[right]) if delta > 0
                             else (items[right], items[left]))
                key = f"{high['label']}>{low['label']}"
                counts[key] = counts.get(key, 0) + 1
    total = sum(counts.values())
    if not total:
        return {}
    weights = {}
    for key, count in counts.items():
        value = total / (len(counts) * count)
        if mode == "boost":
            value = max(1.0, value)
        weights[key] = round(min(cap, value), 4)
    return weights


def ndcg(groups_: list[list[dict]], scores: list[list[float]],
         k: int = 3) -> float:
    values = []
    for items, predicted in zip(groups_, scores):
        order = sorted(range(len(items)), key=lambda index: -predicted[index])
        ideal = sorted((SCORE[item["label"]] for item in items), reverse=True)
        dcg = sum((2 ** SCORE[items[index]["label"]] - 1) / math.log2(rank + 2)
                  for rank, index in enumerate(order[:k]))
        idcg = sum((2 ** rel - 1) / math.log2(rank + 2)
                   for rank, rel in enumerate(ideal[:k]))
        values.append(dcg / idcg if idcg else 0.0)
    return round(sum(values) / len(values), 4) if values else 0.0


def evaluate_model(model, tokenizer, groups_, max_length: int,
                   batch_size: int = 16) -> tuple[list[list[float]], float]:
    import torch

    device = next(model.parameters()).device
    model.eval()
    scores: list[list[float]] = []
    started = time.perf_counter()
    with torch.inference_mode():
        for items in groups_:
            values = []
            for start in range(0, len(items), batch_size):
                chunk = items[start:start + batch_size]
                encoded = tokenizer([item["query"] for item in chunk],
                                    [item["claim"] for item in chunk],
                                    truncation=True, max_length=max_length,
                                    padding=True, return_tensors="pt")
                encoded = {key: value.to(device)
                           for key, value in encoded.items()}
                logits = model(**encoded).logits
                values.extend(float(value) for value in
                              logits.squeeze(-1).cpu().tolist())
            scores.append(values)
    return scores, round(time.perf_counter() - started, 1)


def baseline_scores(model, tokenizer, groups_, max_length: int,
                    batch_size: int = 16) -> list[list[float]]:
    """5 类 aligner 的期望分数：3·p(direct)+2·p(partial)+1·p(related)。"""
    import torch

    device = next(model.parameters()).device
    model.eval()
    scores: list[list[float]] = []
    with torch.inference_mode():
        for items in groups_:
            values = []
            for start in range(0, len(items), batch_size):
                chunk = items[start:start + batch_size]
                encoded = tokenizer([item["query"] for item in chunk],
                                    [item["claim"] for item in chunk],
                                    truncation=True, max_length=max_length,
                                    padding=True, return_tensors="pt")
                encoded = {key: value.to(device)
                           for key, value in encoded.items()}
                probs = model(**encoded).logits.softmax(dim=-1).cpu().tolist()
                values.extend(3 * row[0] + 2 * row[1] + 1 * row[2]
                              for row in probs[:len(chunk)])
            scores.append(values)
    return scores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aligner 排序学习")
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--model",
                        default="MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli")
    parser.add_argument("--cache", default="D:/ShiyuanData/models/hf")
    parser.add_argument("--output",
                        default="D:/ShiyuanData/models/km_ranker_v0_1")
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--groups-per-step", type=int, default=8)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--max-length", type=int, default=128)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--device", choices=("", "cpu", "cuda"), default="")
    parser.add_argument("--baseline-model", default="")
    parser.add_argument("--pair-weights", action="store_true",
                        help="按训练集标签对逆频率加权 pairwise 损失")
    parser.add_argument("--weight-mode", choices=("balance", "boost"),
                        default="balance",
                        help="balance 压低多数对；boost 只提升少数对")
    parser.add_argument("--weight-cap", type=float, default=10.0,
                        help="单个标签对的最大权重")
    parser.add_argument("--json", default="D:/ShiyuanData/evals/km_v0_1/ranker.json")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    records = km_dataset.load(Path(args.data))
    train_groups = groups([record for record in records
                           if record["task"] == "aligner"
                           and record["split"] == "train"])
    dev_groups = groups([record for record in records
                         if record["task"] == "aligner"
                         and record["split"] == "development"])
    if not train_groups or not dev_groups:
        print("没有可用的排序组", file=sys.stderr)
        return 2
    weights = (pair_type_weights(train_groups, cap=args.weight_cap,
                                 mode=args.weight_mode)
               if args.pair_weights else {})

    tokenizer = AutoTokenizer.from_pretrained(
        args.model, cache_dir=args.cache, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.model, num_labels=1, ignore_mismatched_sizes=True,
        cache_dir=args.cache, local_files_only=True)
    device = torch.device(
        args.device or ("cuda" if torch.cuda.is_available() else "cpu"))
    model.to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)

    def batch_loss(groups_batch: list[list[dict]]) -> torch.Tensor | None:
        items = [item for group in groups_batch for item in group]
        encoded = tokenizer([item["query"] for item in items],
                            [item["claim"] for item in items],
                            truncation=True, max_length=args.max_length,
                            padding=True, return_tensors="pt")
        encoded = {key: value.to(device) for key, value in encoded.items()}
        scores = model(**encoded).logits.squeeze(-1)
        losses = []
        offset = 0
        for group in groups_batch:
            for left in range(len(group)):
                for right in range(left + 1, len(group)):
                    delta = (SCORE[group[left]["label"]]
                             - SCORE[group[right]["label"]])
                    if delta:
                        pair_loss = torch.nn.functional.softplus(
                            -delta * (scores[offset + left]
                                      - scores[offset + right]))
                        if weights:
                            high, low = ((group[left], group[right])
                                         if delta > 0
                                         else (group[right], group[left]))
                            pair_loss = pair_loss * weights.get(
                                f"{high['label']}>{low['label']}", 1.0)
                        losses.append(pair_loss)
            offset += len(group)
        if not losses:
            return None
        return torch.stack(losses).mean()

    model.train()
    steps_per_epoch = max(1, len(train_groups) // args.groups_per_step)
    started = time.perf_counter()
    losses = []
    for epoch in range(args.epochs):
        random.shuffle(train_groups)
        for step in range(steps_per_epoch):
            batch = train_groups[step * args.groups_per_step:
                                 (step + 1) * args.groups_per_step]
            optimizer.zero_grad()
            loss = batch_loss(batch)
            if loss is None:
                continue
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach()))
            if (step + 1) % 25 == 0:
                print(f"[rank] {epoch + 1} {step + 1}/{steps_per_epoch} "
                      f"loss={sum(losses[-25:]) / len(losses[-25:]):.4f}",
                      file=sys.stderr, flush=True)
    duration = round(time.perf_counter() - started, 1)

    scores, eval_seconds = evaluate_model(model, tokenizer, dev_groups,
                                          args.max_length)
    result = {
        "model": args.model, "epochs": args.epochs,
        "groups_per_step": args.groups_per_step, "lr": args.lr,
        "max_length": args.max_length, "seed": args.seed,
        "pair_type_weights": weights,
        "pair_weight_mode": args.weight_mode if weights else "",
        "train_groups": len(train_groups), "dev_groups": len(dev_groups),
        "pairwise_accuracy": pairwise_accuracy(dev_groups, scores),
        "pairwise_by_type": pairwise_by_type(dev_groups, scores),
        "ndcg@3": ndcg(dev_groups, scores),
        "train_seconds": duration, "eval_seconds": eval_seconds,
        "device": device.type,
    }
    if args.baseline_model:
        baseline = AutoModelForSequenceClassification.from_pretrained(
            args.baseline_model, cache_dir="D:/ShiyuanData/models",
            local_files_only=True)
        baseline_tokenizer = AutoTokenizer.from_pretrained(
            args.baseline_model, cache_dir="D:/ShiyuanData/models",
            local_files_only=True)
        baseline.to(device)
        expected = baseline_scores(baseline, baseline_tokenizer, dev_groups,
                                   args.max_length)
        result["baseline"] = {
            "model": args.baseline_model,
            "pairwise_accuracy": pairwise_accuracy(dev_groups, expected),
            "pairwise_by_type": pairwise_by_type(dev_groups, expected),
            "ndcg@3": ndcg(dev_groups, expected),
        }

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(output))
    tokenizer.save_pretrained(str(output))
    (output / "metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    target = Path(args.json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    if args.report:
        baseline = result.get("baseline") or {}
        by_type = result["pairwise_by_type"]
        base_by_type = baseline.get("pairwise_by_type") or {}
        lines = [
            "# SourceLoom-KM Aligner 排序学习（LTR）",
            "",
            f"- 模型：`{args.model}`；train {len(train_groups)} 组 / dev "
            f"{len(dev_groups)} 组；max_length {args.max_length}；"
            f"epochs {args.epochs}；lr {args.lr}；"
            f"pair_weights {'on' if weights else 'off'}"
            f"（{args.weight_mode}，cap {args.weight_cap}）",
            f"- 训练 {duration} s；评测 {eval_seconds} s；设备 {device.type}",
            "",
            "| 指标 | 本模型 | 基线（aligner v3 期望分数） |",
            "| --- | ---: | ---: |",
            f"| Pairwise Accuracy | {result['pairwise_accuracy']} | "
            f"{baseline.get('pairwise_accuracy', '-')} |",
            f"| NDCG@3 | {result['ndcg@3']} | {baseline.get('ndcg@3', '-')} |",
            "",
            "| 标签对 | 本模型 | 基线 | 对数 |",
            "| --- | ---: | ---: | ---: |",
        ]
        for key, item in by_type.items():
            lines.append(
                f"| {key} | {item['accuracy']} | "
                f"{(base_by_type.get(key) or {}).get('accuracy', '-')} | "
                f"{item['pairs']} |")
        lines.extend([
            "",
            "## 说明",
            "",
            "- 标签序：direct 3 > partial 2 > related 1 > mismatch 0；",
            "- 组内大多数只有 direct/related 两类，mismatch 组仅 127，"
            "总体指标需结合分标签对结果看；",
            "- 这是规则标签上的排序评测，不是人工 Gold。",
            "",
        ])
        report = Path(args.report)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
