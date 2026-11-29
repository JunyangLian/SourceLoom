"""Phase 2.1：分阶段延迟剖析。

对当前检索链路逐阶段计时，重点看最慢 5% 查询，而不是只看平均。
阶段名与任务书一致；`content_retrieval_ms` 是正文召回总耗时，
其中包含 FTS、两字兜底、后处理与去重，报告会并列展示，避免只看一个总数。

用法：
    cd core
    python -m benchmarks.latency_profile --db D:/ShiyuanData/shiyuan.db --snapshot
    python -m benchmarks.latency_profile --db ... --limit 20 --json report.json
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sqlite3
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config, projects, query, search  # noqa: E402

from benchmarks.retrieval_eval import _match_rank, _snapshot, load_dataset  # noqa: E402

PHASES = (
    "query_normalization_ms",
    "project_scope_ms",
    "path_retrieval_ms",
    "fts_retrieval_ms",
    "short_term_fallback_ms",
    "content_postprocess_ms",
    "chunk_dedupe_ms",
    "content_retrieval_ms",
    "query_embedding_ms",
    "vector_retrieval_ms",
    "fetch_locations_ms",
    "family_expansion_ms",
    "ranking_ms",
    "deduplication_ms",
    "evidence_validation_ms",
    "serialization_ms",
    "total_ms",
)


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(len(ordered) * ratio))
    return round(ordered[index], 2)


def describe(values: list[float]) -> dict:
    return {
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "mean": round(statistics.fmean(values), 2) if values else 0.0,
    }


def classify(item: dict, analysis: dict) -> str:
    text = item["query"]
    if (item.get("type") or "exact") == "no_answer":
        return "no_answer"
    variants = analysis.get("variants") or []
    short_cjk = [value for value in variants
                 if len(value) == 2 and not value.isascii()]
    has_space = " " in text.strip()
    if len(text) <= 6 and not has_space:
        return "keyword"
    if short_cjk and len(text) <= 12 and not has_space:
        return "two_char"
    if len(text) >= 20 or has_space:
        return "natural"
    return "mixed"


def run(dataset: list[dict], db_path: Path, *, top: int,
        project_id: str | None, use_vector: bool = True) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows: list[dict] = []
    try:
        allowed = excluded = None
        if project_id:
            scope_started = time.perf_counter()
            allowed, excluded = projects.asset_filter(conn, project_id, "expanded")
            scope_ms = (time.perf_counter() - scope_started) * 1000
        else:
            scope_ms = 0.0
        try:
            search.search(conn, "检索预热", limit=3)
        except Exception:
            pass
        for item in dataset:
            analysis = query.analyze(item["query"])
            profile: dict = {"project_scope_ms": round(scope_ms, 2)}
            started = time.perf_counter()
            result = search.search(
                conn, item["query"], limit=top,
                allowed_assets=allowed, excluded_assets=excluded,
                use_vector=use_vector, profile=profile)
            wall_ms = (time.perf_counter() - started) * 1000
            profile.setdefault("total_ms", round(wall_ms, 2))
            items = result.get("items") or []
            expect = item.get("expect") or []
            kind = item.get("type") or "exact"
            if kind == "no_answer":
                rank = 0
            else:
                rank = _match_rank(items, expect)
            rows.append({
                "id": item.get("id") or item["query"],
                "query": item["query"],
                "type": kind,
                "shape": classify(item, analysis),
                "chars": len(item["query"]),
                "terms": len(analysis.get("variants") or []),
                "returned": len(items),
                "total": result.get("total", 0),
                "vector_used": result.get("vector_used", False),
                "rank": rank,
                "wall_ms": round(wall_ms, 2),
                "profile": profile,
            })
    finally:
        conn.close()

    phase_summary = {
        phase: describe([float(row["profile"].get(phase, 0.0)) for row in rows])
        for phase in PHASES
    }
    slow_count = max(1, math.ceil(len(rows) * 0.05))
    slowest = sorted(rows, key=lambda row: -row["wall_ms"])[:slow_count]

    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row["shape"]].append(row)
    shape_summary = {}
    for shape, group in sorted(groups.items()):
        shape_summary[shape] = {
            "queries": len(group),
            "median_ms": describe([row["wall_ms"] for row in group])["p50"],
            "p95_ms": describe([row["wall_ms"] for row in group])["p95"],
            "hit@1": round(sum(1 for row in group
                               if row["rank"] == 1) / len(group), 4),
        }

    return {
        "dataset": len(rows),
        "top": top,
        "project_id": project_id,
        "total": describe([row["wall_ms"] for row in rows]),
        "phases": phase_summary,
        "shapes": shape_summary,
        "slowest": slowest,
        "rows": rows,
    }


def _sample(dataset: list[dict], limit: int) -> list[dict]:
    if limit <= 0 or limit >= len(dataset):
        return dataset
    step = len(dataset) / limit
    return [dataset[min(len(dataset) - 1, int(index * step))] for index in range(limit)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SourceLoom 检索分阶段延迟剖析")
    parser.add_argument("--dataset", action="append", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--limit", type=int, default=0, help="分层抽样题数，0 为全部")
    parser.add_argument("--project-id", default=None)
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--no-vector", action="store_true",
                        help="关闭向量通道，单独观察词法与两字兜底延迟")
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)

    paths = [Path(value) for value in (args.dataset or [
        r"D:/ShiyuanData/evals/retrieval_seed.jsonl",
        r"D:/ShiyuanData/evals/retrieval_auto.jsonl",
    ])]
    dataset: list[dict] = []
    for path in paths:
        dataset.extend(load_dataset(path))
    dataset = _sample(dataset, args.limit)

    db_path = Path(args.db) if args.db else config.db_path()
    if not db_path.exists():
        raise SystemExit(f"数据库不存在：{db_path}")
    snapshot_dir: Path | None = None
    if args.snapshot:
        db_path, snapshot_dir = _snapshot(db_path)
    try:
        report = run(dataset, db_path, top=args.top, project_id=args.project_id,
                     use_vector=not args.no_vector)
    finally:
        if snapshot_dir is not None:
            shutil.rmtree(snapshot_dir, ignore_errors=True)

    total = report["total"]
    print(f"# 延迟剖析 · {report['dataset']} 题 · 库 {db_path.name} · "
          f"范围 {'项目 ' + args.project_id if args.project_id else '全局'} · "
          f"向量 {'关' if args.no_vector else '开'}")
    print(f"total: P50 {total['p50']} ms · P95 {total['p95']} ms · "
          f"P99 {total['p99']} ms · mean {total['mean']} ms")
    print("\n阶段        P50       P95       P99")
    for phase in PHASES:
        stats = report["phases"][phase]
        print(f"{phase:<28} {stats['p50']:>8} {stats['p95']:>8} {stats['p99']:>8}")
    print("\n查询形态:")
    for shape, stats in report["shapes"].items():
        print(f"  {shape:<10} {stats['queries']:>4} 题 · P50 {stats['median_ms']} ms · "
              f"P95 {stats['p95_ms']} ms · hit@1 {stats['hit@1']}")
    print(f"\n最慢 {len(report['slowest'])} 题:")
    for row in report["slowest"]:
        profile = row["profile"]
        print(f"  {row['id']:<10} {row['wall_ms']:>8} ms · "
              f"fts {profile.get('fts_retrieval_ms', 0):>7} · "
              f"fallback {profile.get('short_term_fallback_ms', 0):>7} · "
              f"embed {profile.get('query_embedding_ms', 0):>6} · "
              f"vector {profile.get('vector_retrieval_ms', 0):>7} · "
              f"rank {profile.get('ranking_ms', 0):>6} · {row['query'][:28]}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
