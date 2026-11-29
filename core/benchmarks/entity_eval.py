"""实体检索评测（Task 18）。

对每个可答题：从问题中抽取确定性实体，在前 K 个实体命中的原文提及里
查找 gold 文件。统计：
- Entity Hit@1 / Hit@K：前 K 个实体的提及中出现任一 gold 文件；
- 按问题是否包含编号/版本/染色体分组；
- 没有抽取到实体的问题单独计数，不混入分母。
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

from shiyuan import config, entities  # noqa: E402

from benchmarks.retrieval_eval import load_dataset  # noqa: E402


def _gold_assets(conn: sqlite3.Connection, expect: list[str]) -> set[str]:
    if not expect:
        return set()
    found: set[str] = set()
    for row in conn.execute("SELECT asset_id, path FROM asset_locations"):
        path = (row["path"] or "").replace("\\", "/")
        if any(token and token.replace("\\", "/") in path for token in expect):
            found.add(row["asset_id"])
    return found


def _mention_assets(conn: sqlite3.Connection, entity_id: str) -> set[str]:
    return {
        row["asset_id"] for row in conn.execute(
            "SELECT DISTINCT asset_id FROM doc_entity_mentions"
            " WHERE entity_id = ?", (entity_id,))
    }


def run(dataset: list[dict], db_path: Path, *, top: int = 10) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows: list[dict] = []
    try:
        for item in dataset:
            if item.get("type") == "no_answer" or item.get("answerable") is False:
                continue
            gold = _gold_assets(conn, item.get("gold_assets") or item.get("expect") or [])
            if not gold:
                continue
            extracted = entities.extract_entities(item["query"], include_terms=True)
            # 主题词太宽泛（“区域有多少个”），不作为实体检索的评估信号。
            signal = [entry for entry in extracted if entry[0] != "term"]
            if not signal:
                rows.append({"id": item.get("id") or item["query"],
                             "query": item["query"], "has_entity": False,
                             "rank": 0, "top": []})
                continue
            result = entities.search(conn, item["query"], limit=top)
            rank = 0
            labels = []
            for index, entry in enumerate(result["items"], start=1):
                labels.append(entry["display"])
                if _mention_assets(conn, entry["entity_id"]) & gold:
                    rank = index
                    break
            rows.append({
                "id": item.get("id") or item["query"],
                "query": item["query"],
                "has_entity": True,
                "query_kinds": sorted({entry[0] for entry in signal}),
                "kinds": sorted({entry["kind"] for entry in result["items"]}),
                "rank": rank,
                "top": labels[:3],
            })
    finally:
        conn.close()
    with_entity = [row for row in rows if row["has_entity"]]
    total = len(with_entity) or 1
    strong = [row for row in with_entity
              if any(kind in {"identifier", "version", "chrom", "code"}
                     for kind in row.get("query_kinds") or [])]
    strong_total = len(strong) or 1
    return {
        "identifier_questions": len(strong),
        "identifier_hit_at_1": round(
            sum(1 for row in strong if row["rank"] == 1) / strong_total, 4),
        f"identifier_hit_at_{top}": round(
            sum(1 for row in strong if row["rank"]) / strong_total, 4),
        "identifier_mrr": round(
            sum(1 / row["rank"] for row in strong if row["rank"]) / strong_total, 4),
        "questions": len(rows),
        "questions_with_entity": len(with_entity),
        "entity_hit_at_1": round(
            sum(1 for row in with_entity if row["rank"] == 1) / total, 4),
        f"entity_hit_at_{top}": round(
            sum(1 for row in with_entity if row["rank"]) / total, 4),
        "mrr": round(sum(1 / row["rank"] for row in with_entity if row["rank"]) / total, 4),
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="实体检索评测")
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
    missed = [row for row in report["rows"] if row["has_entity"] and not row["rank"]]
    print(f"\n未命中 {len(missed)} 题（前 15）：")
    for row in missed[:15]:
        print(f"  {row['id']:<10} kinds={row.get('kinds')} "
              f"top={row['top']} · {row['query'][:36]}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
