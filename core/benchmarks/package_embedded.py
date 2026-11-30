"""把 ONNX 模型打包成内嵌 Provider 目录并生成 manifest。

只做分发验证：复制/硬链模型、tokenizer 与许可证，计算校验和，写 manifest，
然后调用 `shiyuan.embedded.status()` 检查质量门禁。未达标的模型会被门禁拒绝。

用法：
    python -m benchmarks.package_embedded --model ... --tokenizer-dir ... \
        --out D:/ShiyuanData/models/embedded --quality-status experimental \
        --precision 0.8214 --recall 1.0 --f1 0.902
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json",
                   "special_tokens_map.json", "spm.model",
                   "added_tokens.json", "config.json")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _place(source: Path, target: Path) -> None:
    if target.exists() or target.is_symlink():
        target.unlink()
    # HF 缓存里的文件常是指向 blobs 的符号链接，必须先解析成真实路径，
    # 否则硬链到新目录后会变成断链。
    resolved = source.resolve()
    try:
        os.link(resolved, target)
    except OSError:
        shutil.copy2(resolved, target)


def build(model: Path, tokenizer_dir: Path, out: Path, *,
          quality_status: str, precision: float, recall: float, f1: float,
          human_gold: bool, version: str, license_path: Path | None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    _place(model, out / "model.onnx")
    for name in TOKENIZER_FILES:
        source = tokenizer_dir / name
        if source.exists():
            _place(source, out / name)
    if license_path is not None and license_path.exists():
        _place(license_path, out / "LICENSE")
    manifest = {
        "name": "mdeberta-xnli", "version": version, "format": "onnx",
        "quality_status": quality_status,
        "metrics": {"precision": precision, "recall": recall, "f1": f1},
        "human_gold": human_gold,
        "license": "MIT",
        "entailment_index": 0,
        "contradiction_index": 2,
        "sha256": {
            "model.onnx": _sha256(out / "model.onnx"),
            "tokenizer.json": _sha256(out / "tokenizer.json"),
        },
        "notes": ("未完成人工复核与 95% 精度门槛时不得接入生产；"
                  "LICENSE 需从模型主页获取后放入本目录。"),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    os.environ["SHIYUAN_EMBEDDED_MODEL_DIR"] = str(out)
    from shiyuan import embedded

    return {"manifest": manifest, "status": embedded.status()}


def _report(path: Path, result: dict) -> None:
    status = result["status"]
    lines = [
        "# 内嵌 Provider 打包与质量门禁（Phase C/D）",
        "",
        f"- 目录：`{status['model_dir']}`",
        f"- 质量状态：`{status.get('quality_status')}`；Precision："
        f"{status.get('precision')}；人工 Gold：{status.get('human_gold')}",
        f"- 安装：{status['installed']}；生产可用：{status['production_ready']}；",
        f"- 门禁原因：`{status['reason']}`",
        "",
        "## 结论",
        "",
    ]
    if status["production_ready"]:
        lines.append("- 全部检查通过，可作为生产内嵌模型加载。")
    else:
        lines.append("- **门禁拒绝**：该模型不得进入生产链路，调用方必须回退"
                     "确定性能力。")
    lines.extend([
        "",
        "校验和覆盖 `model.onnx` 与 `tokenizer.json`；许可证缺失会单独阻止生产加载。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打包内嵌模型并检查门禁")
    parser.add_argument("--model", required=True)
    parser.add_argument("--tokenizer-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--quality-status", default="experimental")
    parser.add_argument("--precision", type=float, default=0.0)
    parser.add_argument("--recall", type=float, default=0.0)
    parser.add_argument("--f1", type=float, default=0.0)
    parser.add_argument("--human-gold", action="store_true")
    parser.add_argument("--version", default="probe-2026-11-30")
    parser.add_argument("--license", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = build(
        Path(args.model), Path(args.tokenizer_dir), Path(args.out),
        quality_status=args.quality_status, precision=args.precision,
        recall=args.recall, f1=args.f1, human_gold=args.human_gold,
        version=args.version,
        license_path=Path(args.license) if args.license else None)
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps(result["status"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
