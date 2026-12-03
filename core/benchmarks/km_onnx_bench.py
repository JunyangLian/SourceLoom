"""T2 verifier 的 ONNX / 量化 / CPU 部署实测。

对已训练并合并的 checkpoint 做：
- FP32 ONNX 导出；
- FP16 转换（CPU EP 通常不支持，失败要如实记录）；
- INT8 动态量化（全量、选择性排除 embedding/classifier）；
- INT8 静态 QDQ 量化（用 dev 样本校准，验证动态量化失败是否可绕开）；
- 每档测体积、冷启动、单对 P50/P95、RSS、与 PyTorch 一致率、dev 准确率。

不伪造结果；任何一步失败都写进报告。
"""

from __future__ import annotations

import argparse
import gc
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_train  # noqa: E402


def _sample(records: list[dict], limit: int) -> list[dict]:
    if limit <= 0 or limit >= len(records):
        return records
    step = len(records) / limit
    return [records[int(index * step)] for index in range(limit)]


def _encode(tokenizer, records: list[dict], task: str, max_length: int,
            fixed: bool = False):
    texts = [km_train._texts(record, task) for record in records]
    return tokenizer([item[0] for item in texts],
                     [item[1] for item in texts],
                     truncation=True, max_length=max_length,
                     padding="max_length" if fixed else True,
                     return_tensors="pt")


def _torch_predict(model, tokenizer, records, task, max_length,
                   batch_size=16) -> tuple[list[int], list[float]]:
    import torch

    order = km_train.LABEL_ORDER[task]
    pred_map = {}
    for index, label in (model.config.id2label or {}).items():
        low = str(label).lower()
        if "entail" in low:
            pred_map[int(index)] = order.index("supported")
        elif "neutral" in low:
            pred_map[int(index)] = order.index("insufficient")
        elif "contradict" in low:
            pred_map[int(index)] = order.index("contradicted")
        elif str(label) in order:
            pred_map[int(index)] = order.index(str(label))
        else:
            pred_map[int(index)] = int(index) % len(order)
    preds, timings = [], []
    model.eval()
    with torch.inference_mode():
        for start in range(0, len(records), batch_size):
            chunk = records[start:start + batch_size]
            encoded = _encode(tokenizer, chunk, task, max_length)
            begin = time.perf_counter()
            logits = model(**encoded).logits
            timings.append((time.perf_counter() - begin) / max(1, len(chunk)))
            preds.extend(pred_map.get(int(value), 0)
                         for value in logits.argmax(dim=-1).tolist())
    return preds, timings


def _accuracy(records, preds, task) -> dict:
    order = km_train.LABEL_ORDER[task]
    index = {label: position for position, label in enumerate(order)}
    labels = [index[record["label"]] for record in records]
    return km_train._metrics(labels, preds, order)


def _export(model, tokenizer, output: Path, max_length: int) -> dict:
    import torch

    output.mkdir(parents=True, exist_ok=True)
    target = output / "model_fp32.onnx"
    sample = tokenizer("示例原文。", "示例陈述。", truncation=True,
                       max_length=32, return_tensors="pt")
    device = next(model.parameters()).device
    sample = {key: value.to(device) for key, value in sample.items()}
    inputs = (sample["input_ids"], sample["attention_mask"],
              sample.get("token_type_ids", torch.zeros_like(sample["input_ids"])))
    kwargs = {
        "input_names": ["input_ids", "attention_mask", "token_type_ids"],
        "output_names": ["logits"],
        "dynamic_axes": {
            "input_ids": {0: "batch", 1: "sequence"},
            "attention_mask": {0: "batch", 1: "sequence"},
            "token_type_ids": {0: "batch", 1: "sequence"},
            "logits": {0: "batch"},
        },
        "opset_version": 17,
        "do_constant_folding": True,
    }
    try:
        torch.onnx.export(model, inputs, str(target), dynamo=False, **kwargs)
    except TypeError:
        torch.onnx.export(model, inputs, str(target), **kwargs)
    return {"path": str(target), "bytes": target.stat().st_size}


