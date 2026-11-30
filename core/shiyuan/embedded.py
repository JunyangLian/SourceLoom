"""内嵌专用模型的离线加载与质量门禁。

设计原则：
- 模型是可替换的本地资源，核心 EXE 不依赖 PyTorch；
- 只有 manifest 同时满足 production、Precision ≥ 0.95、人工 Gold、许可证、
  校验和，才允许加载并参与证据核验；
- 未达标、缺文件或校验失败时返回 `not_ready`，调用方回退确定性能力；
- 模型目录由 `SHIYUAN_EMBEDDED_MODEL_DIR` 指定，默认不启用。

本模块不负责训练或打包；只负责“能不能用、为什么不能用”。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

MODEL_DIR_ENV = "SHIYUAN_EMBEDDED_MODEL_DIR"
REQUIRED_FILES = ("model.onnx", "tokenizer.json", "tokenizer_config.json",
                  "config.json", "LICENSE")
MIN_PRECISION = 0.95
_HASH_CACHE: dict[tuple[str, int, int], str] = {}
_VERIFIER = None


def model_dir() -> Path | None:
    raw = os.environ.get(MODEL_DIR_ENV, "").strip()
    return Path(raw) if raw else None


def _sha256(path: Path) -> str:
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key in _HASH_CACHE:
        return _HASH_CACHE[key]
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    _HASH_CACHE[key] = digest.hexdigest()
    return _HASH_CACHE[key]


def _manifest(directory: Path) -> dict | None:
    path = directory / "manifest.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def status() -> dict:
    """返回内嵌 Provider 的安装/门禁状态；不加载 ONNX 会话。"""
    directory = model_dir()
    base = {"provider": "embedded",
            "model_dir": str(directory) if directory else None}
    if directory is None:
        return {**base, "installed": False, "production_ready": False,
                "reason": "not_configured"}
    if not directory.exists():
        return {**base, "installed": False, "production_ready": False,
                "reason": "model_dir_missing"}
    manifest = _manifest(directory)
    if manifest is None:
        return {**base, "installed": False, "production_ready": False,
                "reason": "manifest_missing"}
    missing = [name for name in REQUIRED_FILES
               if not (directory / name).exists()]
    metrics = manifest.get("metrics") or {}
    try:
        precision = float(metrics.get("precision") or 0)
    except (TypeError, ValueError):
        precision = 0.0
    quality = str(manifest.get("quality_status") or "unknown")
    human_gold = bool(manifest.get("human_gold"))
    reasons: list[str] = []
    if missing:
        reasons.append("missing_files:" + ",".join(missing))
    if quality != "production":
        reasons.append(f"quality_status:{quality}")
    if precision < MIN_PRECISION:
        reasons.append(f"precision_below_{MIN_PRECISION}")
    if not human_gold:
        reasons.append("no_human_gold")
    integrity = True
    for name, expected in (manifest.get("sha256") or {}).items():
        path = directory / name
        if not path.exists():
            integrity = False
            reasons.append(f"checksum_file_missing:{name}")
            continue
        if _sha256(path) != str(expected):
            integrity = False
            reasons.append(f"checksum_mismatch:{name}")
    ready = not reasons
    return {
        **base,
        "installed": not missing,
        "production_ready": ready,
        "reason": "ok" if ready else ";".join(reasons),
        "quality_status": quality,
        "precision": precision,
        "human_gold": human_gold,
        "license": manifest.get("license"),
        "version": manifest.get("version"),
        "integrity_ok": integrity,
        "missing_files": missing,
        "metrics": metrics,
    }


class Verifier:
    """生产模型的最小推理封装：ONNX Runtime + tokenizer，不依赖 torch。"""

    def __init__(self, directory: Path, manifest: dict):
        import onnxruntime as ort
        from transformers import AutoTokenizer

        self.tokenizer = AutoTokenizer.from_pretrained(
            str(directory), local_files_only=True)
        self.session = ort.InferenceSession(
            str(directory / "model.onnx"), providers=["CPUExecutionProvider"])
        self.inputs = [item.name for item in self.session.get_inputs()]
        self.outputs = [item.name for item in self.session.get_outputs()]
        self.entail = int(manifest.get("entailment_index", 0))
        self.contradiction = int(manifest.get("contradiction_index", 2))

    def verify(self, premise: str, claim: str, *,
               max_length: int = 512) -> dict:
        import numpy as np

        encoded = self.tokenizer(premise, claim, truncation=True,
                                 max_length=max_length)
        feed = {}
        for name in self.inputs:
            if name == "input_ids":
                feed[name] = np.array([encoded["input_ids"]], dtype=np.int64)
            elif name == "attention_mask":
                feed[name] = np.array([encoded["attention_mask"]],
                                      dtype=np.int64)
            elif name == "token_type_ids":
                feed[name] = np.array([encoded.get(
                    "token_type_ids", [0] * len(encoded["input_ids"]))],
                    dtype=np.int64)
        logits = self.session.run(self.outputs, feed)[0][0]
        probabilities = np.exp(logits) / np.exp(logits).sum()
        return {
            "status": "ok",
            "supported": bool(probabilities[self.entail]
                              >= probabilities[self.contradiction]),
            "entail_prob": round(float(probabilities[self.entail]), 4),
            "contradiction_prob": round(
                float(probabilities[self.contradiction]), 4),
        }


def load_verifier() -> Verifier | None:
    """只有生产门禁通过才加载；否则返回 None。"""
    global _VERIFIER
    state = status()
    if not state["production_ready"]:
        return None
    if _VERIFIER is None:
        directory = model_dir()
        manifest = _manifest(directory) or {}
        _VERIFIER = Verifier(directory, manifest)
    return _VERIFIER


def verify(premise: str, claim: str) -> dict:
    verifier = load_verifier()
    if verifier is None:
        return {"status": "not_ready", "reason": status()["reason"]}
    return verifier.verify(premise, claim)
