"""重建 km_v0_1.jsonl：把各来源按固定顺序合并并做治理校验。

组成（顺序固定，便于复现与 diff）：

1. `train_nli.jsonl`（MultiNLI 训练段）
2. `dev_nli.jsonl`（MultiNLI 验证段）
3. `frozen_nli.jsonl`（SNLI 人工标签冻结测试集）
4. `seed.jsonl`（44 条独立 claim，仅 development 诊断）
5. `zhwiki_claims.jsonl`（中文维基 LLM 复核 claim）
6. `aligner_qa.jsonl`（CMRC2018 + SQuAD2 规则对齐数据）

本脚本只合并不改写记录；若同一 id 重复则直接失败，避免静默覆盖。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

SOURCES = ("train_nli", "dev_nli", "frozen_nli", "seed",
           "zhwiki_claims", "aligner_qa")


def build(directory: Path, out: Path) -> dict:
    records: list[dict] = []
    seen: set[str] = set()
    counts: dict[str, int] = {}
    for name in SOURCES:
        path = directory / f"{name}.jsonl"
        rows = [json.loads(line) for line in path.open(encoding="utf-8")
                if line.strip()]
        counts[name] = len(rows)
        for record in rows:
            key = str(record.get("id") or "")
            if not key:
                raise ValueError(f"{path.name}: 存在空 id")
            if key in seen:
                raise ValueError(f"{path.name}: 重复 id {key}")
            seen.add(key)
            records.append(record)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    return {"out": str(out), "rows": len(records), "sources": counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建 km_v0_1 数据")
    parser.add_argument("--dir", default="D:/ShiyuanData/evals/km_v0_1")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    directory = Path(args.dir)
    out = Path(args.out or directory / "km_v0_1.jsonl")
    result = build(directory, out)
    recording = {record["id"]: record
                 for record in km_dataset.load(out)}
    errors = {key: km_dataset.validate_record(record)
              for key, record in recording.items()}
    errors = {key: value for key, value in errors.items() if value}
    print(json.dumps({**result, "invalid": errors}, ensure_ascii=False,
                     indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
