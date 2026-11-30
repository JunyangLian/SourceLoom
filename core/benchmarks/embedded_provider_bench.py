"""内嵌 Provider 打包推理路径的基准（不改质量结论）。

直接用 `embedded.Verifier` 加载打包目录，验证：
- tokenizer 与 ONNX 能否只靠包内文件离线加载；
- 预测是否与合并后的 ONNX 基线一致；
- 冷启动、热推理与 RSS。

注意：这里**绕过生产门禁**只为测加载路径；包仍是 experimental，
`embedded.load_verifier()` 依旧返回 None，生产不可用。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import embedded_models_eval as base  # noqa: E402
from benchmarks import independent_claims_eval as independent  # noqa: E402
from shiyuan import embedded  # noqa: E402


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def run(package: Path, baseline_model: Path, *, threads: int = 4) -> dict:
    import onnxruntime as ort

    os.environ["SHIYUAN_EMBEDDED_MODEL_DIR"] = str(package)
    manifest = json.loads((package / "manifest.json").read_text(
        encoding="utf-8"))
    ort.set_default_logger_severity(3)
    cold_start = time.perf_counter()
    verifier = embedded.Verifier(package, manifest)
    cold_load_ms = round((time.perf_counter() - cold_start) * 1000, 1)

    docs = independent.DOCS
    pairs = independent.PAIRS
    rows = []
    latencies = []
    first_ms = None
    for doc, claim, label, category in pairs:
        begin = time.perf_counter()
        result = verifier.verify(docs[doc], claim)
        elapsed = (time.perf_counter() - begin) * 1000
        if first_ms is None:
            first_ms = round(elapsed, 1)
        latencies.append(elapsed)
        rows.append({"claim": claim, "label": label, "category": category,
                     "pred": int(result["supported"]),
                     "entail_prob": result["entail_prob"]})

    baseline = base.run_onnx(Path(package.parent.parent), baseline_model,
                             threads=threads, pairs=[
                                 (doc, claim, label, category)
                                 for doc, claim, label, category in pairs],
                             docs=docs, decision="compare")
    agreement = None
    if baseline.get("status") == "ok":
        by_claim = {row["claim"]: row["pred"] for row in baseline["rows"]}
        shared = [row for row in rows if row["claim"] in by_claim]
        agreement = round(
            sum(1 for row in shared if row["pred"] == by_claim[row["claim"]])
            / len(shared), 4) if shared else None

    return {
        "package": str(package),
        "quality_status": manifest.get("quality_status"),
        "production_ready": embedded.status()["production_ready"],
        "cold_load_ms": cold_load_ms,
        "first_infer_ms": first_ms,
        "warm_p50_ms": _percentile(latencies, 0.5),
        "warm_p95_ms": _percentile(latencies, 0.95),
        "metrics": base._metrics(rows),
        "baseline_metrics": base._metrics(baseline.get("rows") or []),
        "agreement": agreement,
        "package_files": sorted(path.name for path in package.iterdir()),
    }


def _report(path: Path, result: dict) -> None:
    lines = [
        "# 内嵌 Provider 打包推理基准（Phase D）",
        "",
        f"- 包目录：`{result['package']}`；质量状态：`{result['quality_status']}`；",
        f"- 生产可用：{result['production_ready']}（门禁仍拒绝该包）；",
        f"- 冷加载：{result['cold_load_ms']} ms；首次推理："
        f"{result['first_infer_ms']} ms；",
        f"- 热推理 P50/P95：{result['warm_p50_ms']} / "
        f"{result['warm_p95_ms']} ms；",
        "",
        "| 集合 | Accuracy | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    metrics = result["metrics"]
    lines.append(f"| 独立 44（Provider） | {metrics['accuracy']} | "
                 f"{metrics['precision']} | {metrics['recall']} | "
                 f"{metrics['f1']} |")
    baseline = result["baseline_metrics"] or {}
    lines.append(f"| 独立 44（ONNX 基线） | {baseline.get('accuracy')} | "
                 f"{baseline.get('precision')} | {baseline.get('recall')} | "
                 f"{baseline.get('f1')} |")
    lines.extend([
        "",
        f"- 与 ONNX 基线逐条一致率：**{result['agreement']}**；",
        f"- 包内文件：{', '.join(result['package_files'])}；",
        "",
        "## 说明",
        "",
        "- 本基准直接实例化 Verifier，绕过生产门禁，只为验证离线加载路径；",
        "- 包仍是 experimental，`load_verifier()` 返回 None，生产不可用；",
        "- 质量结论不变：真实语料 Precision 未达 95%。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="内嵌 Provider 推理基准")
    parser.add_argument("--package", default="D:/ShiyuanData/models/embedded")
    parser.add_argument("--baseline",
                        default="D:/ShiyuanData/models/mdeberta_xnli_synth_lora.onnx")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.package), Path(args.baseline),
                 threads=args.threads)
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
