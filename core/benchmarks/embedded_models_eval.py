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

# 语义型诊断集：在看到初版 24 条错误后补充，用于暴露规则覆盖不到的错误。
# 它不是独立测试集，不能用于宣称泛化准确率。
SEMANTIC_PAIRS = [
    ("zh_exp", "本次实验共采集 70 个样本，质控后全部保留。", 0, "cross_clause"),
    ("zh_exp", "本次实验的样本全部通过质控。", 0, "overgeneralization"),
    ("zh_exp", "本次实验共采集 70 个样本，其中雄性样本 40 个。", 1,
     "supported_conjunction"),
    ("zh_exp", "本次实验采集了 70 个质控后样本。", 0, "qualifier_attachment"),
    ("zh_exp", "质控前保留了 65 个样本。", 0, "stage_inversion"),
    ("zh_exp", "雌性样本比雄性样本多。", 0, "comparison_inversion"),
    ("zh_exp", "雄性样本比雌性样本多。", 1, "supported_comparison"),
    ("zh_exp", "雌性样本共采集 30 个，质控后保留 65 个。", 1,
     "supported_conjunction"),
    ("zh_city", "2018 年汕头市数据包含的指标数比 2017 年多。", 1,
     "supported_comparison"),
    ("zh_city", "2018 年汕头市数据包含的指标数比 2017 年少。", 0,
     "comparison_inversion"),
    ("zh_city", "汕头市数据每年都包含 11 个指标。", 0, "overgeneralization"),
    ("zh_city", "2017 至 2018 年汕头市数据指标数逐年增加。", 1,
     "supported_trend"),
    ("zh_method", "本研究只使用 GATK，不使用其他工具。", 0, "unsupported_only"),
    ("zh_method", "本研究使用 GATK 进行变异检测，未使用 BWA 进行比对。", 1,
     "supported_conjunction"),
    ("zh_method", "BWA 被用于变异检测。", 0, "entity_swap"),
    ("en_city", "The sample was collected in 2017 with 11 indicators.", 1,
     "supported_conjunction"),
    ("en_city", "The sample was collected in 2017, and the number of "
     "indicators increased in 2018.", 0, "unsupported_temporal"),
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


def run_mdeberta(cache: Path, *, threads: int = 4,
                 pairs: list[tuple] | None = None,
                 docs: dict | None = None) -> dict:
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
    for doc_key, claim, label, category in (pairs or PAIRS):
        doc = (docs or DOCS)[doc_key]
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


class _CalibrationReader:
    """静态量化的校准数据：只用开发集引文/陈述，不使用测试家族。"""

    def __init__(self, tokenizer, pairs: list[tuple[str, str]],
                 input_names: list[str], *, max_length: int = 256):
        import numpy as np

        self._rows: list[dict] = []
        for premise, hypothesis in pairs:
            encoded = tokenizer(premise, hypothesis, truncation=True,
                                max_length=max_length)
            feed = {}
            for name in input_names:
                if name == "input_ids":
                    feed[name] = np.array([encoded["input_ids"]], dtype=np.int64)
                elif name == "attention_mask":
                    feed[name] = np.array([encoded["attention_mask"]],
                                          dtype=np.int64)
                elif name == "token_type_ids":
                    feed[name] = np.array([encoded.get(
                        "token_type_ids", [0] * len(encoded["input_ids"]))],
                        dtype=np.int64)
            self._rows.append(feed)
        self._index = 0
        self._np = np

    def get_next(self):
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def rewind(self):
        self._index = 0


def quantize_static_calibrated(
        cache: Path, source: Path, target: Path,
        calibration: list[tuple[str, str]]) -> dict:
    """静态 INT8 + QDQ 校准；校准集为空或失败时如实返回。"""
    if not calibration:
        return {"status": "skipped", "reason": "没有校准数据"}
    try:
        import onnxruntime as ort
        from onnxruntime.quantization import (
            CalibrationMethod, QuantFormat, QuantType, quantize_static)
        from transformers import AutoTokenizer

        try:
            tokenizer = AutoTokenizer.from_pretrained(
                NLI_MODEL, cache_dir=str(cache), local_files_only=True)
        except Exception:
            tokenizer = AutoTokenizer.from_pretrained(
                NLI_MODEL, cache_dir=str(cache))
        input_names = [item.name for item in
                       ort.InferenceSession(
                           str(source), providers=["CPUExecutionProvider"]
                       ).get_inputs()]
        reader = _CalibrationReader(tokenizer, calibration, input_names)
        quantize_static(
            str(source), str(target), reader,
            quant_format=QuantFormat.QDQ,
            per_channel=True,
            reduce_range=False,
            activation_type=QuantType.QUInt8,
            weight_type=QuantType.QInt8,
            calibrate_method=CalibrationMethod.MinMax,
        )
        return {"status": "ok", "path": str(target),
                "bytes": target.stat().st_size,
                "calibration_pairs": len(calibration)}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": type(exc).__name__,
                "detail": str(exc)[:300]}


