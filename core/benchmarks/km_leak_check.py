"""跨 split 文本重叠审计：补 doc/family 检查的盲区。

`km_dataset.check` 只比较 doc_id / family_id，无法发现“不同来源但文本相同”的泄漏
（例如 CMRC2018 与中文维基语料抽到同一段维基文字）。

做法：
- 把 premise / claim / query 去掉空白与标点，取 40 字滑窗的 8 字节哈希；
- 用 train 的全部 shingle 建池，逐条检查 development / frozen_test；
- 输出重叠行明细，可用 `--drop-out` 生成剔除重叠 dev/frozen 行后的数据副本
  （不修改原文件），便于评估泄漏对指标的影响。

只做本地只读审计，不上传任何数据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

PUNCT = re.compile(r"[\s，。；：、！？,.;:!?·—…\"'“”‘’（）()《》【】]")
FIELDS = ("premise", "claim", "query")


def _norm(text: str) -> str:
    return PUNCT.sub("", text or "")


def shingles(text: str, size: int = 40) -> set[bytes]:
    value = _norm(text)
    if not value:
        return set()
    if len(value) < size:
        return {hashlib.blake2b(value.encode("utf-8"), digest_size=8).digest()}
    return {hashlib.blake2b(value[index:index + size].encode("utf-8"),
                            digest_size=8).digest()
            for index in range(len(value) - size + 1)}


def row_shingles(record: dict, size: int = 40) -> set[bytes]:
    pool: set[bytes] = set()
    for field in FIELDS:
        pool |= shingles(str(record.get(field) or ""), size)
    return pool


def find_overlaps(records: list[dict], *, size: int = 40,
                  splits: tuple[str, ...] = ("development", "frozen_test")
                  ) -> dict:
    train = [record for record in records if record.get("split") == "train"]
    pool: set[bytes] = set()
    for record in train:
        pool |= row_shingles(record, size)
    detail: dict[str, list[dict]] = {}
    for split in splits:
        rows = []
        for record in records:
            if record.get("split") != split:
                continue
            shared = row_shingles(record, size) & pool
            if not shared:
                continue
            rows.append({
                "id": record.get("id"), "task": record.get("task"),
                "domain": record.get("domain"), "source": record.get("source"),
                "label": record.get("label"),
                "shared_shingles": len(shared),
            })
        detail[split] = rows
    return {"train_shingles": len(pool), "size": size, "detail": detail}


def drop_overlaps(records: list[dict], found: dict) -> tuple[list[dict], int]:
    drop = {row["id"] for rows in found["detail"].values() for row in rows}
    kept = [record for record in records if record.get("id") not in drop]
    return kept, len(records) - len(kept)


def _report(path: Path, result: dict) -> None:
    lines = [
        "# 跨 split 文本重叠审计",
        "",
        f"- train shingle 池：{result['train_shingles']}（{result['size']} 字窗）",
        "",
        "| split | 重叠行 | verifier | aligner | 主要来源 |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for split, rows in result["detail"].items():
        verifier = sum(1 for row in rows if row["task"] == "verifier")
        aligner = sum(1 for row in rows if row["task"] == "aligner")
        sources: dict[str, int] = {}
        for row in rows:
            sources[row["source"]] = sources.get(row["source"], 0) + 1
        top = ", ".join(f"{name}×{count}" for name, count in
                        sorted(sources.items(), key=lambda item: -item[1])[:4])
        lines.append(f"| {split} | {len(rows)} | {verifier} | {aligner} | {top} |")
    lines.extend([
        "",
        "## 明细",
        "",
    ])
    for split, rows in result["detail"].items():
        lines.append(f"### {split}")
        lines.append("")
        if not rows:
            lines.append("- 无重叠")
        for row in rows:
            lines.append(f"- `{row['id']}` {row['task']}/{row['domain']} "
                         f"{row['label']}，共享 shingle {row['shared_shingles']}")
        lines.append("")
    lines.extend([
        "## 说明",
        "",
        "- doc/family 不同但文本相同，属于跨来源泄漏；指标需要在剔除后复核；",
        "- 40 字窗只捕捉较长连续重叠，短句改写不会被发现；",
        "- 本检查只读本地数据。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跨 split 文本重叠审计")
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--size", type=int, default=40)
    parser.add_argument("--splits", default="development,frozen_test")
    parser.add_argument("--drop-out", default="")
    parser.add_argument("--json",
                        default="D:/ShiyuanData/evals/km_v0_1/leak_check.json")
    parser.add_argument("--report",
                        default="../docs/benchmarks/km_leak_check_v0_1.md")
    args = parser.parse_args(argv)
    records = km_dataset.load(Path(args.data))
    found = find_overlaps(
        records, size=args.size,
        splits=tuple(item.strip() for item in args.splits.split(",")
                     if item.strip()))
    result = {**found, "rows": len(records)}
    if args.drop_out:
        kept, dropped = drop_overlaps(records, found)
        target = Path(args.drop_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                                    for record in kept) + "\n",
                          encoding="utf-8")
        result["drop_out"] = {"path": str(target), "dropped": dropped,
                              "rows": len(kept)}
    target = Path(args.json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    _report(Path(args.report), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
