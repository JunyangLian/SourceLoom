"""Verifier 的 Precision–Recall 与 95% 精度门禁可行性。

生产验收要求 `supported` 的 Precision ≥ 0.95。本脚本按 `supported` 为正类，
在不同阈值下计算 Precision / Recall / 预测为正的比例，并回答两个问题：

1. 在给定 split 上，是否存在达到 Precision ≥ 0.95 的阈值；
2. 若存在，该阈值下的 Recall 是多少（即能保多少证据）。

注意：
- 阈值是在同一 split 上扫描的（in-sample），只用于判断“门禁是否可达”，
  不能当作调参后的泛化指标；正式验收必须在人工冻结集上重新扫描；
- 标签可能是 rule/llm 生成，不是人工 Gold；结论只说明当前模型/数据的上限。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_eval, km_train  # noqa: E402

THRESHOLDS = (0.3, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99)


def binary_metrics(labels: list[int], probs: list[float],
                   threshold: float) -> dict:
    tp = fp = fn = tn = 0
    for label, prob in zip(labels, probs):
        pred = prob >= threshold
        if label == 1 and pred:
            tp += 1
        elif label == 0 and pred:
            fp += 1
        elif label == 1:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"threshold": threshold, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4),
            "positive_rate": round((tp + fp) / len(labels), 4) if labels else 0.0}


def best_threshold(labels: list[int], probs: list[float],
                   target: float = 0.95) -> dict | None:
    """在可达精度下找召回最高的阈值；没有阈值达到 target 时返回 None。"""
    best = None
    for threshold in sorted({prob for prob in probs}, reverse=True):
        item = binary_metrics(labels, probs, threshold)
        if item["precision"] < target:
            continue
        if best is None or item["recall"] > best["recall"]:
            best = item
    return best


def margin_sweep(dev_labels: list[int], dev_probs: list[float],
                 frozen_labels: list[int], frozen_probs: list[float],
                 targets: tuple[float, ...] = (0.95, 0.96, 0.97, 0.98, 0.99)
                 ) -> list[dict]:
    """dev 上按不同精度目标选阈值，再看 frozen 的精度/召回。

    用于回答：为了跨 split 保住 95% 精度，dev 端需要预留多少精度余量。
    """
    rows = []
    for target in targets:
        best = best_threshold(dev_labels, dev_probs, target)
        rows.append({
            "target": target,
            "dev": best,
            "frozen": (binary_metrics(frozen_labels, frozen_probs,
                                      best["threshold"]) if best else None),
        })
    return rows


def _supported_index(model, order: list[str]) -> int:
    """返回模型原始 logits 中对应 `supported` 的下标。"""
    mapping = km_eval._prediction_map(model, order)
    target = order.index("supported")
    for raw, mapped in mapping.items():
        if mapped == target:
            return raw
    raise SystemExit("模型没有可映射到 supported 的输出")


def collect(records: list[dict], model, tokenizer, *, task: str,
            batch_size: int, max_length: int) -> tuple[list[int], list[float]]:
    import torch

    order = km_train.LABEL_ORDER[task]
    index = order.index("supported")
    raw = _supported_index(model, order)
    device = next(model.parameters()).device
    model.eval()
    labels: list[int] = []
    probs: list[float] = []
    with torch.inference_mode():
        for start in range(0, len(records), batch_size):
            chunk = records[start:start + batch_size]
            texts = [km_train._texts(record, task) for record in chunk]
            encoded = tokenizer([item[0] for item in texts],
                                [item[1] for item in texts],
                                truncation=True, max_length=max_length,
                                padding=True, return_tensors="pt")
            encoded = {key: value.to(device) for key, value in encoded.items()}
            scores = model(**encoded).logits.softmax(dim=-1)[:, raw]
            probs.extend(float(value) for value in scores.cpu().tolist())
            labels.extend(1 if record["label"] == order[index] else 0
                          for record in chunk)
    return labels, probs


def run(data: Path, model_name: str, *, splits: tuple[str, ...],
        cache: str, device: str, batch_size: int, max_length: int,
        target: float = 0.95, language: str = "", domain: str = "",
        rows_out: str = "") -> dict:
    import torch
    from transformers import (AutoConfig, AutoModelForSequenceClassification,
                              AutoTokenizer)

    tokenizer = AutoTokenizer.from_pretrained(
        model_name, cache_dir=cache, local_files_only=True)
    config = AutoConfig.from_pretrained(
        model_name, cache_dir=cache, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        model_name, config=config, cache_dir=cache, local_files_only=True)
    resolved = torch.device(device or
                            ("cuda" if torch.cuda.is_available() else "cpu"))
    model.to(resolved)
    records = km_dataset.load(data)
    result = {"model": model_name, "target_precision": target,
              "device": resolved.type, "language": language,
              "domain": domain, "splits": {}}
    collected: dict[str, tuple[list[int], list[float]]] = {}
    if rows_out:
        Path(rows_out).parent.mkdir(parents=True, exist_ok=True)
        Path(rows_out).unlink(missing_ok=True)
    for split in splits:
        rows = [record for record in records
                if record["split"] == split and record["task"] == "verifier"
                and (not language or record.get("language") == language)
                and (not domain or record.get("domain") == domain)]
        if not rows:
            result["splits"][split] = {"status": "no_data"}
            continue
        labels, probs = collect(rows, model, tokenizer, task="verifier",
                                batch_size=batch_size, max_length=max_length)
        collected[split] = (labels, probs)
        if rows_out:
            with Path(rows_out).open("a", encoding="utf-8") as handle:
                for record, label, prob in zip(rows, labels, probs):
                    handle.write(json.dumps({
                        "split": split, "id": record.get("id"),
                        "domain": record.get("domain"),
                        "language": record.get("language"),
                        "label": record.get("label"), "positive": label,
                        "prob": round(prob, 4),
                        "pred": int(prob >= 0.5),
                        "claim": record.get("claim"),
                        "query": record.get("query"),
                        "premise": str(record.get("premise") or "")[:400],
                    }, ensure_ascii=False) + "\n")
        sweep = [binary_metrics(labels, probs, threshold)
                 for threshold in THRESHOLDS]
        best = best_threshold(labels, probs, target)
        result["splits"][split] = {
            "rows": len(rows),
            "positives": sum(labels),
            "sweep": sweep,
            "best": best,
            "reachable": best is not None,
        }
    if "development" in collected and "frozen_test" in collected:
        labels, probs = collected["frozen_test"]
        dev_labels, dev_probs = collected["development"]
        dev_best = result["splits"]["development"]["best"]
        result["transfer"] = {
            "dev_best_threshold": dev_best["threshold"] if dev_best else None,
            "frozen_at_dev_best": binary_metrics(
                labels, probs, dev_best["threshold"]) if dev_best else None,
            "frozen_at_target": binary_metrics(labels, probs, target),
            "margins": margin_sweep(dev_labels, dev_probs, labels, probs),
        }
    return result


def _report(path: Path, result: dict) -> None:
    target = result["target_precision"]
    lines = [
        "# Verifier 的 Precision–Recall 与生产门禁",
        "",
        f"- 模型：`{result['model']}`；设备 {result['device']}；"
        f"目标 Precision ≥ {target}"
        + (f"；语言过滤：`{result['language']}`" if result.get("language") else "")
        + (f"；领域过滤：`{result['domain']}`" if result.get("domain") else ""),
        "- 正类：`supported`；阈值在同一 split 上扫描（in-sample），"
        "只判断门禁是否可达，不是泛化结果。",
        "",
    ]
    for split, data in result["splits"].items():
        if data.get("status") == "no_data":
            lines.extend([f"## {split}", "", "- 无数据", ""])
            continue
        lines.extend([
            f"## {split}",
            "",
            f"- 样本 {data['rows']}，其中 positive {data['positives']}；",
            f"- 可达 Precision ≥ {target}：**{data['reachable']}**"
            + ("" if data["reachable"] else "（没有任何阈值达到）"),
            "",
            "| 阈值 | Precision | Recall | F1 | 预测为正比例 | TP | FP | FN |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for item in data["sweep"]:
            lines.append(
                f"| {item['threshold']} | {item['precision']} | "
                f"{item['recall']} | {item['f1']} | {item['positive_rate']} | "
                f"{item['tp']} | {item['fp']} | {item['fn']} |")
        best = data["best"]
        if best:
            lines.extend([
                "",
                f"- 最高召回：阈值 {best['threshold']}，Precision "
                f"{best['precision']}，Recall {best['recall']}，"
                f"F1 {best['f1']}，预测为正 {best['tp'] + best['fp']}/"
                f"{data['rows']}；",
            ])
        else:
            lines.append("- 当前 split 上无法达到目标精度。")
        lines.append("")
    transfer = result.get("transfer")
    if transfer:
        lines.extend([
            "## 阈值迁移（development 选阈值 → frozen_test）",
            "",
        ])
        if transfer["frozen_at_dev_best"]:
            best = transfer["frozen_at_dev_best"]
            lines.append(
                f"- dev 最佳阈值 {transfer['dev_best_threshold']:.4f} 用到 frozen："
                f"Precision {best['precision']}，Recall {best['recall']}，"
                f"F1 {best['f1']}；")
        fixed = transfer["frozen_at_target"]
        lines.append(
            f"- 直接用阈值 {fixed['threshold']}：Precision {fixed['precision']}，"
            f"Recall {fixed['recall']}，F1 {fixed['f1']}。")
        margins = transfer.get("margins") or []
        if margins:
            lines.extend([
                "",
                "### 精度余量扫描（dev 目标精度 → frozen）",
                "",
                "| dev 目标精度 | dev 阈值 | dev P / R | frozen P / R |",
                "| ---: | ---: | --- | --- |",
            ])
            for row in margins:
                dev, frozen = row["dev"], row["frozen"]
                if not dev:
                    lines.append(f"| {row['target']} | 不可达 | - | - |")
                    continue
                frozen_text = (f"{frozen['precision']} / {frozen['recall']}"
                               if frozen else "-")
                lines.append(
                    f"| {row['target']} | {dev['threshold']:.4f} | "
                    f"{dev['precision']} / {dev['recall']} | {frozen_text} |")
        lines.append("")
    lines.extend([
        "## 说明",
        "",
        "- in-sample 扫描会高估阈值表现；泛化阈值必须在 development 调、在人工冻结集验收；",
        "- 精度余量表说明“dev 端要多保守才能跨 split 保住 0.95”，不是调参结果；",
        "- 标签不是人工 Gold 时，本表只说明模型/数据上限，不能作为生产准入证据；",
        "- 若不可达或召回过低，应回退确定性规则，而不是降低 Precision 门槛。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifier PR 与 95% 精度门禁")
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--model",
                        default="D:/ShiyuanData/models/km_t2_lora_v0_1/merged")
    parser.add_argument("--cache", default="D:/ShiyuanData/models")
    parser.add_argument("--splits", default="development,frozen_test")
    parser.add_argument("--language", choices=("", "zh", "en"), default="")
    parser.add_argument("--domain", default="")
    parser.add_argument("--rows-out", default="",
                        help="可选：逐条写出 label/prob/pred，用于失败案例")
    parser.add_argument("--device", choices=("", "cpu", "cuda"), default="")
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=384)
    parser.add_argument("--target", type=float, default=0.95)
    parser.add_argument("--json",
                        default="D:/ShiyuanData/evals/km_v0_1/precision.json")
    parser.add_argument("--report",
                        default="../docs/benchmarks/km_precision_v0_1.md")
    args = parser.parse_args(argv)
    result = run(Path(args.data), args.model,
                 splits=tuple(item.strip() for item in args.splits.split(",")
                              if item.strip()),
                 cache=args.cache, device=args.device,
                 batch_size=args.batch, max_length=args.max_length,
                 target=args.target, language=args.language,
                 domain=args.domain, rows_out=args.rows_out)
    target = Path(args.json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    _report(Path(args.report), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
