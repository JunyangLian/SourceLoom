"""未达生产门禁的 Verifier 以 Advisory 方式参与证据核验的软件收益实验。

背景：T2 verifier（dev 0.9153 / frozen 0.81）没有达到 95% 精度门槛，
`shiyuan.embedded` 会拒绝加载它。本脚本验证一种不破坏门禁的过渡方式：

- 确定性规则给出最终结论；
- 模型只在“与确定性结论不一致”时打旗标，交人工复核；
- 统计旗标能否覆盖确定性错误（错误覆盖率）以及带来多少额外复核（误导旗标）。

数据复用 `evidence_verification_eval` 的 Gold Atom 构造：正例是原文引文，
负例是数值/年份/否定等确定性变异，annotation_status=rule_verified，**不是人工 Gold**。
因此结论只能用于判断“Advisory 是否有软件收益”，不能当作生产验收或 95% 精度证据。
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

from benchmarks import evidence_verification_eval as base  # noqa: E402

LABEL_NAMES = ("supported", "contradicted", "insufficient", "ambiguous")


def is_numeric_dump(text: str, threshold: float = 0.5) -> bool:
    """数字/分隔符占比过半的表格转储：NLI 没有语义，应交给确定性规则。"""
    stripped = "".join((text or "").split())
    if not stripped:
        return True
    marked = sum(1 for char in stripped
                 if char.isdigit() or char in "|.,%-_/:()[]")
    return marked / len(stripped) > threshold


def _gated(pairs: list[dict], rows: list[dict]) -> tuple[list, list]:
    kept = [(pair, row) for pair, row in zip(pairs, rows)
            if not is_numeric_dump(pair.quote)
            and not is_numeric_dump(pair.statement)]
    return [pair for pair, _ in kept], [row for _, row in kept]


def advisory_summary(pairs: list[base.Pair], det_rows: list[dict],
                     model_rows: list[dict]) -> dict:
    """确定性结论不变，只统计模型异议旗标的收益与负担。"""
    deterministic_errors = flags = informative = misleading = 0
    for pair, det, model in zip(pairs, det_rows, model_rows):
        det_ok = det["pred"] == pair.label
        model_ok = model["pred"] == pair.label
        if not det_ok:
            deterministic_errors += 1
        if det["pred"] != model["pred"]:
            flags += 1
            if model_ok and not det_ok:
                informative += 1
            elif det_ok and not model_ok:
                misleading += 1
    return {
        "pairs": len(pairs),
        "deterministic_errors": deterministic_errors,
        "flags": flags,
        "informative_flags": informative,
        "misleading_flags": misleading,
        "error_coverage": round(informative / deterministic_errors, 4)
        if deterministic_errors else 0.0,
        "flag_precision": round(informative / flags, 4) if flags else 0.0,
        "review_rate": round(flags / len(pairs), 4) if pairs else 0.0,
    }


def _load_model(path: str, cache: str, device: str):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        path, cache_dir=cache, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        path, cache_dir=cache, local_files_only=True)
    model.to(torch.device(device)).eval()
    return model, tokenizer


def predict(model, tokenizer, pairs: list[base.Pair], *, device: str,
            threshold: float = 0.5, max_length: int = 512,
            batch_size: int = 8) -> tuple[list[dict], list[float]]:
    import torch

    target = torch.device(device)
    rows: list[dict] = []
    latencies: list[float] = []
    with torch.inference_mode():
        for start in range(0, len(pairs), batch_size):
            chunk = pairs[start:start + batch_size]
            encoded = tokenizer(
                [pair.quote for pair in chunk],
                [pair.statement for pair in chunk],
                truncation=True, max_length=max_length, padding=True,
                return_tensors="pt")
            encoded = {key: value.to(target) for key, value in encoded.items()}
            begin = time.perf_counter()
            probabilities = model(**encoded).logits.softmax(dim=-1)
            if target.type == "cuda":
                torch.cuda.synchronize()
            elapsed = (time.perf_counter() - begin) * 1000 / len(chunk)
            for offset, pair in enumerate(chunk):
                probs = probabilities[offset].cpu().tolist()
                rows.append({
                    "label": pair.label,
                    "mutation": pair.mutation,
                    "pred": int(probs[0] >= threshold),
                    "prob": round(probs[0], 4),
                    "argmax": LABEL_NAMES[max(
                        range(len(probs)), key=probs.__getitem__)],
                })
                latencies.append(elapsed)
    return rows, latencies


def _mutation_errors(rows: list[dict]) -> dict:
    errors: dict[str, dict] = {}
    for row in rows:
        if row["label"] == 1:
            continue
        item = errors.setdefault(row["mutation"], {"total": 0,
                                                   "false_support": 0})
        item["total"] += 1
        item["false_support"] += 1 if row["pred"] == 1 else 0
    return errors


def _report(path: Path, result: dict) -> None:
    lines = [
        "# Verifier Advisory 软件收益实验（Phase E）",
        "",
        f"- 模型：`{result['model']}`；阈值 {result['threshold']}；"
        f"设备 {result['device']}；max_length {result['max_length']}",
        f"- Gold Atom：{result['atoms']} 条（rule_verified，非人工 Gold）",
        f"- 证据对：开发 {result['audit']['dev']['pairs']} / "
        f"测试 {result['audit']['test']['pairs']}；"
        f"测试集独立陈述正例 {result['audit']['test']['independent']} 条",
        "",
        "## 直接给结论的对照（只作参考，不进入生产）",
        "",
        "| 方案 | Accuracy | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, data in result["test_scores"].items():
        lines.append(f"| {name} | {data['accuracy']} | {data['precision']} | "
                     f"{data['recall']} | {data['f1']} |")
    lines.extend([
        "",
        f"- 模型 CPU/GPU 延迟：P50 {result['latency']['p50']} ms、"
        f"P95 {result['latency']['p95']} ms；",
        "",
        "## Advisory：确定性结论不变，只把模型异议送人工复核",
        "",
        "| 数据 | 确定性错误 | 模型旗标 | 有效告警 | 误导旗标 | 错误覆盖率 | 旗标准确率 | 复核率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for split in ("dev", "test"):
        item = result["advisory"][split]
        lines.append(
            f"| {split} | {item['deterministic_errors']} | {item['flags']} | "
            f"{item['informative_flags']} | {item['misleading_flags']} | "
            f"{item['error_coverage']} | {item['flag_precision']} | "
            f"{item['review_rate']} |")
    lines.extend([
        "",
        "## 内容门禁：数字/分隔符占比 > 50% 的证据对不交给模型",
        "",
        "| 数据 | 保留 / 排除 | 模型 Acc | 确定性错误 | 旗标 | 有效告警 | 误导 | 错误覆盖率 | 旗标准确率 | 复核率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for split in ("dev", "test"):
        item = result["gated"][split]
        adv = item["advisory"]
        score = item["scores"]["verifier_advisory"]
        lines.append(
            f"| {split} | {item['pairs']} / {item['excluded']} | "
            f"{score['accuracy']} | {adv['deterministic_errors']} | "
            f"{adv['flags']} | {adv['informative_flags']} | "
            f"{adv['misleading_flags']} | {adv['error_coverage']} | "
            f"{adv['flag_precision']} | {adv['review_rate']} |")
    lines.extend([
        "",
        "## 测试集各类变异的误判（模型直接判断，阈值 "
        f"{result['threshold']}）",
        "",
        "| 变异 | 条数 | 判为支持（应为 0） |",
        "| --- | ---: | ---: |",
    ])
    for mutation, count in result["test_mutation_errors"].items():
        lines.append(f"| {mutation} | {count['total']} | "
                     f"{count['false_support']} |")
    lines.extend([
        "",
        "## 结论与限制",
        "",
    ])
    gated = result["gated"]["test"]
    score = gated["scores"]["verifier_advisory"]
    adv = gated["advisory"]
    beneficial = (adv["flag_precision"] >= 0.8
                  and score["accuracy"] >= 0.9
                  and adv["error_coverage"] >= 0.9)
    verdict = ("该小样本上门禁后 Advisory 有正收益（错误覆盖完整、旗标准确率高、"
               "复核率低），但样本量小且非人工 Gold，不能据此接入；"
               if beneficial else
               "门禁也无法让 Advisory 变得划算；")
    lines.append(
        f"- 内容门禁排除 {gated['excluded']}/{result['audit']['test']['pairs']} "
        f"测试对；保留的 {gated['pairs']} 对自然语言证据上，模型 Acc "
        f"{score['accuracy']}、旗标准确率 {adv['flag_precision']}、"
        f"复核率 {adv['review_rate']}，{verdict}")
    lines.extend([
        "- 本实验只验证“Advisory 是否值得接入”，不改变 `embedded` 门禁：",
        "  模型仍未达到 Precision ≥ 0.95、未完成人工 Gold，生产链路必须回退确定性能力；",
        "- 正例来自 Gold Atom 的原文引文（与引文相同或互为子串），负例是规则变异，",
        "  两者都不是人工 Gold；指标只说明对“明显改写”的拒绝能力；",
        "- 错误覆盖率分母是确定性规则在测试集上的错误数，样本量小，波动大；",
        "- 旗标准确率低时人工负担高，不能只看覆盖率；",
        "- 真实语料仅本地推理，未上传外部服务。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def run(atoms_path: Path, *, model_path: str, cache: str, device: str,
        threshold: float, max_length: int) -> dict:
    atoms = [json.loads(line) for line in
             atoms_path.open(encoding="utf-8") if line.strip()]
    dev, test = base.build_pairs(atoms)
    det_dev = base.deterministic(dev)
    det_test = base.deterministic(test)
    model, tokenizer = _load_model(model_path, cache, device)
    model_dev, _ = predict(model, tokenizer, dev, device=device,
                           threshold=threshold, max_length=max_length)
    model_test, latencies = predict(model, tokenizer, test, device=device,
                                    threshold=threshold,
                                    max_length=max_length)
    hybrid = [{**row, "pred": int(bool(row["pred"]) and bool(det["pred"]))}
              for row, det in zip(model_test, det_test)]
    gated_dev, gated_dev_model = _gated(dev, model_dev)
    gated_dev_det = base.deterministic(gated_dev)
    gated_test, gated_test_model = _gated(test, model_test)
    gated_test_det = base.deterministic(gated_test)
    return {
        "model": model_path,
        "threshold": threshold,
        "device": device,
        "max_length": max_length,
        "atoms": len(atoms),
        "audit": {"dev": base._audit(dev), "test": base._audit(test)},
        "test_scores": {
            "deterministic": base._metric(det_test),
            "verifier_advisory": base._metric(model_test),
            "deterministic_and_verifier": base._metric(hybrid),
        },
        "advisory": {
            "dev": advisory_summary(dev, det_dev, model_dev),
            "test": advisory_summary(test, det_test, model_test),
        },
        "gated": {
            "dev": {
                "pairs": len(gated_dev),
                "excluded": len(dev) - len(gated_dev),
                "scores": {"verifier_advisory": base._metric(gated_dev_model)},
                "advisory": advisory_summary(gated_dev, gated_dev_det,
                                             gated_dev_model),
            },
            "test": {
                "pairs": len(gated_test),
                "excluded": len(test) - len(gated_test),
                "scores": {"verifier_advisory": base._metric(gated_test_model)},
                "advisory": advisory_summary(gated_test, gated_test_det,
                                             gated_test_model),
            },
        },
        "latency": {
            "p50": base._percentile(latencies, 0.5),
            "p95": base._percentile(latencies, 0.95),
        },
        "test_mutation_errors": _mutation_errors(model_test),
        "argmax_counts": {
            name: sum(1 for row in model_test if row["argmax"] == name)
            for name in LABEL_NAMES
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifier Advisory 收益实验")
    parser.add_argument("--atoms",
                        default="D:/ShiyuanData/evals/gold_atoms_dev.jsonl")
    parser.add_argument("--model",
                        default="D:/ShiyuanData/models/km_t2_lora_v0_1/merged")
    parser.add_argument("--cache", default="D:/ShiyuanData/models")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument("--json",
                        default="D:/ShiyuanData/evals/km_v0_1/advisory.json")
    parser.add_argument("--report", default="../docs/benchmarks/"
                                            "km_advisory_v0_1.md")
    args = parser.parse_args(argv)
    result = run(Path(args.atoms), model_path=args.model, cache=args.cache,
                 device=args.device, threshold=args.threshold,
                 max_length=args.max_length)
    target = Path(args.json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    _report(Path(args.report), result)
    print(json.dumps({"test_scores": result["test_scores"],
                      "advisory": result["advisory"],
                      "latency": result["latency"],
                      "argmax_counts": result["argmax_counts"],
                      "errors": result["test_mutation_errors"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
