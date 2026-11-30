"""证据核验阈值校准：开发集选 margin，测试集验证。

决策分数 = P(entail) - P(contradiction)；margin 越大越保守。
先在真实语料开发集（按文档家族与测试隔离）上选满足 Precision ≥ 0.95 的
最大 F1 阈值，再在测试集与独立 44 条上验证；同时报告默认 margin=0 的结果。

注意：真实语料正例仍是引文复制，召回会被构造抬高；本实验主要看负例误支持
能否在可接受召回下压到 95% 精度。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import embedded_models_eval as base  # noqa: E402
from benchmarks import evidence_verification_eval as evidence  # noqa: E402
from benchmarks import independent_claims_eval as independent  # noqa: E402

TARGET_PRECISION = 0.95


def pack_pairs(pairs: list) -> tuple[dict, list[tuple]]:
    docs = {}
    rows = []
    for index, pair in enumerate(pairs):
        doc_id = f"pair_{index}"
        docs[doc_id] = pair.quote
        rows.append((doc_id, pair.statement, pair.label, pair.mutation))
    return docs, rows


def predict(model: Path, models: Path, docs: dict,
            pairs: list[tuple], *, threads: int = 4) -> list[dict]:
    result = base.run_onnx(models, model, threads=threads, pairs=pairs,
                           docs=docs, decision="compare")
    if result.get("status") != "ok":
        raise SystemExit(f"推理失败：{result.get('reason')}")
    return result["rows"]


def sweep(rows: list[dict]) -> list[dict]:
    results = []
    for step in range(-100, 101):
        margin = step / 100
        scored = []
        for row in rows:
            score = row["entail_prob"] - row["contradiction_prob"]
            scored.append({**row, "pred": int(score >= margin)})
        metrics = base._metrics(scored)
        metrics["margin"] = margin
        results.append(metrics)
    return results


def select(results: list[dict], *, target: float = TARGET_PRECISION) -> dict:
    feasible = [row for row in results if row["precision"] >= target]
    if feasible:
        best = max(feasible, key=lambda row: (row["f1"], row["recall"]))
        return {**best, "feasible": True}
    best = max(results, key=lambda row: (row["f1"], row["precision"]))
    return {**best, "feasible": False}


def evaluate_at(rows: list[dict], margin: float) -> dict:
    scored = [{**row, "pred": int(row["entail_prob"]
                                  - row["contradiction_prob"] >= margin)}
              for row in rows]
    return {**base._metrics(scored), "margin": margin}


def hybrid_at(rows: list[dict], det_rows: list[dict], margin: float) -> dict:
    scored = [{**row, "pred": int(
        bool(det["pred"]) and row["entail_prob"]
        - row["contradiction_prob"] >= margin)}
        for row, det in zip(rows, det_rows)]
    return {**base._metrics(scored), "margin": margin}


def run(models: Path, model: Path, atoms: Path, *,
        threads: int = 4) -> dict:
    atoms_rows = [json.loads(line) for line in
                  atoms.read_text(encoding="utf-8").splitlines() if line.strip()]
    dev_pairs, test_pairs = evidence.build_pairs(atoms_rows)
    dev_docs, dev_rows = pack_pairs(dev_pairs)
    test_docs, test_rows = pack_pairs(test_pairs)
    indep_docs, indep_rows = pack_pairs([
        type("P", (), {"quote": independent.DOCS[doc], "statement": claim,
                       "label": label, "mutation": category})()
        for doc, claim, label, category in independent.PAIRS])

    dev = predict(model, models, dev_docs, dev_rows, threads=threads)
    test = predict(model, models, test_docs, test_rows, threads=threads)
    indep = predict(model, models, indep_docs, indep_rows, threads=threads)

    dev_sweep = sweep(dev)
    chosen = select(dev_sweep)
    test_det = evidence.deterministic(test_pairs)
    indep_det = [{"label": label,
                  "pred": base.deterministic(independent.DOCS[doc], claim)[0]}
                 for doc, claim, label, _ in independent.PAIRS]
    return {
        "model": str(model),
        "dev_pairs": len(dev),
        "test_pairs": len(test),
        "independent_pairs": len(indep),
        "dev": {"chosen": chosen, "default": evaluate_at(dev, 0.0)},
        "test": {"at_chosen": evaluate_at(test, chosen["margin"]),
                 "default": evaluate_at(test, 0.0),
                 "hybrid_default": hybrid_at(test, test_det, 0.0),
                 "hybrid_chosen": hybrid_at(test, test_det, chosen["margin"])},
        "independent": {
            "at_chosen": evaluate_at(indep, chosen["margin"]),
            "default": evaluate_at(indep, 0.0),
            "hybrid_default": hybrid_at(indep, indep_det, 0.0),
            "hybrid_chosen": hybrid_at(indep, indep_det, chosen["margin"])},
        "dev_curve": [{"margin": row["margin"],
                       "precision": row["precision"],
                       "recall": row["recall"], "f1": row["f1"]}
                      for row in dev_sweep if row["margin"] % 0.1 == 0],
    }


def _report(path: Path, result: dict) -> None:
    chosen = result["dev"]["chosen"]
    lines = [
        "# 证据核验阈值校准（Phase C）",
        "",
        f"- 模型：`{Path(result['model']).name}`（LoRA 合并 ONNX）",
        f"- 开发集 {result['dev_pairs']} 对 → 选 margin = {chosen['margin']}；",
        f"- 测试集 {result['test_pairs']} 对；独立 44 对；",
        "- 正例仍是引文复制，Recall 被构造抬高；重点看负例误支持。",
        "",
        "## 开发集选择结果",
        "",
        "| margin | Precision | Recall | F1 | 满足 95% |",
        "| ---: | ---: | ---: | ---: | --- |",
        f"| {chosen['margin']} | {chosen['precision']} | {chosen['recall']} | "
        f"{chosen['f1']} | {chosen['feasible']} |",
        "",
        "## 测试集（开发集阈值迁移）",
        "",
        "| 方案 | margin | Accuracy | Precision | Recall | F1 | FP | FN |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, data in (("默认", result["test"]["default"]),
                       ("校准", result["test"]["at_chosen"]),
                       ("规则+NLI 默认", result["test"]["hybrid_default"]),
                       ("规则+NLI 校准", result["test"]["hybrid_chosen"])):
        lines.append(
            f"| {name} | {data['margin']} | {data['accuracy']} | "
            f"{data['precision']} | {data['recall']} | {data['f1']} | "
            f"{data['fp']} | {data['fn']} |")
    hybrid = result["test"]["hybrid_default"]
    if hybrid["precision"] == 1.0 and hybrid["recall"] == 1.0:
        lines.extend([
            "",
            "**注意：组合策略在测试集 1.0 是构造偏差**——真实负例由数字/年份改写，"
            "确定性规则天然能拒；正例又是引文复制。不能据此宣称生产可用，"
            "也不能说明模型学会了语义核验。",
        ])
    lines.extend([
        "",
        "## 独立 44（开发集阈值迁移）",
        "",
        "| 方案 | margin | Accuracy | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for name, data in (("默认", result["independent"]["default"]),
                       ("校准", result["independent"]["at_chosen"]),
                       ("规则+NLI 默认",
                        result["independent"]["hybrid_default"]),
                       ("规则+NLI 校准",
                        result["independent"]["hybrid_chosen"])):
        lines.append(
            f"| {name} | {data['margin']} | {data['accuracy']} | "
            f"{data['precision']} | {data['recall']} | {data['f1']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 阈值只在开发集选择，测试集不参与调参；",
        "- 若测试集 Recall 大幅下降，说明“95% 精度”是通过牺牲可用性换来的；",
        "- 正例复制偏差仍在，结果不能当作人工 Gold 结论。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="证据核验阈值校准")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--model",
                        default="D:/ShiyuanData/models/mdeberta_xnli_synth_lora.onnx")
    parser.add_argument("--atoms",
                        default="D:/ShiyuanData/evals/gold_atoms_dev.jsonl")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.models), Path(args.model), Path(args.atoms),
                 threads=args.threads)
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps({
        "dev": result["dev"],
        "test": result["test"],
        "independent": result["independent"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
