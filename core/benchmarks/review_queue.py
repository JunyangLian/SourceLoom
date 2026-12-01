"""人工复核队列：导出 CSV、校验完成度、合并复核结果。

用途：Phase C 的“复核”不能由生成器自己完成。本工具导出独立 44 条与合成抽样，
由人工填写 `reviewer_label`（1=支持，0=不支持）与备注；完成后可合并为 JSONL。

注意：
- `proposed_label` 是构造标签，不是人工 Gold；复核后才算人工结论；
- 未完成的条目不得进入训练/正式评测；
- CSV 使用 UTF-8 BOM，便于 Excel 直接打开。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

from benchmarks import independent_claims_eval as independent

FIELDS = ("id", "source", "category", "premise", "claim",
          "proposed_label", "reviewer_label", "reviewer_note")


def _load_synthetic(path: Path, sample: int, seed: int) -> list[dict]:
    if sample <= 0 or not path.exists():
        return []
    records = [json.loads(line) for line in
               path.read_text(encoding="utf-8").splitlines() if line.strip()]
    records.sort(key=lambda record: record["id"])
    rng = random.Random(seed)
    picked = records if sample >= len(records) else rng.sample(records, sample)
    picked.sort(key=lambda record: record["id"])
    return [{"source": "synthetic", "category": record["category"],
             "premise": record["premise"], "claim": record["claim"],
             "proposed_label": record["label"]} for record in picked]


def build_rows(*, synthetic_path: Path | None = None, sample: int = 40,
               seed: int = 20261130) -> list[dict]:
    rows = [{"source": "independent", "category": category,
             "premise": independent.DOCS[doc], "claim": claim,
             "proposed_label": label}
            for doc, claim, label, category in independent.PAIRS]
    if synthetic_path is not None:
        rows.extend(_load_synthetic(synthetic_path, sample, seed))
    for index, row in enumerate(rows):
        row["id"] = f"rev_{index:03d}"
        row["reviewer_label"] = ""
        row["reviewer_note"] = ""
    return rows


def _sha256(rows: list[dict]) -> str:
    payload = json.dumps([{key: str(row[key]) for key in
                           ("id", "source", "category", "premise", "claim",
                            "proposed_label")} for row in rows],
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_queue(target: Path, rows: list[dict]) -> dict:
    target.mkdir(parents=True, exist_ok=True)
    path = target / "claims_review.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in FIELDS})
    manifest = {
        "rows": len(rows),
        "sha256": _sha256(rows),
        "sources": {source: sum(1 for row in rows if row["source"] == source)
                    for source in ("independent", "synthetic")},
        "instructions": ("reviewer_label 填 1（陈述被原文支持）或 0（不支持）；"
                         "reviewer_note 可写理由；完成后运行 --check / --merge。"),
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _read(target: Path, csv_name: str = "claims_review.csv"
          ) -> tuple[list[dict], dict]:
    manifest = json.loads((target / "manifest.json").read_text(
        encoding="utf-8"))
    with (target / csv_name).open(
            encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return rows, manifest


def check_queue(target: Path, csv_name: str = "claims_review.csv") -> dict:
    rows, manifest = _read(target, csv_name)
    invalid = [row["id"] for row in rows
               if row.get("reviewer_label", "") not in ("", "0", "1")]
    completed = [row for row in rows if row.get("reviewer_label", "") in ("0", "1")]
    disagreements = [
        {"id": row["id"], "proposed": row["proposed_label"],
         "reviewer": row["reviewer_label"], "category": row["category"],
         "claim": row["claim"]}
        for row in completed
        if row["reviewer_label"] != row["proposed_label"]]
    return {
        "rows": len(rows),
        "completed": len(completed),
        "remaining": len(rows) - len(completed),
        "invalid_labels": invalid,
        "disagreements_with_proposed": len(disagreements),
        "disagreement_examples": disagreements[:10],
        "sha256_matches": _sha256(rows) == manifest.get("sha256"),
    }


def merge_queue(target: Path, out: Path,
                csv_name: str = "claims_review.csv") -> dict:
    rows, _ = _read(target, csv_name)
    completed = [row for row in rows
                 if row.get("reviewer_label", "") in ("0", "1")]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps({
        "id": row["id"], "source": row["source"],
        "category": row["category"], "premise": row["premise"],
        "claim": row["claim"], "label": int(row["reviewer_label"]),
        "review_note": row.get("reviewer_note", ""),
    }, ensure_ascii=False) for row in completed) + "\n", encoding="utf-8")
    return {"written": len(completed), "remaining": len(rows) - len(completed),
            "out": str(out)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="人工复核队列")
    parser.add_argument("--out", default="D:/ShiyuanData/evals/review_v0_7")
    parser.add_argument("--synthetic",
                        default="D:/ShiyuanData/evals/synthetic_v0_7/dev.jsonl")
    parser.add_argument("--sample", type=int, default=40)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--csv", default="claims_review.csv",
                        help="指定复核 CSV（如 claims_review_deepseek.csv）")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--merge", default="",
                        help="复核完成后输出 JSONL 路径")
    args = parser.parse_args(argv)
    target = Path(args.out)
    if args.check:
        print(json.dumps(check_queue(target, args.csv),
                         ensure_ascii=False, indent=2))
        return 0
    if args.merge:
        print(json.dumps(merge_queue(target, Path(args.merge), args.csv),
                         ensure_ascii=False, indent=2))
        return 0
    rows = build_rows(synthetic_path=Path(args.synthetic),
                      sample=args.sample, seed=args.seed)
    print(json.dumps(write_queue(target, rows), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
