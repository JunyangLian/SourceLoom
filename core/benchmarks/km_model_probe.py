"""SourceLoom-KM v0.1 基础模型审计（config 级，不下载权重）。

对候选 Encoder 读取 config.json 与 README 许可证，实例化空模型统计参数、
最大输入长度与词表；ONNX/延迟只有在本地已导出时才填实测值。

网络不可用时逐项标记 untested，不伪造参数或许可证。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODELS = [
    "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli",
    "sentence-transformers/all-MiniLM-L6-v2",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    "distilbert-base-multilingual-cased",
    "distilbert-base-uncased",
    "bert-base-chinese",
    "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli",
    "cross-encoder/nli-MiniLM2-L6-H768",
    "cross-encoder/nli-distilroberta-base",
]


def _license(text: str) -> str:
    match = re.search(r"(?im)^\s*license\s*:\s*([^\s]+)", text or "")
    if match:
        return match.group(1)
    match = re.search(r"(?im)^#+\s*license\s*\n+([^\n]+)", text or "")
    return match.group(1).strip() if match else ""


def probe(repo: str, cache: Path) -> dict:
    try:
        from huggingface_hub import hf_hub_download
        from transformers import AutoConfig, AutoModel
    except Exception as exc:  # noqa: BLE001
        return {"repo": repo, "status": "untested",
                "reason": f"依赖缺失:{type(exc).__name__}"}
    try:
        config_path = hf_hub_download(repo, "config.json",
                                      cache_dir=str(cache))
        try:
            readme_path = hf_hub_download(repo, "README.md",
                                          cache_dir=str(cache))
            license_name = _license(Path(readme_path).read_text(
                encoding="utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            license_name = ""
        config = AutoConfig.from_pretrained(
            str(Path(config_path).parent), local_files_only=True)
        model = AutoModel.from_config(config)
        params = sum(parameter.numel() for parameter in model.parameters())
        return {
            "repo": repo,
            "status": "ok",
            "params_m": round(params / 1e6, 1),
            "hidden_size": getattr(config, "hidden_size", None),
            "layers": getattr(config, "num_hidden_layers", None),
            "max_position": getattr(config, "max_position_embeddings", None),
            "type_vocab": getattr(config, "type_vocab_size", None),
            "vocab": getattr(config, "vocab_size", None),
            "license": license_name or "unknown",
            "onnx": "pending",
            "latency": "pending",
        }
    except Exception as exc:  # noqa: BLE001
        return {"repo": repo, "status": "untested",
                "reason": f"{type(exc).__name__}: {exc}"[:200]}


def _report(path: Path, results: list[dict]) -> None:
    lines = [
        "# SourceLoom-KM v0.1 基础模型审计（Phase A）",
        "",
        "只读取 config/README；参数由 `AutoModel.from_config` 统计，不含任务头。",
        "ONNX 与 CPU 延迟只有本地实测时才填，否则标记 pending。",
        "",
        "| 模型 | 状态 | 参数(M) | 层/隐藏 | 最大长度 | 许可证 | ONNX | 延迟 |",
        "| --- | --- | ---: | --- | ---: | --- | --- | --- |",
    ]
    for item in results:
        if item["status"] != "ok":
            lines.append(f"| `{item['repo']}` | untested | — | — | — | — | — | "
                         f"{item.get('reason', '')} |")
            continue
        lines.append(
            f"| `{item['repo']}` | ok | {item['params_m']} | "
            f"{item['layers']}/{item['hidden_size']} | {item['max_position']} | "
            f"{item['license']} | {item['onnx']} | {item['latency']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 参数为骨干网络，不含分类/排序头；实际权重体积约 4×参数量（fp32）；",
        "- 许可证来自模型卡 frontmatter，分发前仍需核对仓库 LICENSE 与训练数据条款；",
        "- 下一步：对 2–3 个候选实际导出 ONNX、测 CPU 延迟/RSS，再决定底座。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KM 基础模型审计")
    parser.add_argument("--cache", default="D:/ShiyuanData/models/hf")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    results = [probe(repo, Path(args.cache)) for repo in MODELS]
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), results)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
