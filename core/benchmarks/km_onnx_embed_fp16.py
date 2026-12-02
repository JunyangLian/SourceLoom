"""只把词嵌入表转成 FP16，其余图保持 FP32 的 ONNX 部署实验。

背景：MiniLM 107M 的 ONNX fp32 约 408 MB，超过 300 MB 目标；INT8（动态/静态/
SmoothQuant）在当前 ORT 1.23.2 环境全部精度崩溃。XLM-R 的词表约 25 万，
嵌入表占 384 MB（约 96M 参数），而 transformer 只有约 11M 参数。

做法：导出 fp32 ONNX 后，把 `Gather` 使用的词嵌入 initializer 转成 float16，
并在 `Gather` 之后插入 `Cast(to=FLOAT)`，让后续层仍以 fp32 计算。
这样体积约 220–240 MB，且只损失词嵌入的 1e-3 级精度，不是整图量化。

只读本地模型与数据；结果如实写入 JSON/报告，不宣称达到生产门禁。
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_onnx_bench  # noqa: E402


def find_embedding(model) -> tuple[str, object]:
    """返回被 Gather 使用的最大二维 float32 initializer（词嵌入表）。"""
    from onnx import numpy_helper

    inits = {item.name: item for item in model.graph.initializer}
    best_name, best_size = "", 0
    for node in model.graph.node:
        if node.op_type != "Gather" or not node.input:
            continue
        item = inits.get(node.input[0])
        if item is None or item.data_type != 1:  # FLOAT
            continue
        size = 1
        for dim in item.dims:
            size *= dim
        if size > best_size:
            best_name, best_size = node.input[0], size
    if not best_name:
        raise ValueError("未找到 Gather 使用的浮点嵌入表")
    return best_name, inits[best_name]


def convert_embedding_fp16(model, name: str) -> dict:
    """把指定 initializer 转成 float16，并在其 Gather 后插入 Cast。

    Gather 的输出被重命名为 `<out>_fp16`，新 Cast 节点仍输出原名称，
    因此后续节点无需改动。
    """
    import numpy as np
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    inits = {item.name: item for item in model.graph.initializer}
    source = inits.get(name)
    if source is None:
        raise ValueError(f"initializer 不存在: {name}")
    array = numpy_helper.to_array(source)
    converted = numpy_helper.from_array(array.astype(np.float16), name=name)
    index = next(position for position, item
                 in enumerate(model.graph.initializer)
                 if item.name == name)
    del model.graph.initializer[index]
    model.graph.initializer.append(converted)

    inserted = 0
    targets = [index for index, node in enumerate(model.graph.node)
               if node.op_type == "Gather" and node.input
               and node.input[0] == name]
    for index in reversed(targets):
        node = model.graph.node[index]
        original = node.output[0]
        fp16_name = original + "_fp16"
        node.output[0] = fp16_name
        cast = helper.make_node("Cast", [fp16_name], [original],
                                to=TensorProto.FLOAT,
                                name=f"cast_{original}_fp32")
        model.graph.node.insert(index + 1, cast)
        inserted += 1
    if not inserted:
        raise ValueError(f"没有找到使用 {name} 的 Gather 节点")
    onnx.checker.check_model(model)
    return {"initializer": name, "shape": list(array.shape),
            "dtype": str(array.dtype), "cast_nodes": inserted}





def _report(path: Path, result: dict) -> None:
    fp32 = result["fp32"]
    fp16 = result["fp16_embed"]
    lines = [
        "# 词嵌入 FP16 的 ONNX 部署实验",
        "",
        f"- 模型：`{result['model']}`；评测 split `{result['split']}`；"
        f"样本 {result['rows']}；max_length {result['max_length']}",
        f"- 词嵌入：`{result['conversion']['initializer']}`，"
        f"shape {result['conversion']['shape']}，插入 {result['conversion']['cast_nodes']} 个 Cast",
        "",
        "| 版本 | 体积 MB | 冷启动 s | P50 / P95 ms | Acc | Macro-F1 | 与 fp32 一致率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in ("fp32", "fp16_embed"):
        item = result[name]
        metrics = item["metrics"]
        lines.append(
            f"| {name} | {round(metrics['bytes'] / 1024 / 1024, 1)} | "
            f"{metrics['cold_start_seconds']} | "
            f"{metrics['latency_ms']['p50']} / {metrics['latency_ms']['p95']} | "
            f"{item['accuracy']['accuracy']} | {item['accuracy']['macro_f1']} | "
            f"{metrics.get('consistency', '-')} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 只把词嵌入表转 FP16，Gather 之后立即 Cast 回 FP32，transformer 与分类头未量化；",
        "- 体积下降来自 XLM-R 的 25 万词表（嵌入占约 384 MB fp32）；",
        "- 该实验只验证部署体积与精度保持，不改变模型质量门禁；",
        "- 只读本地模型与数据，未上传任何用户文件。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def run(model_dir: str, data: Path, *, split: str, task: str, limit: int,
        max_length: int, output: Path,
        cache: str = "D:/ShiyuanData/models") -> dict:
    import onnx
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    records = [record for record in km_dataset.load(data)
               if record.get("split") == split and record.get("task") == task]
    records = km_onnx_bench._sample(records, limit)
    if not records:
        raise SystemExit("没有可评测数据")

    tokenizer = AutoTokenizer.from_pretrained(
        model_dir, cache_dir=cache, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        model_dir, cache_dir=cache, local_files_only=True)
    model.to("cpu")

    output.mkdir(parents=True, exist_ok=True)
    fp32_path = output / "model_fp32.onnx"
    if not fp32_path.exists():
        km_onnx_bench._export(model, tokenizer, output, max_length)
    del model
    gc.collect()

    loaded = onnx.load(str(fp32_path))
    name, _ = find_embedding(loaded)
    conversion = convert_embedding_fp16(loaded, name)
    fp16_path = output / "model_embed_fp16.onnx"
    onnx.save(loaded, str(fp16_path))
    del loaded
    gc.collect()

    torch_preds, _ = km_onnx_bench._torch_predict(
        AutoModelForSequenceClassification.from_pretrained(
            model_dir, cache_dir=cache, local_files_only=True),
        tokenizer, records, task, max_length)
    fp32 = km_onnx_bench._bench_ort(
        fp32_path, tokenizer, records, task, max_length, torch_preds)
    fp16 = km_onnx_bench._bench_ort(
        fp16_path, tokenizer, records, task, max_length, torch_preds)
    return {
        "model": model_dir, "split": split, "task": task,
        "rows": len(records), "max_length": max_length,
        "conversion": conversion,
        "fp32": {"metrics": fp32["metrics"],
                 "accuracy": km_onnx_bench._accuracy(
                     records, fp32["predictions"], task)},
        "fp16_embed": {"metrics": fp16["metrics"],
                       "accuracy": km_onnx_bench._accuracy(
                           records, fp16["predictions"], task)},
        "rss_mb": km_onnx_bench._rss_mb(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ONNX 词嵌入 FP16 部署实验")
    parser.add_argument("--model", required=True)
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--split", default="development")
    parser.add_argument("--task", choices=("verifier", "aligner"),
                        default="verifier")
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--max-length", type=int, default=192)
    parser.add_argument("--output", required=True)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--cache", default="D:/ShiyuanData/models",
                        help="HF cache 目录；Kaggle/Colab 上改成可写路径")
    args = parser.parse_args(argv)

    result = run(args.model, Path(args.data), split=args.split,
                 task=args.task, limit=args.limit,
                 max_length=args.max_length, output=Path(args.output),
                 cache=args.cache)
    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
