"""把 LoRA 适配器合并进 mDeBERTa 并导出 ONNX，验证部署路径。

检查：
- 合并后的 PyTorch 模型与 ONNX 在同一批评测集上的预测一致率；
- ONNX 的体积与延迟；
- 质量是否与探针一致（用于确认“微调产物可导出”，不代表达标）。

适配器与 ONNX 只保存在 D 盘，不提交仓库。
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
from benchmarks import nli_lora_probe as probe  # noqa: E402

MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"


def _agreement(left: list[dict], right: list[dict]) -> float:
    pairs = {(row["claim"], row["label"]): row["pred"] for row in left}
    matches = 0
    total = 0
    for row in right:
        key = (row["claim"], row["label"])
        if key in pairs:
            total += 1
            matches += int(pairs[key] == row["pred"])
    return round(matches / total, 4) if total else 0.0


def run(models: Path, adapter: Path, output: Path, *, threads: int = 4,
        max_length: int = 256) -> dict:
    import torch
    from peft import PeftModel
    from transformers import (AutoModelForSequenceClassification,
                              AutoTokenizer)

    torch.set_num_threads(max(1, threads))
    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME, cache_dir=str(models), local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        MODEL_NAME, cache_dir=str(models), local_files_only=True)
    model = PeftModel.from_pretrained(model, str(adapter))
    merged = model.merge_and_unload()
    merged.eval()

    sample = tokenizer("示例原文。", "示例陈述。", truncation=True,
                       max_length=32, return_tensors="pt")
    begin = time.perf_counter()
    torch.onnx.export(
        merged,
        (sample["input_ids"], sample["attention_mask"],
         sample.get("token_type_ids", torch.zeros_like(sample["input_ids"]))),
        str(output),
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
    export_seconds = round(time.perf_counter() - begin, 1)

    sets = {
        "independent44": (probe.independent.DOCS, probe.independent.PAIRS),
        "synthetic_test": probe.synthetic_groups(
            Path("D:/ShiyuanData/evals/synthetic_v0_7"), "test")[
                "synthetic_test"],
        "real_test53": probe.real_groups(
            Path("D:/ShiyuanData/evals/gold_atoms_dev.jsonl")).get(
                "real_test53"),
    }
    sets = {name: value for name, value in sets.items() if value}

    result: dict = {"export_seconds": export_seconds,
                    "bytes": output.stat().st_size, "sets": {}}
    for name, (docs, pairs) in sets.items():
        torch_rows, _ = probe.predict(merged, tokenizer, docs, pairs,
                                      max_length=max_length)
        onnx = base.run_onnx(models, output, threads=threads,
                             pairs=pairs, docs=docs, decision="compare")
        if onnx.get("status") != "ok":
            result["sets"][name] = {"onnx_status": onnx.get("status")}
            continue
        result["sets"][name] = {
            "torch": base._metrics(torch_rows),
            "onnx": base._metrics(onnx["rows"]),
            "agreement": _agreement(torch_rows, onnx["rows"]),
            "onnx_p50_ms": onnx.get("latency_p50_ms"),
        }
    return result


def _report(path: Path, result: dict) -> None:
    lines = [
        "# LoRA 合并导出 ONNX 验证（Phase C）",
        "",
        f"- 导出耗时：{result['export_seconds']} s；ONNX 体积："
        f"{round(result['bytes'] / 1e6)} MB；",
        "- 适配器只保存在 D 盘；本验证不改变“质量未达标、不得接入生产”的结论。",
        "",
        "| 集合 | PyTorch Acc | ONNX Acc | PyTorch F1 | ONNX F1 | 一致率 | ONNX P50 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, data in result["sets"].items():
        torch_metrics = data.get("torch") or {}
        onnx_metrics = data.get("onnx") or {}
        lines.append(
            f"| {name} | {torch_metrics.get('accuracy', '—')} | "
            f"{onnx_metrics.get('accuracy', '—')} | "
            f"{torch_metrics.get('f1', '—')} | {onnx_metrics.get('f1', '—')} | "
            f"{data.get('agreement', '—')} | {data.get('onnx_p50_ms', '—')} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 一致率是同一批 (claim,label) 上的预测一致性，不是 EXACT 数值一致；",
        "- ONNX 体积仍约 1.1 GB，动态/静态 INT8 已判负，分发体积问题未解决；",
        "- 导出成功只说明微调产物可部署，不代表证据核验达到 95% 精度。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="合并 LoRA 并导出 ONNX")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--adapter",
                        default="D:/ShiyuanData/models/adapters/shiyuan_nli_synth_probe")
    parser.add_argument("--output",
                        default="D:/ShiyuanData/models/mdeberta_xnli_synth_lora.onnx")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.models), Path(args.adapter), Path(args.output),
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