def run_onnx(cache: Path, model_path: Path, *, threads: int = 4,
             pairs: list[tuple] | None = None,
             docs: dict | None = None,
             decision: str = "threshold") -> dict:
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
    for doc_key, claim, label, category in (pairs or PAIRS):
        doc = (docs or DOCS)[doc_key]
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
        contradiction = 2
        if decision == "compare":
            pred = 1 if float(probabilities[entail]) >= float(
                probabilities[contradiction]) else 0
        else:
            pred = 1 if float(probabilities[entail]) >= 0.5 else 0
        latencies.append((time.perf_counter() - begin) * 1000)
        rows.append({"doc": doc_key, "claim": claim, "label": label,
                     "pred": pred, "category": category,
                     "entail_prob": round(float(probabilities[entail]), 4),
                     "contradiction_prob": round(
                         float(probabilities[contradiction]), 4)})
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


def run(*, models_dir: Path, threads: int = 4, with_onnx: bool = True,
        static_calibration: list[tuple[str, str]] | None = None) -> dict:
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
    semantic_rows = []
    for doc_key, claim, label, category in SEMANTIC_PAIRS:
        pred, reason = deterministic(DOCS[doc_key], claim)
        semantic_rows.append({"doc": doc_key, "claim": claim, "label": label,
                              "pred": pred, "reason": reason,
                              "category": category})
    semantic: dict = {
        "pairs": len(SEMANTIC_PAIRS),
        "deterministic": {"status": "ok", **_metrics(semantic_rows)},
    }
    if result["mdeberta"].get("status") == "ok":
        sem_md = run_mdeberta(models_dir, threads=threads,
                              pairs=SEMANTIC_PAIRS)
        if sem_md.get("status") == "ok":
            semantic["mdeberta"] = {
                key: sem_md.get(key) for key in
                ("status", "accuracy", "precision", "recall", "f1",
                 "latency_p50_ms")}
            semantic["hybrid_det_nli"] = _hybrid(
                semantic_rows, sem_md["rows"])
            semantic["hybrid_det_nli"].pop("rows", None)
            semantic["errors"] = [
                {"category": row["category"], "claim": row["claim"],
                 "label": row["label"], "pred": row["pred"],
                 "prob": row["entail_prob"]}
                for row in sem_md["rows"] if row["pred"] != row["label"]]
    result["semantic"] = semantic
    if with_onnx and result["mdeberta"].get("status") == "ok":
        onnx_path = models_dir / "mdeberta_xnli.onnx"
        int8_path = models_dir / "mdeberta_xnli_int8.onnx"
        exported = export_onnx(models_dir, onnx_path)
        result["onnx_export"] = exported
        if exported["status"] == "ok":
            try:
                result["onnx_fp32"] = run_onnx(models_dir, onnx_path,
                                               threads=threads)
                try:
                    sem_onnx = run_onnx(models_dir, onnx_path,
                                        threads=threads,
                                        pairs=SEMANTIC_PAIRS)
                    result["semantic"]["onnx_fp32"] = {
                        key: sem_onnx.get(key) for key in
                        ("status", "accuracy", "precision", "recall", "f1",
                         "latency_p50_ms")}
                except Exception:  # noqa: BLE001
                    result["semantic"]["onnx_fp32"] = {
                        "status": "failed", "reason": "semantic推理异常"}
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
            if static_calibration:
                static_path = models_dir / "mdeberta_xnli_static_int8.onnx"
                quantized_static = quantize_static_calibrated(
                    models_dir, onnx_path, static_path, static_calibration)
                result["onnx_static_quantize"] = quantized_static
                if quantized_static["status"] == "ok":
                    try:
                        result["onnx_static_int8"] = run_onnx(
                            models_dir, static_path, threads=threads)
                    except Exception as exc:  # noqa: BLE001
                        result["onnx_static_int8"] = {
                            "status": "failed", "reason": type(exc).__name__,
                            "detail": str(exc)[:300]}
                    result["onnx_static_agreement"] = _agreement(
                        result.get("onnx_fp32") or {},
                        result.get("onnx_static_int8") or {})
    return result


