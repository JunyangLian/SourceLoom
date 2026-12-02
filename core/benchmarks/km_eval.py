"""SourceLoom-KM 通用评测：按 split/domain 输出指标与混淆矩阵。

用于 Colab 训练前后的 T0/T1/T2/T3 对照；只读 km_dataset schema。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_train  # noqa: E402


def _batched(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _prediction_map(model, order: list[str]) -> dict[int, int]:
    """把模型原生标签映射到 KM 标签；兼容 3 类原生头与 4 类微调头。"""
    mapping: dict[int, int] = {}
    for index, label in (model.config.id2label or {}).items():
        low = str(label).lower()
        target = None
        if "entail" in low:
            target = "supported"
        elif "neutral" in low:
            target = "insufficient"
        elif "contradict" in low:
            target = "contradicted"
        elif str(label) in order:
            target = str(label)
        elif int(index) < len(order):
            target = order[int(index)]
        if target in order:
            mapping[int(index)] = order.index(target)
    return mapping


def evaluate(records: list[dict], model, tokenizer, *, task: str,
             batch_size: int = 16, max_length: int = 384) -> dict:
    import torch

    order = km_train.LABEL_ORDER[task]
    label_map = {label: index for index, label in enumerate(order)}
    pred_map = _prediction_map(model, order)
    device = next(model.parameters()).device
    model.eval()
    rows = []
    with torch.inference_mode():
        for chunk in _batched(records, batch_size):
            texts = [km_train._texts(record, task) for record in chunk]
            encoded = tokenizer([item[0] for item in texts],
                                [item[1] for item in texts],
                                truncation=True, max_length=max_length,
                                padding=True, return_tensors="pt")
            encoded = {key: value.to(device)
                       for key, value in encoded.items()}
            logits = model(**encoded).logits
            raw = logits.argmax(dim=-1).tolist()
            preds = [pred_map.get(int(index), 0) for index in raw]
            for record, pred in zip(chunk, preds):
                rows.append({"record": record, "pred": pred,
                             "label": label_map[record["label"]]})
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["record"]["domain"]].append(row)
    result = {"overall": km_train._metrics(
        [row["label"] for row in rows], [row["pred"] for row in rows], order)}
    result["domains"] = {
        domain: km_train._metrics(
            [row["label"] for row in items],
            [row["pred"] for row in items], order)
        for domain, items in grouped.items()}
    return result


def run(path: Path, split: str, model_name: str, *, task: str = "verifier",
        batch_size: int = 16, max_length: int = 384,
        cache: str = "D:/ShiyuanData/models", device: str = "") -> dict:
    import torch
    from transformers import (AutoConfig, AutoModelForSequenceClassification,
                              AutoTokenizer)

    records = [record for record in km_dataset.load(path)
               if record.get("split") == split and record.get("task") == task]
    if not records:
        raise SystemExit(f"没有 {split}/{task} 数据")
    tokenizer = AutoTokenizer.from_pretrained(
        model_name, cache_dir=cache, local_files_only=True)
    config = AutoConfig.from_pretrained(
        model_name, cache_dir=cache, local_files_only=True)
    # 不覆盖原生分类头；T0 用 3 类 NLI 头，微调后 checkpoint 用 4 类头。
    model = AutoModelForSequenceClassification.from_pretrained(
        model_name, config=config, cache_dir=cache, local_files_only=True)
    device = torch.device(device or
                          ("cuda" if torch.cuda.is_available() else "cpu"))
    model.to(device)
    started = time.perf_counter()
    metrics = evaluate(records, model, tokenizer, task=task,
                       batch_size=batch_size, max_length=max_length)
    return {
        "model": model_name, "split": split, "task": task,
        "rows": len(records),
        "duration_seconds": round(time.perf_counter() - started, 1),
        "device": device.type,
        **metrics,
    }


def _report(path: Path, result: dict, title: str = "") -> None:
    heading = title or f"SourceLoom-KM 评测（{result['split']}）"
    lines = [
        f"# {heading}",
        "",
        f"- 模型：`{result['model']}`；split：`{result['split']}`；"
        f"样本 {result['rows']}；耗时 {result['duration_seconds']} s；",
        f"- 设备：{result['device']}",
        "",
        "## 总体",
        "",
        "| Accuracy | Macro-F1（固定类） | Macro-F1（有样本类） |",
        "| ---: | ---: | ---: |",
        f"| {result['overall']['accuracy']} | {result['overall']['macro_f1']} | "
        f"{result['overall'].get('macro_f1_present', '-')} |",
        "",
        "## 按领域",
        "",
        "| 领域 | Accuracy | Macro-F1（固定类） | Macro-F1（有样本类） |",
        "| --- | ---: | ---: | ---: |",
    ]
    for domain, metrics in result["domains"].items():
        lines.append(f"| {domain} | {metrics['accuracy']} | "
                     f"{metrics['macro_f1']} | "
                     f"{metrics.get('macro_f1_present', '-')} |")
    lines.extend(["", "## 混淆矩阵", ""])
    for domain, metrics in result["domains"].items():
        lines.append(f"**{domain}**（标签顺序：{metrics['labels']}）")
        lines.append("")
        for row in metrics["confusion"]:
            lines.append("- " + ", ".join(str(value) for value in row))
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KM 模型评测")
    parser.add_argument("--data", default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--split", default="frozen_test")
    parser.add_argument("--task", choices=("verifier", "aligner"),
                        default="verifier")
    parser.add_argument("--model",
                        default="MoritzLaurer/mDeBERTa-v3-base-mnli-xnli")
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=384)
    parser.add_argument("--cache", default="D:/ShiyuanData/models")
    parser.add_argument("--device", choices=("", "cpu", "cuda"), default="")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--title", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.data), args.split, args.model, task=args.task,
                 batch_size=args.batch, max_length=args.max_length,
                 cache=args.cache, device=args.device)
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result, title=args.title)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
