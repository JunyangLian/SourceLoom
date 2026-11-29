"""证据选择评测（Task 20）。

对每个可答题调用 evidence.collect（默认 8 条 / 6000 字符），检查 gold 文件是否
出现在主证据或替代版本中，并对比普通 search top-8 的命中与证据字符成本。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config, evidence, search  # noqa: E402

from benchmarks.retrieval_eval import load_dataset  # noqa: E402


def _match(items: list[dict], expect: list[str]) -> bool:
    for item in items:
        haystack = f"{item.get('name') or ''}\n{item.get('path') or ''}".replace("\\", "/")
        if any(token and token.replace("\\", "/") in haystack for token in expect):
            return True
    return False


def run(dataset: list[dict], db_path: Path, *, limit: int = 8,
        max_chars: int = 6000) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows: list[dict] = []
    try:
        for item in dataset:
            if item.get("type") == "no_answer" or item.get("answerable") is False:
                continue
            expect = item.get("gold_assets") or item.get("expect") or []
            if not expect:
                continue
            answer = evidence.collect(conn, item["query"], limit=limit,
                                      max_chars=max_chars, include_related=False)
            primary = answer.get("primary_evidence") or []
            baseline = search.search(conn, item["query"], limit=limit,
                                     use_vector=True)
            rows.append({
                "id": item.get("id") or item["query"],
                "query": item["query"],
                "hit@1": _match(primary[:1], expect),
                f"hit@{limit}": _match(primary, expect),
                "alternative_hit": _match(answer.get("alternatives") or [], expect),
                "search_hit": _match(baseline.get("items") or [], expect),
                "items": len(primary),
                "chars": answer["budget"]["used_chars"],
            })
    finally:
        conn.close()

    total = len(rows) or 1

    def ratio(values) -> float:
        return round(sum(1 for value in values if value) / total, 4)

    return {
        "questions": len(rows),
        "hit@1": ratio(row["hit@1"] for row in rows),
        f"hit@{limit}": ratio(row[f"hit@{limit}"] for row in rows),
        "alternative_hit": ratio(row["alternative_hit"] for row in rows),
        "search_hit": ratio(row["search_hit"] for row in rows),
        "avg_items": round(statistics.fmean(row["items"] for row in rows), 2),
        "avg_chars": round(statistics.fmean(row["chars"] for row in rows), 1),
        "max_chars": max_chars,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="证据选择评测")
    parser.add_argument("--dataset", action="append", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--max-chars", type=int, default=6000)
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)
    paths = [Path(value) for value in (args.dataset or [
        r"D:/ShiyuanData/evals/retrieval_seed.jsonl",
        r"D:/ShiyuanData/evals/retrieval_auto.jsonl",
    ])]
    dataset: list[dict] = []
    for path in paths:
        dataset.extend(load_dataset(path))
    db_path = Path(args.db) if args.db else config.db_path()
    report = run(dataset, db_path, limit=max(1, args.limit),
                 max_chars=max(200, args.max_chars))
    print(json.dumps({key: value for key, value in report.items() if key != "rows"},
                     ensure_ascii=False, indent=2))
    missed = [row for row in report["rows"] if not row[f"hit@{args.limit}"]]
    print(f"\n未覆盖 {len(missed)} 题（前 10）：")
    for row in missed[:10]:
        print(f"  {row['id']:<10} items={row['items']} chars={row['chars']} "
              f"· {row['query'][:32]}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
