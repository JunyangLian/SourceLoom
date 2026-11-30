"""mDeBERTa ONNX fp32 的离线/冷启动/内存部署检查（Phase B）。

在全新进程里测：导入依赖、加载 tokenizer 与 ONNX 会话、首次推理、热推理分位数、
RSS、模型体积，以及分发所需的许可证/配置文件是否齐全。

只读取本地缓存；设置 HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE，
验证“无网络也能启动”。不下载任何模型。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

_START = time.perf_counter()
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
PREMISE = "本次实验共采集 70 个样本，质控后保留 65 个样本。"
CLAIMS = ("本次实验共采集 70 个样本。", "本次实验共采集 90 个样本。",
          "质控后保留 65 个样本。", "本次实验未采集 70 个样本。")


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def _rss_mb() -> float:
    try:
        import psutil  # type: ignore
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001
        return 0.0


def _feed(tokenizer, premise: str, claim: str, input_names: list[str]) -> dict:
    import numpy as np

    encoded = tokenizer(premise, claim, truncation=True, max_length=512)
    feed = {}
    for name in input_names:
        if name == "input_ids":
            feed[name] = np.array([encoded["input_ids"]], dtype=np.int64)
        elif name == "attention_mask":
            feed[name] = np.array([encoded["attention_mask"]], dtype=np.int64)
        elif name == "token_type_ids":
            feed[name] = np.array(
                [encoded.get("token_type_ids", [0] * len(encoded["input_ids"]))],
                dtype=np.int64)
    return feed


def _distribution_files(cache: Path) -> list[str]:
    hub = cache / "hf" / "hub" / "models--MoritzLaurer--mDeBERTa-v3-base-mnli-xnli"
    if not hub.exists():
        hub = cache / "models--MoritzLaurer--mDeBERTa-v3-base-mnli-xnli"
    snapshots = sorted((hub / "snapshots").glob("*")) if hub.exists() else []
    if not snapshots:
        return []
    return sorted(path.name for path in snapshots[-1].iterdir())


def run(models: Path, *, repeats: int = 20) -> dict:
    import_begin = time.perf_counter()
    import onnxruntime as ort
    from transformers import AutoTokenizer

    import_ms = round((time.perf_counter() - import_begin) * 1000, 1)
    model_path = models / "mdeberta_xnli.onnx"
    if not model_path.exists():
        return {"status": "untested", "reason": "缺少 mdeberta_xnli.onnx"}

    load_begin = time.perf_counter()
    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME, cache_dir=str(models), local_files_only=True)
    session = ort.InferenceSession(
        str(model_path), providers=["CPUExecutionProvider"])
    load_ms = round((time.perf_counter() - load_begin) * 1000, 1)
    input_names = [item.name for item in session.get_inputs()]
    outputs = [item.name for item in session.get_outputs()]

    first_begin = time.perf_counter()
    session.run(outputs, _feed(tokenizer, PREMISE, CLAIMS[0], input_names))
    first_ms = round((time.perf_counter() - first_begin) * 1000, 1)
    cold_total_ms = round((time.perf_counter() - _START) * 1000, 1)

    latencies = []
    for index in range(repeats):
        claim = CLAIMS[index % len(CLAIMS)]
        begin = time.perf_counter()
        session.run(outputs, _feed(tokenizer, PREMISE, claim, input_names))
        latencies.append((time.perf_counter() - begin) * 1000)

    files = _distribution_files(models)
    return {
        "status": "ok",
        "offline": True,
        "model_bytes": model_path.stat().st_size,
        "cold_total_ms": cold_total_ms,
        "import_ms": import_ms,
        "load_ms": load_ms,
        "first_infer_ms": first_ms,
        "warm_p50_ms": _percentile(latencies, 0.5),
        "warm_p95_ms": _percentile(latencies, 0.95),
        "warm_mean_ms": round(statistics.mean(latencies), 1),
        "rss_mb": _rss_mb(),
        "repeats": repeats,
        "distribution_files": files,
        "license_present": any(name.upper().startswith("LICENSE")
                               for name in files),
    }


def _report(path: Path, result: dict) -> None:
    lines = [
        "# mDeBERTa ONNX fp32 部署检查（Phase B）",
        "",
        "- 模型：`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`（MIT，ONNX fp32）",
        "- 离线：`HF_HUB_OFFLINE=1`、`local_files_only=True`，未访问网络；",
        "",
    ]
    if result.get("status") != "ok":
        lines.append(f"- 状态：{result.get('status')}（{result.get('reason')}）")
    else:
        lines.extend([
            "| 指标 | 数值 |",
            "| --- | ---: |",
            f"| 模型体积 | {round(result['model_bytes'] / 1e6)} MB |",
            f"| 冷启动总耗时（进程启动→首次推理） | {result['cold_total_ms']} ms |",
            f"| 其中依赖导入 | {result['import_ms']} ms |",
            f"| 其中 tokenizer + 会话加载 | {result['load_ms']} ms |",
            f"| 首次推理 | {result['first_infer_ms']} ms |",
            f"| 热推理 P50 / P95 | {result['warm_p50_ms']} / "
            f"{result['warm_p95_ms']} ms |",
            f"| RSS | {result['rss_mb']} MB |",
            "",
            "## 分发文件检查",
            "",
            f"- 快照文件：{', '.join(result['distribution_files']) or '未找到'}",
            f"- 许可证文件：{'有' if result['license_present'] else '缺失'}",
        ])
        if not result["license_present"]:
            lines.append(
                "- 若随安装包分发，必须补 `LICENSE` 与模型来源说明，"
                "不能只拷贝 ONNX 权重。")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 冷启动包含 Python 解释器之后的所有步骤，但不含安装包解压/杀毒扫描；",
        "- RSS 为当前进程值，不是峰值；INT8 已判负，本检查只覆盖 fp32；",
        "- 结果用于判断能否离线分发，不代表证据核验质量。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ONNX fp32 部署检查")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.models), repeats=args.repeats)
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
