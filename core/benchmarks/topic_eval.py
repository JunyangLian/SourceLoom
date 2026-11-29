"""主题覆盖检索评测（Task 17）。

对每个可答题：
- Topic Hit@K：前 K 个主题的成员中包含任一 gold 文件；
- Representative Hit@K：前 K 个主题的代表资料中包含任一 gold 文件。

只测主题标签的词面匹配，不参与主检索排序。缺少 gold 文件的题不计入分母。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config, topics  # noqa: E402

from benchmarks.retrieval_eval import load_dataset  # noqa: E402


def _members(conn: sqlite3.Connection, topic_id: str,
             representatives_only: bool = False) -> set[str]:
    sql = "SELECT asset_id FROM topic_documents WHERE topic_id = ?"
    if representatives_only:
        sql += " AND is_representative = 1"
    return {row["asset_id"] for row in conn.execute(sql, (topic_id,))}


def _gold_assets(conn: sqlite3.Connection, expect: list[str]) -> set[str]:
    if not expect:
        return set()
    rows = conn.execute("SELECT asset_id, path FROM asset_locations").fetchall()
    found: set[str] = set()
    for row in rows:
        path = (row["path"] or "").replace("\\", "/")
        if any(token and token.replace("\\", "/") in path for token in expect):
            found.add(row["asset_id"])
    return found


def run(dataset: list[dict], db_path: Path, *, top: int = 10) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows: list[dict] = []
    try:
        for item in dataset:
            if item.get("type") == "no_answer" or item.get("answerable") is False:
                continue
            expect = item.get("gold_assets") or item.get("expect") or []
            gold = _gold_assets(conn, expect)
            if not gold:
                continue
            result = topics.search(conn, item["query"], limit=top)
            members: list[set[str]] = []
            representatives: list[set[str]] = []
            for entry in result["items"]:
                members.append(_members(conn, entry["topic_id"]))
                representatives.append(_members(conn, entry["topic_id"], True))
            rank = next((index + 1 for index, values in enumerate(members)
                         if values & gold), 0)
            rep_rank = next((index + 1 for index, values in enumerate(representatives)
                             if values & gold), 0)
            rows.append({
                "id": item.get("id") or item["query"],
                "query": item["query"],
                "terms": result["terms"],
                "topics": len(result["items"]),
                "rank": rank,
                "representative_rank": rep_rank,
                "top_labels": [entry["label"] for entry in result["items"][:3]],
            })
    finally:
        conn.close()
    total = len(rows) or 1
    matched = sum(1 for row in rows if row["rank"])
    return {
        "questions": len(rows),
        "questions_with_topics": sum(1 for row in rows if row["topics"]),
        "topic_hit_at_1": round(sum(1 for row in rows if row["rank"] == 1) / total, 4),
        f"topic_hit_at_{top}": round(matched / total, 4),
        f"representative_hit_at_{top}": round(
            sum(1 for row in rows if row["representative_rank"]) / total, 4),
        "mrr": round(sum(1 / row["rank"] for row in rows if row["rank"]) / total, 4),
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="主题覆盖检索评测")
    parser.add_argument("--dataset", action="append", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--top", type=int, default=10)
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
    report = run(dataset, db_path, top=max(1, args.top))
    print(json.dumps({key: value for key, value in report.items() if key != "rows"},
                     ensure_ascii=False, indent=2))
    missed = [row for row in report["rows"] if not row["rank"]]
    print(f"\n未覆盖 {len(missed)} 题（前 20）：")
    for row in missed[:20]:
        print(f"  {row['id']:<10} topics={row['topics']:<2} "
              f"labels={row['top_labels']} · {row['query'][:36]}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