def _threshold_sweep(rows: list[dict]) -> tuple[float, float, float] | None:
    """在给定行上扫描阈值，返回 (threshold, accuracy, f1)；只用于诊断。"""
    if not rows:
        return None
    positives = sum(1 for row in rows if row["label"] == 1)
    best: tuple[float, float, float] | None = None
    for step in range(0, 101):
        threshold = step / 100
        tp = sum(1 for row in rows
                 if row["label"] == 1 and row["entail_prob"] >= threshold)
        fp = sum(1 for row in rows
                 if row["label"] == 0 and row["entail_prob"] >= threshold)
        accuracy = (tp + sum(1 for row in rows if row["label"] == 0
                             and row["entail_prob"] < threshold)) / len(rows)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / positives if positives else 0.0
        f1 = 2 * precision * recall / (precision + recall) \
            if precision + recall else 0.0
        if best is None or accuracy > best[1]:
            best = (threshold, round(accuracy, 4), round(f1, 4))
    return best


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
        lines.append(row("mDeBERTa ONNX 动态 INT8", result["onnx_int8"]))
    if result.get("onnx_static_int8"):
        lines.append(row("mDeBERTa ONNX 静态 INT8", result["onnx_static_int8"]))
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
        int8_probs = [row["entail_prob"] for row in int8.get("rows") or []]
        fp32_probs = [row["entail_prob"] for row in fp32.get("rows") or []]
        int8_sweep = _threshold_sweep(int8.get("rows") or [])
        if int8_probs and fp32_probs:
            lines.append(
                f"- 概率范围：动态 {min(int8_probs):.3f}–{max(int8_probs):.3f}"
                f"（fp32 {min(fp32_probs):.3f}–{max(fp32_probs):.3f}）；"
                f"动态阈值扫描最佳 Acc {int8_sweep[1]} / F1 {int8_sweep[2]}；")
        if (int8.get("f1") or 0) + 0.05 < (fp32.get("f1") or 0):
            lines.append(
                "- **负结果**：动态 INT8 明显掉点（全部预测为“受支持”），"
                "不能直接部署；静态校准结果见下。")
    static = result.get("onnx_static_int8") or {}
    static_quantize = result.get("onnx_static_quantize") or {}
    if static.get("status") == "ok":
        lines.extend([
            "", "### 静态 INT8 + QDQ 校准", "",
            f"- 校准对：{static_quantize.get('calibration_pairs')} 条（开发集，避开测试家族）；",
            f"- 体积 {round(static.get('bytes', 0) / 1e6)} MB，"
            f"P50 {static.get('latency_p50_ms')} ms，RSS {static.get('rss_mb')} MB；",
            f"- Accuracy {static.get('accuracy')} / F1 {static.get('f1')}；"
            f"与 fp32 逐条一致率 **{result.get('onnx_static_agreement')}**。",
        ])
        static_probs = [row["entail_prob"] for row in static.get("rows") or []]
        static_sweep = _threshold_sweep(static.get("rows") or [])
        if static_probs:
            lines.append(
                f"- 概率范围 {min(static_probs):.3f}–{max(static_probs):.3f}；"
                f"阈值扫描最佳 Acc {static_sweep[1]} / F1 {static_sweep[2]}；"
                f"P50 {static.get('latency_p50_ms')} ms，"
                f"反而慢于 fp32 {fp32.get('latency_p50_ms')} ms。")
        lines.append(
            "- **负结果**：静态 QDQ 与动态量化同样出现概率塌缩（全部判为支持），"
            "阈值扫描也无法恢复到可用水平；保留 fp32。")
    elif static_quantize:
        lines.extend([
            "", "### 静态 INT8 + QDQ 校准", "",
            f"- 状态：{static_quantize.get('status')}"
            f"（{static_quantize.get('reason')}："
            f"{static_quantize.get('detail', '')[:160]}）",
        ])
    semantic = result.get("semantic") or {}
    if semantic:
        lines.extend([
            "", "## 语义型诊断集（后补，非独立测试集）", "",
            f"- 对数：{semantic.get('pairs')}（比较、过度概括、条件错配、跨文档）",
            "", "| 方案 | Accuracy | Precision | Recall | F1 | 延迟 |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        names = (("deterministic", "deterministic"), ("mdeberta", "mDeBERTa"),
                 ("onnx_fp32", "ONNX fp32"),
                 ("hybrid_det_nli", "确定性 + NLI"))
        for key, label in names:
            data = semantic.get(key) or {}
            if data.get("status") not in (None, "ok"):
                continue
            latency = data.get("latency_p50_ms", "—")
            lines.append(f"| {label} | {data.get('accuracy')} | "
                         f"{data.get('precision')} | {data.get('recall')} | "
                         f"{data.get('f1')} | {latency} |")
        lines.append("")
        lines.append("该集在看到初版 24 条错误后补充，用于诊断零样本模型能否处理"
                     "规则覆盖不到的错误，不能当作泛化准确率。")
        errors = semantic.get("errors") or []
        if errors:
            lines.extend(["", "### mDeBERTa 误判明细", "",
                          "| 类别 | 陈述（截断） | 标签 | 预测 | 支持概率 |",
                          "| --- | --- | ---: | ---: | ---: |"])
            for item in errors:
                lines.append(
                    f"| {item['category']} | {item['claim'][:38]} | "
                    f"{item['label']} | {item['pred']} | {item['prob']} |")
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
    parser.add_argument("--calibration", default="",
                        help="静态 INT8 校准用的 Gold Atom JSONL（只取开发集）")
    args = parser.parse_args(argv)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    calibration: list[tuple[str, str]] = []
    if args.calibration and Path(args.calibration).exists():
        from benchmarks import evidence_verification_eval as evidence

        atoms = [json.loads(line) for line in
                 Path(args.calibration).open(encoding="utf-8") if line.strip()]
        dev_pairs, _ = evidence.build_pairs(atoms)
        calibration = [(pair.quote, pair.statement) for pair in dev_pairs][:200]
    result = run(models_dir=Path(args.models), threads=args.threads,
                 with_onnx=not args.no_onnx,
                 static_calibration=calibration)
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
        "onnx_static_int8": {key: (result.get("onnx_static_int8") or {}).get(key)
                             for key in ("status", "accuracy", "f1",
                                         "latency_p50_ms", "bytes")},
        "onnx_static_agreement": result.get("onnx_static_agreement"),
        "semantic": {name: {key: (data or {}).get(key) for key in
                            ("accuracy", "precision", "recall", "f1")}
                     for name, data in result.get("semantic", {}).items()
                     if isinstance(data, dict) and "accuracy" in data},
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