def _fp16(source: Path, target: Path) -> dict:
    try:
        import onnx
        from onnxconverter_common import float16

        model = onnx.load(str(source))
        converted = float16.convert_float_to_float16(model, keep_io_types=True)
        onnx.save(converted, str(target))
        return {"path": str(target), "bytes": target.stat().st_size}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def _int8(source: Path, target: Path, selective: bool) -> dict:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    try:
        kwargs = {"weight_type": QuantType.QUInt8, "per_channel": True}
        if selective:
            import onnx

            model = onnx.load(str(source), load_external_data=False)
            exclude = [node.name for node in model.graph.node
                       if "embedding" in node.name.lower()
                       or "classifier" in node.name.lower()]
            if exclude:
                kwargs["nodes_to_exclude"] = exclude
        quantize_dynamic(str(source), str(target), **kwargs)
        return {"path": str(target), "bytes": target.stat().st_size,
                "selective": selective}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def _input_names(source: Path) -> set[str]:
    """读取 ONNX 图的真实输入名。

    torch.onnx.export 会剪掉模型 forward 未使用的输入（DeBERTa 常见：没有
    token_type_ids），校准数据若照旧塞三个键，quantize_static 会直接报
    `Invalid input name: token_type_ids`。
    """
    import onnx

    model = onnx.load(str(source), load_external_data=False)
    initializers = {item.name for item in model.graph.initializer}
    return {item.name for item in model.graph.input} - initializers


def _int8_static(source: Path, target: Path, tokenizer, records, task: str,
                 max_length: int, limit: int = 64) -> dict:
    import numpy as np
    from onnxruntime.quantization import (CalibrationDataReader, QuantFormat,
                                          QuantType, quantize_static)

    class Reader(CalibrationDataReader):
        def __init__(self, feeds):
            self.feeds = iter(feeds)

        def get_next(self):
            return next(self.feeds, None)

    names = _input_names(source)
    feeds = []
    samples = _sample(records, limit)
    for start in range(0, len(samples), 8):
        encoded = _encode(tokenizer, samples[start:start + 8], task,
                          max_length)
        input_ids = encoded["input_ids"].numpy().astype("int64")
        batch = {
            "input_ids": input_ids,
            "attention_mask": encoded["attention_mask"].numpy().astype("int64"),
            "token_type_ids": np.zeros_like(input_ids),
        }
        feeds.append({key: value for key, value in batch.items()
                      if key in names})
    try:
        quantize_static(
            str(source), str(target), Reader(feeds),
            quant_format=QuantFormat.QDQ, per_channel=True,
            activation_type=QuantType.QUInt8, weight_type=QuantType.QInt8)
        return {"path": str(target), "bytes": target.stat().st_size,
                "calibration": len(samples), "inputs": sorted(names)}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def _bench_ort(path: Path, tokenizer, records, task, max_length,
               reference, repeats=30) -> dict:
    import numpy as np
    import onnxruntime as ort

    started = time.perf_counter()
    session = ort.InferenceSession(str(path),
                                   providers=["CPUExecutionProvider"])
    cold_start = time.perf_counter() - started
    inputs = {item.name for item in session.get_inputs()}

    def run(encoded):
        feed = {"input_ids": encoded["input_ids"].numpy(),
                "attention_mask": encoded["attention_mask"].numpy(),
                "token_type_ids": encoded.get(
                    "token_type_ids",
                    __import__("torch").zeros_like(encoded["input_ids"])
                ).numpy()}
        feed = {key: value for key, value in feed.items() if key in inputs}
        return session.run(["logits"], feed)[0]

    preds = []
    for start in range(0, len(records), 16):
        chunk = records[start:start + 16]
        logits = run(_encode(tokenizer, chunk, task, max_length))
        preds.extend(int(value) for value in logits.argmax(axis=-1))

    pair = records[0]
    encoded = _encode(tokenizer, [pair], task, max_length, fixed=True)
    for _ in range(5):
        run(encoded)
    timings = []
    for _ in range(repeats):
        begin = time.perf_counter()
        run(encoded)
        timings.append((time.perf_counter() - begin) * 1000)
    del session
    gc.collect()
    result = {
        "bytes": path.stat().st_size,
        "cold_start_seconds": round(cold_start, 3),
        "latency_ms": {
            "p50": round(statistics.median(timings), 2),
            "p95": round(sorted(timings)[int(len(timings) * 0.95) - 1], 2),
            "min": round(min(timings), 2),
            "max": round(max(timings), 2),
        },
    }
    if reference is not None:
        result["consistency"] = round(
            sum(1 for left, right in zip(preds, reference) if left == right)
            / len(reference), 4)
    return {"metrics": result, "predictions": preds}


