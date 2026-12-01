"""轻量 NLI 候选的实际评测：质量、ONNX 导出、CPU 延迟与内存。

默认候选：MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli（107M, MIT）。
在 controlled24 / semantic17 / independent44 / real_test53 上与已有 mDeBERTa
基线对比；ONNX 只验证一致率、延迟与体积。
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

from benchmarks import embedded_models_eval as base  # noqa: E402
from benchmarks import evidence_verification_eval as evidence  # noqa: E402
from benchmarks import independent_claims_eval as independent  # noqa: E402

DEFAULT_REPO = "MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli"


def _sets() -> dict[str, tuple[dict, list[tuple]]]:
    atoms_path = Path("D:/ShiyuanData/evals/gold_atoms_dev.jsonl")
    real = {}
    if atoms_path.exists():
        atoms = [json.loads(line) for line in
                 atoms_path.read_text(encoding="utf-8").splitlines()
                 if line.strip()]
        _, test_pairs = evidence.build_pairs(atoms)
        docs = {f"real_{index}": pair.quote
                for index, pair in enumerate(test_pairs)}
        real["real_test53"] = (docs, [
            (f"real_{index}", pair.statement, pair.label, pair.mutation)
            for index, pair in enumerate(test_pairs)])
    return {
        "controlled24": (base.DOCS, [(doc, claim, label, category)
                                     for doc, claim, label, category in base.PAIRS]),
        "semantic17": (base.DOCS, [(doc, claim, label, category) for doc, claim,
                                   label, category in base.SEMANTIC_PAIRS]),
        "independent44": (independent.DOCS, independent.PAIRS),
        **real,
    }


def _label_indices(config) -> tuple[int, int]:
    mapping = {str(label).lower(): int(index)
               for index, label in (config.id2label or {}).items()}
    entail = next((index for label, index in mapping.items()
                   if label.startswith("entail")), 0)
    contradiction = next((index for label, index in mapping.items()
                          if label.startswith("contradict")), 2)
    return entail, contradiction


def _batched(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def predict_torch(model, tokenizer, docs: dict, pairs: list[tuple], *,
                  entail: int, contradiction: int, batch_size: int = 8,
                  max_length: int = 256) -> tuple[list[dict], float]:
    import torch

    model.eval()
    rows = []
    timings = []
    with torch.inference_mode():
        for chunk in _batched(pairs, batch_size):
            premises = [docs[doc] for doc, *_ in chunk]
            claims = [claim for _, claim, *_ in chunk]
            encoded = tokenizer(premises, claims, truncation=True,
                                max_length=max_length, padding=True,
                                return_tensors="pt")
            begin = time.perf_counter()
            logits = model(**encoded).logits
            timings.append((time.perf_counter() - begin) * 1000)
            probs = torch.softmax(logits, dim=-1)
            for index, (_, claim, label, category) in enumerate(chunk):
                rows.append({
                    "claim": claim, "label": label, "category": category,
                    "pred": int(float(probs[index][entail])
                                >= float(probs[index][contradiction])),
                    "entail_prob": round(float(probs[index][entail]), 4),
                    "contradiction_prob": round(
                        float(probs[index][contradiction]), 4),
                })
    return rows, round(sum(timings) / len(timings), 1) if timings else 0.0


def export_onnx(model, tokenizer, target: Path) -> dict:
    import torch

    sample = tokenizer("示例原文。", "示例陈述。", truncation=True,
                       max_length=32, return_tensors="pt")
    begin = time.perf_counter()
    torch.onnx.export(
        model,
        (sample["input_ids"], sample["attention_mask"],
         sample.get("token_type_ids", torch.zeros_like(sample["input_ids"]))),
        str(target),
        input_names=["input_ids", "attention_mask", "token_type_ids"],
        output_names=["logits"],
        dynamic_axes={
            "input_ids": {0: "batch", 1: "sequence"},
            "attention_mask": {0: "batch", 1: "sequence"},
            "token_type_ids": {0: "batch", 1: "sequence"},
            "logits": {0: "batch"},
        },
        opset_version=17,
        do_constant_folding=True,
    )
    return {"seconds": round(time.perf_counter() - begin, 1),
            "bytes": target.stat().st_size}


def run_onnx(model_path: Path, tokenizer, docs: dict, pairs: list[tuple], *,
             entail: int, contradiction: int, threads: int = 4,
             max_length: int = 256) -> tuple[list[dict], float]:
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, threads)
    session = ort.InferenceSession(str(model_path), options,
                                   providers=["CPUExecutionProvider"])
    inputs = [item.name for item in session.get_inputs()]
    outputs = [item.name for item in session.get_outputs()]
    rows = []
    timings = []
    for doc, claim, label, category in pairs:
        encoded = tokenizer(docs[doc], claim, truncation=True,
                            max_length=max_length)
        feed = {}
        for name in inputs:
            if name == "input_ids":
                feed[name] = np.array([encoded["input_ids"]], dtype=np.int64)
            elif name == "attention_mask":
                feed[name] = np.array([encoded["attention_mask"]],
                                      dtype=np.int64)
            elif name == "token_type_ids":
                feed[name] = np.array([encoded.get(
                    "token_type_ids", [0] * len(encoded["input_ids"]))],
                    dtype=np.int64)
        begin = time.perf_counter()
        logits = session.run(outputs, feed)[0][0]
        timings.append((time.perf_counter() - begin) * 1000)
        probs = np.exp(logits) / np.exp(logits).sum()
        rows.append({
            "claim": claim, "label": label, "category": category,
            "pred": int(float(probs[entail]) >= float(probs[contradiction])),
            "entail_prob": round(float(probs[entail]), 4),
            "contradiction_prob": round(float(probs[contradiction]), 4),
        })
    return rows, round(sum(timings) / len(timings), 1)


def run(repo: str, cache: Path, output: Path, *, threads: int = 4) -> dict:
    import torch
    from transformers import (AutoModelForSequenceClassification,
                              AutoTokenizer)

    torch.set_num_threads(max(1, threads))
    tokenizer = AutoTokenizer.from_pretrained(repo, cache_dir=str(cache))
    model = AutoModelForSequenceClassification.from_pretrained(
        repo, cache_dir=str(cache))
    entail, contradiction = _label_indices(model.config)
    result = {"repo": repo, "params_m": round(
        sum(p.numel() for p in model.parameters()) / 1e6, 1),
        "entail_index": entail, "contradiction_index": contradiction,
        "sets": {}}
    sets = _sets()
    for name, (docs, pairs) in sets.items():
        rows, latency = predict_torch(model, tokenizer, docs, pairs,
                                      entail=entail,
                                      contradiction=contradiction,
                                      max_length=256)
        result["sets"][name] = {
            "torch": base._metrics(rows),
            "torch_batch_ms": latency,
        }
    export = export_onnx(model, tokenizer, output)
    result["onnx"] = {**export, "path": str(output)}
    for name in ("independent44", "real_test53"):
        if name not in sets:
            continue
        docs, pairs = sets[name]
        rows, latency = run_onnx(output, tokenizer, docs, pairs,
                                 entail=entail, contradiction=contradiction,
                                 threads=threads, max_length=256)
        torch_rows = [
            {"claim": row["claim"], "label": row["label"], "pred": row["pred"]}
            for row in predict_torch(model, tokenizer, docs, pairs,
                                     entail=entail,
                                     contradiction=contradiction,
                                     max_length=256)[0]]
        by_claim = {(row["claim"], row["label"]): row["pred"]
                    for row in torch_rows}
        shared = [(row["claim"], row["label"]) for row in rows
                  if (row["claim"], row["label"]) in by_claim]
        agreement = round(sum(
            1 for key in shared
            if by_claim[key] == next(row["pred"] for row in rows
                                     if (row["claim"], row["label"]) == key))
            / len(shared), 4) if shared else None
        result["sets"][name]["onnx"] = base._metrics(rows)
        result["sets"][name]["onnx_per_pair_ms"] = latency
        result["sets"][name]["agreement"] = agreement
    try:
        import psutil
        result["rss_mb"] = round(
            psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001
        result["rss_mb"] = 0.0
    return result


def _report(path: Path, result: dict) -> None:
    lines = [
        "# 轻量 NLI 候选实测（Phase A）",
        "",
        f"- 模型：`{result['repo']}`；参数 {result['params_m']}M；",
        f"- ONNX：{round((result.get('onnx') or {}).get('bytes', 0) / 1e6)} MB，"
        f"导出 {(result.get('onnx') or {}).get('seconds')} s；",
        f"- RSS：{result.get('rss_mb')} MB；",
        "",
        "## PyTorch 质量",
        "",
        "| 集合 | Accuracy | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, data in result["sets"].items():
        metrics = data["torch"]
        lines.append(f"| {name} | {metrics['accuracy']} | "
                     f"{metrics['precision']} | {metrics['recall']} | "
                     f"{metrics['f1']} |")
    lines.extend([
        "",
        "## ONNX 一致性与延迟",
        "",
        "| 集合 | ONNX Acc | 一致率 | 单对延迟 |",
        "| --- | ---: | ---: | ---: |",
    ])
    for name, data in result["sets"].items():
        if "onnx" not in data:
            continue
        lines.append(f"| {name} | {data['onnx']['accuracy']} | "
                     f"{data['agreement']} | {data['onnx_per_pair_ms']} ms |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 与 mDeBERTa 基线同一批集合，可直接对比；",
        "- 真实语料正例仍是引文复制，重点看负例误支持；",
        "- ONNX 只验证一致性/延迟/体积，不代表质量达标。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="轻量 NLI 候选实测")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--cache", default="D:/ShiyuanData/models/hf")
    parser.add_argument("--output",
                        default="D:/ShiyuanData/models/km_minilm_nli.onnx")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run(args.repo, Path(args.cache), Path(args.output),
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
