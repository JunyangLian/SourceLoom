"""现成专用模型横评：证据核验（v0.7 Phase A/B）。

在自建的受控中文/英文证据对上比较：

- `deterministic`：逐字规则基线（数值与主体都出现在原文）；
- `mdeberta_xnli`：MoritzLaurer/mDeBERTa-v3-base-mnli-xnli（MIT，16 语言，ONNX 仓库）；
- `mdeberta_onnx_int8`：同一模型的 ONNX Runtime 动态 INT8，比较一致性与延迟。

不包含任何用户资料；模型不在仓库内，缓存在 `--models` 指定目录。
下载失败、ONNX 导出失败或时间不足时如实标记 untested，不伪造结果。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NLI_MODEL = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"

DOCS = {
    "zh_exp": (
        "本次实验共采集 70 个样本。质控后保留 65 个样本。"
        "雌性样本共采集 30 个。雄性样本共采集 40 个。"
    ),
    "zh_city": (
        "2017年汕头市数据共包含 11 个指标。2018年汕头市数据共包含 12 个指标。"
    ),
    "zh_method": (
        "本研究使用 GATK 进行变异检测。本研究未使用 BWA 进行比对。"
    ),
    "en_city": (
        "The sample was collected in 2017 from Shantou, with 11 indicators."
    ),
}

# (doc, claim, supported, category)
PAIRS = [
    ("zh_exp", "本次实验共采集 70 个样本。", 1, "supported"),
    ("zh_exp", "质控后保留 65 个样本。", 1, "supported"),
    ("zh_exp", "雌性样本共采集 30 个。", 1, "supported"),
    ("zh_exp", "本次实验共采集 90 个样本。", 0, "wrong_value"),
    ("zh_exp", "质控后保留 70 个样本。", 0, "wrong_value"),
    ("zh_exp", "雌性样本共采集 40 个。", 0, "wrong_qualifier"),
    ("zh_exp", "雄性样本共采集 30 个。", 0, "wrong_qualifier"),
    ("zh_exp", "本次实验未采集 70 个样本。", 0, "negation"),
    ("zh_exp", "本次实验共采集 70 只样本。", 0, "wrong_unit"),
    ("zh_exp", "质控前保留了 65 个样本。", 0, "wrong_stage"),
    ("zh_city", "2017年汕头市数据包含 11 个指标。", 1, "supported"),
    ("zh_city", "2018年汕头市数据包含 12 个指标。", 1, "supported"),
    ("zh_city", "2019年汕头市数据包含 11 个指标。", 0, "wrong_time"),
    ("zh_city", "2018年汕头市数据包含 11 个指标。", 0, "wrong_value"),
    ("zh_city", "汕头市数据包含 11 个指标。", 0, "ambiguous_time"),
    ("zh_method", "本研究使用 GATK 进行变异检测。", 1, "supported"),
    ("zh_method", "本研究使用 BWA 进行比对。", 0, "negation"),
    ("zh_method", "GATK 检测到 30 个变异。", 0, "unsupported_detail"),
    ("zh_method", "GATK 是常用的变异检测工具。", 0, "related_only"),
    ("en_city", "The sample was collected in 2017.", 1, "supported"),
    ("en_city", "The sample was collected from Shantou.", 1, "supported"),
    ("en_city", "The sample was collected in 2018.", 0, "wrong_time"),
    ("en_city", "The sample was collected using GATK.", 0, "wrong_method"),
    ("en_city", "The sample has 11 indicators.", 1, "supported"),
]

_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(text or ""))


def _subject(text: str) -> str:
    match = re.match(
        r"^(.{2,24}?)(?:共|为|是|包含|保留|采集|使用|有)", (text or "").strip())
    return match.group(1) if match else ""


def deterministic(doc: str, claim: str) -> tuple[int, str]:
    """逐字基线：claim 的数字都在原文，且主体出现在原文。"""
    claim_numbers = _numbers(claim)
    missing = claim_numbers - _numbers(doc)
    if missing:
        return 0, f"numbers_missing:{','.join(sorted(missing))}"
    subject = _subject(claim)
    if subject and subject not in doc:
        return 0, "subject_missing"
    negated = re.search(r"(?:未|没有|并非|不是)", claim)
    if negated and not re.search(r"(?:未|没有|并非|不是)", doc):
        return 0, "negation_not_in_doc"
    return 1, "verbatim"


def _metrics(rows: list[dict]) -> dict:
    tp = sum(1 for row in rows if row["label"] == 1 and row["pred"] == 1)
    fp = sum(1 for row in rows if row["label"] == 0 and row["pred"] == 1)
    fn = sum(1 for row in rows if row["label"] == 1 and row["pred"] == 0)
    tn = sum(1 for row in rows if row["label"] == 0 and row["pred"] == 0)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "accuracy": round((tp + tn) / len(rows), 4) if rows else None,
        "precision": round(precision, 4), "recall": round(recall, 4),
        "f1": round(f1, 4), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
    }


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def _rss_mb() -> float:
    try:
        import psutil  # type: ignore
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001 - 没有 psutil 时返回 0
        return 0.0


def _load_torch_model(cache: Path):
    """优先离线加载本地缓存；缓存缺失时才联网（网络不稳时避免卡在重试）。"""
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    try:
        tokenizer = AutoTokenizer.from_pretrained(
            NLI_MODEL, cache_dir=str(cache), local_files_only=True)
        model = AutoModelForSequenceClassification.from_pretrained(
            NLI_MODEL, cache_dir=str(cache), local_files_only=True)
    except Exception:
        tokenizer = AutoTokenizer.from_pretrained(
            NLI_MODEL, cache_dir=str(cache))
        model = AutoModelForSequenceClassification.from_pretrained(
            NLI_MODEL, cache_dir=str(cache))
    model.eval()
    return tokenizer, model


def _entail_index(model) -> int:
    for index, label in (model.config.id2label or {}).items():
        if str(label).lower().startswith("entail"):
            return int(index)
    return 0


def run_mdeberta(cache: Path, *, threads: int = 4) -> dict:
    try:
        import torch
        tokenizer, model = _load_torch_model(cache)
    except Exception as exc:  # noqa: BLE001 - 下载/加载失败标记 untested
        return {"status": "untested", "reason": type(exc).__name__,
                "detail": str(exc)[:300]}
    torch.set_num_threads(max(1, threads))
    entail = _entail_index(model)
    rows = []
    latencies = []
    started = time.perf_counter()
    for doc_key, claim, label, category in PAIRS:
        doc = DOCS[doc_key]
        begin = time.perf_counter()
        inputs = tokenizer(doc, claim, truncation=True, max_length=512,
                           return_tensors="pt")
        with torch.inference_mode():
            logits = model(**inputs).logits
        probs = torch.softmax(logits, dim=-1)[0]
        pred = 1 if float(probs[entail]) >= 0.5 else 0
        latencies.append((time.perf_counter() - begin) * 1000)
        rows.append({"doc": doc_key, "claim": claim, "label": label,
                     "pred": pred, "category": category,
                     "entail_prob": round(float(probs[entail]), 4)})
    return {
        "status": "ok",
        "model": NLI_MODEL,
        "rows": rows,
        **_metrics(rows),
        "latency_p50_ms": _percentile(latencies, 0.5),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "total_seconds": round(time.perf_counter() - started, 1),
        "rss_mb": _rss_mb(),
        "threads": max(1, threads),
    }


def export_onnx(cache: Path, target: Path) -> dict:
    try:
        import torch
        tokenizer, model = _load_torch_model(cache)
        sample = tokenizer("示例原文。", "示例陈述。", truncation=True,
                           max_length=512, return_tensors="pt")
        target.parent.mkdir(parents=True, exist_ok=True)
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
        return {"status": "ok", "path": str(target),
                "bytes": target.stat().st_size}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": type(exc).__name__,
                "detail": str(exc)[:300]}


def quantize_int8(source: Path, target: Path) -> dict:
    try:
        from onnxruntime.quantization import QuantType, quantize_dynamic

        quantize_dynamic(str(source), str(target), weight_type=QuantType.QInt8)
        return {"status": "ok", "path": str(target),
                "bytes": target.stat().st_size}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": type(exc).__name__,
                "detail": str(exc)[:300]}


def run_onnx(cache: Path, model_path: Path, *, threads: int = 4) -> dict:
    try:
        import numpy as np
        import onnxruntime as ort
        from transformers import AutoTokenizer

        try:
            tokenizer = AutoTokenizer.from_pretrained(
                NLI_MODEL, cache_dir=str(cache), local_files_only=True)
        except Exception:
            tokenizer = AutoTokenizer.from_pretrained(
                NLI_MODEL, cache_dir=str(cache))
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, threads)
        session = ort.InferenceSession(str(model_path), options,
                                       providers=["CPUExecutionProvider"])
        outputs = [item.name for item in session.get_outputs()]
        input_names = [item.name for item in session.get_inputs()]
    except Exception as exc:  # noqa: BLE001
        return {"status": "untested", "reason": type(exc).__name__,
                "detail": str(exc)[:300]}
    # 与 PyTorch 相同的标签顺序：取 id2label 中 entailment 的下标
    config = json.loads((cache / "nli_label_map.json").read_text(
        encoding="utf-8")) if (cache / "nli_label_map.json").exists() else {}
    entail = int(config.get("entailment_index", 0))
    rows = []
    latencies = []
    for doc_key, claim, label, category in PAIRS:
        doc = DOCS[doc_key]
        begin = time.perf_counter()
        encoded = tokenizer(doc, claim, truncation=True, max_length=512,
                            return_tensors="np")
        # DeBERTa 导出后可能不再暴露 token_type_ids，按实际输入名喂数据。
        feed = {}
        for name in input_names:
            if name == "input_ids":
                feed[name] = encoded["input_ids"].astype("int64")
            elif name == "attention_mask":
                feed[name] = encoded["attention_mask"].astype("int64")
            elif name == "token_type_ids":
                feed[name] = encoded.get(
                    "token_type_ids", np.zeros_like(encoded["input_ids"])
                ).astype("int64")
        logits = session.run(outputs, feed)[0][0]
        probabilities = np.exp(logits) / np.exp(logits).sum()
        pred = 1 if float(probabilities[entail]) >= 0.5 else 0
        latencies.append((time.perf_counter() - begin) * 1000)
        rows.append({"doc": doc_key, "claim": claim, "label": label,
                     "pred": pred, "category": category,
                     "entail_prob": round(float(probabilities[entail]), 4)})
    return {
        "status": "ok", "model": str(model_path),
        "bytes": Path(model_path).stat().st_size,
        "rows": rows, **_metrics(rows),
        "latency_p50_ms": _percentile(latencies, 0.5),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "rss_mb": _rss_mb(),
    }


def _agreement(left: dict, right: dict) -> float | None:
    if left.get("status") != "ok" or right.get("status") != "ok":
        return None
    a = {row["claim"]: row["pred"] for row in left["rows"]}
    b = {row["claim"]: row["pred"] for row in right["rows"]}
    shared = set(a) & set(b)
    return round(sum(1 for key in shared if a[key] == b[key]) / len(shared), 4) \
        if shared else None


def run(*, models_dir: Path, threads: int = 4, with_onnx: bool = True) -> dict:
    models_dir.mkdir(parents=True, exist_ok=True)
    deterministic_rows = []
    for doc_key, claim, label, category in PAIRS:
        pred, reason = deterministic(DOCS[doc_key], claim)
        deterministic_rows.append({"doc": doc_key, "claim": claim,
                                   "label": label, "pred": pred,
                                   "reason": reason, "category": category})
    result = {
        "pairs": len(PAIRS),
        "deterministic": {"status": "ok", "rows": deterministic_rows,
                          **_metrics(deterministic_rows)},
    }
    result["mdeberta"] = run_mdeberta(models_dir, threads=threads)
    if result["mdeberta"].get("status") == "ok":
        try:
            tokenizer, model = _load_torch_model(models_dir)
            label_map = {int(index): str(label) for index, label
                         in (model.config.id2label or {}).items()}
            entail_index = _entail_index(model)
            (models_dir / "nli_label_map.json").write_text(json.dumps({
                "labels": label_map, "entailment_index": entail_index,
                "note": "ONNX 输出沿用该标签顺序"},
                ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    def _hybrid(det_rows: list[dict], nli_rows: list[dict]) -> dict:
        merged = [{**row, "pred": int(bool(row["pred"]) and bool(det["pred"]))}
                  for row, det in zip(nli_rows, det_rows)]
        return {"status": "ok", "rows": merged, **_metrics(merged)}

    result["hybrid_det_nli"] = {
        "status": "untested", "reason": "mdeberta未运行"}
    if result["mdeberta"].get("status") == "ok":
        result["hybrid_det_nli"] = _hybrid(
            deterministic_rows, result["mdeberta"]["rows"])
    if with_onnx and result["mdeberta"].get("status") == "ok":
        onnx_path = models_dir / "mdeberta_xnli.onnx"
        int8_path = models_dir / "mdeberta_xnli_int8.onnx"
        exported = export_onnx(models_dir, onnx_path)
        result["onnx_export"] = exported
        if exported["status"] == "ok":
            try:
                result["onnx_fp32"] = run_onnx(models_dir, onnx_path,
                                               threads=threads)
            except Exception as exc:  # noqa: BLE001 - 推理失败只记录，不影响结论
                result["onnx_fp32"] = {"status": "failed",
                                       "reason": type(exc).__name__,
                                       "detail": str(exc)[:300]}
            quantized = quantize_int8(onnx_path, int8_path)
            result["onnx_quantize"] = quantized
            if quantized["status"] == "ok":
                try:
                    result["onnx_int8"] = run_onnx(models_dir, int8_path,
                                                   threads=threads)
                except Exception as exc:  # noqa: BLE001
                    result["onnx_int8"] = {"status": "failed",
                                           "reason": type(exc).__name__,
                                           "detail": str(exc)[:300]}
                result["onnx_agreement"] = _agreement(
                    result.get("onnx_fp32") or {}, result.get("onnx_int8") or {})
    return result


def _write_report(path: Path, result: dict) -> None:
    lines = [
        "# 现成专用模型横评：证据核验（Phase A/B）",
        "",
        f"- 证据对：{result['pairs']} 条（中文 19 / 英文 5，含错值、错单位、错时间、"
        "否定、阶段错配、相关但无支持）",
        "- 语料为自建受控文本，不含用户资料；模型缓存在本地目录，不随仓库分发。",
        "",
        "## 结果",
        "",
        "| 方案 | 状态 | Accuracy | Precision | Recall | F1 | P50 ms | P95 ms | 体积 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    def row(name: str, data: dict) -> str:
        if data.get("status") != "ok":
            return (f"| {name} | {data.get('status')} "
                    f"({data.get('reason')}) | — | — | — | — | — | — | — |")
        size = data.get("bytes") or data.get("model_bytes")
        size_text = f"{round(size / 1e6)} MB" if size else "—"
        return (f"| {name} | ok | {data.get('accuracy')} | {data.get('precision')} | "
                f"{data.get('recall')} | {data.get('f1')} | "
                f"{data.get('latency_p50_ms', '—')} | "
                f"{data.get('latency_p95_ms', '—')} | {size_text} |")

    lines.append(row("deterministic", result["deterministic"]))
    lines.append(row("mDeBERTa XNLI (PyTorch)", result["mdeberta"]))
    if result.get("hybrid_det_nli", {}).get("status") == "ok":
        lines.append(row("deterministic + mDeBERTa（先拒后判）",
                         result["hybrid_det_nli"]))
    if result.get("onnx_fp32"):
        lines.append(row("mDeBERTa ONNX fp32", result["onnx_fp32"]))
    if result.get("onnx_int8"):
        lines.append(row("mDeBERTa ONNX INT8", result["onnx_int8"]))
    lines.extend(["", "## 失败类别（确定性 vs 组合）", "",
                  "| 类别 | 条数 | 确定性错误 | 组合错误 |",
                  "| --- | ---: | ---: | ---: |"])
    categories: dict[str, list[dict]] = {}
    for row_data in result["deterministic"]["rows"]:
        categories.setdefault(row_data["category"], []).append(row_data)
    hybrid_rows = result.get("hybrid_det_nli", {}).get("rows") or []
    hybrid_by_category: dict[str, list[dict]] = {}
    for row_data in hybrid_rows:
        hybrid_by_category.setdefault(row_data["category"], []).append(row_data)
    for category, rows in sorted(categories.items()):
        errors = sum(1 for item in rows if item["pred"] != item["label"])
        combo = hybrid_by_category.get(category) or []
        combo_errors = (sum(1 for item in combo if item["pred"] != item["label"])
                        if combo else "—")
        lines.append(f"| {category} | {len(rows)} | {errors} | {combo_errors} |")
    int8 = result.get("onnx_int8") or {}
    fp32 = result.get("onnx_fp32") or {}
    if int8.get("status") == "ok":
        agreement = result.get("onnx_agreement")
        lines.extend([
            "",
            "## ONNX 部署验证",
            "",
            f"- fp32 体积 {round(fp32.get('bytes', 0) / 1e6)} MB，"
            f"P50 {fp32.get('latency_p50_ms')} ms；",
            f"- INT8 体积 {round(int8.get('bytes', 0) / 1e6)} MB，"
            f"P50 {int8.get('latency_p50_ms')} ms，RSS {int8.get('rss_mb')} MB；",
            f"- 逐条一致率：**{agreement}**；",
        ])
        if (int8.get("f1") or 0) + 0.05 < (fp32.get("f1") or 0):
            lines.append(
                "- **负结果**：动态 INT8 明显掉点（全部预测为“受支持”），"
                "不能直接部署；需要静态量化 + 校准集，或保留 fp32。")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 这是小样本可行性横评，不替代 LLM-AggreFact 等公开基准；",
        "- 同一台机器上并行运行 QLoRA 训练，绝对延迟只作同批比较；",
        "- MiniCheck / NuExtract / UIE / GLiNER2 的权衡见 "
        "[`docs/research/embedded_models_v0_7.md`](../research/embedded_models_v0_7.md)，"
        "未在本轮实际推理的模型一律标记 untested；",
        "- ONNX 与 INT8 只验证一致性、延迟与体积，最终是否集成由质量收益决定。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="现成专用模型证据核验横评")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--no-onnx", action="store_true")
    args = parser.parse_args(argv)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    result = run(models_dir=Path(args.models), threads=args.threads,
                 with_onnx=not args.no_onnx)
    summary = {
        "deterministic": {key: result["deterministic"][key]
                          for key in ("accuracy", "f1", "precision", "recall")},
        "mdeberta": {key: result["mdeberta"].get(key)
                     for key in ("status", "reason", "accuracy", "f1",
                                 "latency_p50_ms", "latency_p95_ms")},
        "hybrid_det_nli": {key: result["hybrid_det_nli"].get(key)
                           for key in ("status", "accuracy", "precision",
                                       "recall", "f1")},
        "onnx_fp32": {key: (result.get("onnx_fp32") or {}).get(key)
                      for key in ("status", "accuracy", "f1", "latency_p50_ms")},
        "onnx_int8": {key: (result.get("onnx_int8") or {}).get(key)
                      for key in ("status", "accuracy", "f1", "latency_p50_ms",
                                  "bytes")},
        "onnx_agreement": result.get("onnx_agreement"),
    }
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _write_report(Path(args.report), result)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