def _rss_mb() -> float:
    import psutil

    return round(psutil.Process().memory_info().rss / 1024 / 1024, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KM ONNX/量化/CPU 实测")
    parser.add_argument("--model", required=True)
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--split", default="development")
    parser.add_argument("--task", choices=("verifier", "aligner"),
                        default="verifier")
    parser.add_argument("--limit", type=int, default=909)
    parser.add_argument("--max-length", type=int, default=192)
    parser.add_argument("--output",
                        default="D:/ShiyuanData/models/km_t2_onnx")
    parser.add_argument("--json", default="D:/ShiyuanData/evals/km_v0_1/t2_onnx.json")
    parser.add_argument("--report", default="")
    parser.add_argument("--cache", default="D:/ShiyuanData/models",
                        help="HF cache 目录；Kaggle/Colab 上改成可写路径")
    args = parser.parse_args(argv)

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    records = [record for record in km_dataset.load(Path(args.data))
               if record.get("split") == args.split
               and record.get("task") == args.task]
    records = _sample(records, args.limit)
    if not records:
        print("没有可评测数据", file=sys.stderr)
        return 2
    cache = args.cache
    tokenizer = AutoTokenizer.from_pretrained(
        args.model, cache_dir=cache, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.model, cache_dir=cache, local_files_only=True)
    model.to("cpu")

    baseline_rss = _rss_mb()
    torch_preds, torch_timings = _torch_predict(
        model, tokenizer, records, args.task, args.max_length)
    torch_metrics = _accuracy(records, torch_preds, args.task)
    torch_latency = {
        "p50": round(statistics.median(torch_timings) * 1000, 2),
        "p95": round(sorted(torch_timings)[int(len(torch_timings) * 0.95) - 1]
                     * 1000, 2),
    }
    torch_rss = _rss_mb()

    output = Path(args.output)
    fp32 = _export(model, tokenizer, output, args.max_length)
    del model
    gc.collect()

    fp16 = _fp16(Path(fp32["path"]), output / "model_fp16.onnx")
    int8 = _int8(Path(fp32["path"]), output / "model_int8.onnx", selective=False)
    int8_sel = _int8(Path(fp32["path"]), output / "model_int8_selective.onnx",
                     selective=True)
    int8_static = _int8_static(Path(fp32["path"]),
                               output / "model_int8_static.onnx", tokenizer,
                               records, args.task, args.max_length)

    torch_bytes = sum(
        path.stat().st_size for path in Path(args.model).rglob("*")
        if path.suffix in {".safetensors", ".bin"})
    variants = {"torch_fp32": {
        "bytes": torch_bytes,
        "cold_start_seconds": None,
        "latency_ms": torch_latency,
        "accuracy": torch_metrics,
        "rss_mb": torch_rss,
    }}
    for name, info in (("fp32", fp32), ("fp16", fp16),
                       ("int8", int8), ("int8_selective", int8_sel),
                       ("int8_static", int8_static)):
        if info.get("status") == "failed":
            variants[name] = info
            continue
        try:
            measured = _bench_ort(Path(info["path"]), tokenizer, records,
                                  args.task, args.max_length, torch_preds)
        except Exception as exc:  # noqa: BLE001
            variants[name] = {"status": "failed",
                              "error": f"{type(exc).__name__}: {exc}"[:300]}
            continue
        result = measured["metrics"]
        result["accuracy"] = _accuracy(records, measured["predictions"],
                                       args.task)
        result["rss_mb"] = _rss_mb()
        variants[name] = result

    summary = {
        "model": args.model, "data": args.data, "split": args.split,
        "task": args.task, "rows": len(records),
        "max_length": args.max_length,
        "baseline_rss_mb": baseline_rss,
        "variants": variants,
    }
    target = Path(args.json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                      encoding="utf-8")

    lines = [
        "# SourceLoom-KM ONNX / 量化 / CPU 实测",
        "",
        f"- 模型：`{args.model}`；数据：`{args.split}` {len(records)} 条；"
        f"max_length {args.max_length}；",
        f"- 基线 RSS：{baseline_rss} MB（进程含解释器，仅作参考）",
        "",
        "| 变体 | 体积 MB | 冷启动 s | P50 ms | P95 ms | Acc | Macro-F1 | 与 torch 一致率 | RSS MB |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, info in variants.items():
        if info.get("status") == "failed":
            lines.append(f"| {name} | 失败 | - | - | - | - | - | - | - |")
            continue
        metrics = info.get("accuracy") or {}
        latency = info.get("latency_ms") or {}
        size = (info.get("bytes") or 0) / 1024 / 1024
        lines.append(
            f"| {name} | {size:.1f} | {info.get('cold_start_seconds') or '-'} | "
            f"{latency.get('p50', '-')} | {latency.get('p95', '-')} | "
            f"{metrics.get('accuracy', '-')} | {metrics.get('macro_f1', '-')} | "
            f"{info.get('consistency', '-')} | {info.get('rss_mb', '-')} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 延迟为单对、padding=max_length、CPU EP 的中位数/95 分位；",
        "- 一致率以同一数据的 torch 预测为参照，不是人工 Gold；",
        "- 任何失败（如 CPU 不支持 FP16）都保留在 JSON 与上表中，不隐藏。",
        "",
    ])
    if args.report:
        report = Path(args.report)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
