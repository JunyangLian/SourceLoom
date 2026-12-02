"""T0 + T2-p 两模型集成的 95% 精度门禁分析。

输入是 `km_precision_eval --rows-out` 生成的逐行 JSONL（同一数据、同一 split）。
支持 t0 / t2p / min / max / avg 五种打分，在 development 上调阈值，再看 frozen
的精度、召回与 Wilson 置信区间。

这里只做离线分析，不训练模型；结论用于判断 95% 精度门禁是否被“统计证明”，
而不是只看点估计。
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def load_rows(path: Path) -> dict[str, dict[str, dict]]:
    result: dict[str, dict[str, dict]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        result.setdefault(row["split"], {})[row["id"]] = row
    return result


def combine(t0: dict[str, dict], t2p: dict[str, dict], *,
            strategy: str, weight: float = 0.5
            ) -> list[tuple[float, bool]]:
    rows = []
    for key in sorted(set(t0) & set(t2p)):
        p0, p2 = float(t0[key]["prob"]), float(t2p[key]["prob"])
        if strategy == "t0":
            prob = p0
        elif strategy == "t2p":
            prob = p2
        elif strategy == "min":
            prob = min(p0, p2)
        elif strategy == "max":
            prob = max(p0, p2)
        elif strategy == "avg":
            prob = weight * p2 + (1 - weight) * p0
        else:
            raise ValueError(f"未知策略: {strategy}")
        rows.append((prob, t0[key]["label"] == "supported"))
    return rows


def best_threshold(rows: list[tuple[float, bool]],
                   target: float = 0.95) -> dict | None:
    best = None
    positives = sum(1 for _, label in rows if label)
    for threshold in sorted({prob for prob, _ in rows}, reverse=True):
        tp = sum(1 for prob, label in rows if label and prob >= threshold)
        fp = sum(1 for prob, label in rows if not label and prob >= threshold)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / positives if positives else 0.0
        if precision < target:
            continue
        if best is None or recall > best["recall"]:
            best = {"threshold": threshold, "precision": round(precision, 4),
                    "recall": round(recall, 4), "tp": tp, "fp": fp}
    return best


def wilson_interval(success: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total <= 0:
        return 0.0, 0.0
    p = success / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def evaluate(rows: list[tuple[float, bool]], threshold: float) -> dict:
    tp = sum(1 for prob, label in rows if label and prob >= threshold)
    fp = sum(1 for prob, label in rows if not label and prob >= threshold)
    fn = sum(1 for prob, label in rows if label and prob < threshold)
    tn = sum(1 for prob, label in rows if not label and prob < threshold)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    low, high = wilson_interval(tp, tp + fp)
    return {"threshold": round(threshold, 4), "tp": tp, "fp": fp, "fn": fn,
            "tn": tn, "precision": round(precision, 4),
            "recall": round(recall, 4),
            "wilson_low": round(low, 4), "wilson_high": round(high, 4),
            "accepted": tp + fp}


def run(t0_rows: Path, t2p_rows: Path, *, target: float = 0.95,
        report: Path | None = None, label: str = "T2-p") -> dict:
    t0 = load_rows(t0_rows)
    t2p = load_rows(t2p_rows)
    strategies = [("t0", 1.0), ("t2p", 1.0), ("min", 1.0),
                  ("max", 1.0), ("avg", 0.25), ("avg", 0.5), ("avg", 0.75)]
    rows = []
    for strategy, weight in strategies:
        dev = combine(t0.get("development", {}), t2p.get("development", {}),
                      strategy=strategy, weight=weight)
        frozen = combine(t0.get("frozen_test", {}), t2p.get("frozen_test", {}),
                         strategy=strategy, weight=weight)
        best = best_threshold(dev, target)
        if best is None:
            rows.append({"strategy": strategy, "weight": weight,
                         "status": "dev_target_unreachable"})
            continue
        frozen_result = evaluate(frozen, best["threshold"])
        rows.append({"strategy": strategy, "weight": weight,
                     "dev": best, "frozen": frozen_result})

    max_dev = combine(t0.get("development", {}), t2p.get("development", {}),
                      strategy="max")
    max_frozen = combine(t0.get("frozen_test", {}), t2p.get("frozen_test", {}),
                         strategy="max")
    margins = []
    for margin_target in (0.95, 0.96, 0.97, 0.98):
        best = best_threshold(max_dev, margin_target)
        if best is None:
            margins.append({"target": margin_target,
                            "status": "unreachable"})
            continue
        margins.append({"target": margin_target, "dev": best,
                        "frozen": evaluate(max_frozen, best["threshold"])})
    result = {"target": target, "label": label,
              "strategies": rows, "max_margins": margins}
    if report:
        _report(report, result)
    return result


def _report(path: Path, result: dict) -> None:
    label = result.get("label", "T2-p")
    lines = [
        f"# T0 + {label} 集成精度门禁",
        "",
        f"- dev 目标精度：{result['target']}；",
        f"- T0 = mDeBERTa 原生 3 类头；{label} = 第二个模型的逐行预测；",
        "- Wilson 区间是 95% 置信区间；`wilson_low >= 0.95` 才算统计上证明精度达标。",
        "",
        "## 各策略（dev 调阈值 → frozen）",
        "",
        "| 策略 | dev P / R | frozen P / R | frozen Wilson 低 | 接受数 |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for item in result["strategies"]:
        if item.get("status"):
            lines.append(f"| {item['strategy']} w={item['weight']} | — | — | — | — |")
            continue
        dev, frozen = item["dev"], item["frozen"]
        name = f"{item['strategy']} w={item['weight']}"
        lines.append(
            f"| {name} | {dev['precision']} / {dev['recall']} | "
            f"{frozen['precision']} / {frozen['recall']} | "
            f"{frozen['wilson_low']} | {frozen['accepted']} |")
    lines.extend([
        "",
        "## max 集成的阈值余量",
        "",
        "| dev 目标 | 阈值 | frozen P | frozen R | Wilson 低 | 接受数 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for item in result["max_margins"]:
        if item.get("status"):
            lines.append(f"| {item['target']} | — | — | — | — | — |")
            continue
        dev, frozen = item["dev"], item["frozen"]
        lines.append(
            f"| {item['target']} | {dev['threshold']} | {frozen['precision']} | "
            f"{frozen['recall']} | {frozen['wilson_low']} | {frozen['accepted']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 阈值只在 development 上选择，frozen 只用于复核；",
        "- 500 条 frozen 中只有约 120 条被接受，Wilson 区间很宽；",
        "- 点估计过 0.95 不等于统计证明过 0.95，需要更大的人工冻结集；",
        "- 本分析不训练模型，只读本地 rows JSONL。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T0 + T2-p 集成门禁分析")
    parser.add_argument("--t0-rows", required=True)
    parser.add_argument("--t2p-rows", required=True)
    parser.add_argument("--t2p-label", default="T2-p",
                        help="第二个模型在报告中的名称，例如 T3")
    parser.add_argument("--target", type=float, default=0.95)
    parser.add_argument("--report", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.t0_rows), Path(args.t2p_rows),
                 target=args.target, label=args.t2p_label,
                 report=Path(args.report) if args.report else None)
    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
