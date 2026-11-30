"""Knowledge Pack 分阶段性能剖析（v0.7 Task 48）。

记录 atom_search / base_search / evidence_collect / alignment / total，
把 base_search 与 evidence_collect 的内部阶段也展开，并对比冷/热缓存：
- 冷：未预热向量模型时的首个请求（单独报告，不混入稳态分位数）；
- 热：预热向量模型与缓存后的全部请求。

不改变生产逻辑。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db, embeddings, knowledge_pack  # noqa: E402

from benchmarks import knowledge_mode_eval as mode_eval  # noqa: E402
from benchmarks import retrieval_eval  # noqa: E402

STAGES = (
    "atom_search_ms", "base_search_ms", "evidence_collect_ms",
    "alignment_ms", "total_ms",
)


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def _snapshot(db_path: Path) -> tuple[Path, Path]:
    workdir = Path(tempfile.mkdtemp(prefix="shiyuan-pack-", dir=str(db_path.parent)))
    target = workdir / "snapshot.db"
    source = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    return target, workdir


def _build_row(conn: sqlite3.Connection, item: dict) -> dict:
    pack = knowledge_pack.build(conn, item["query"], limit=8, max_chars=6000,
                                level=2)
    timings = pack.get("timings") or {}
    stages: dict[str, float] = {}
    for prefix, key in (("search", "search_stages"),
                        ("collect", "evidence_stages")):
        for name, value in (timings.get(key) or {}).items():
            stages[f"{prefix}.{name}"] = float(value)
    return {
        "id": item.get("question_id") or item.get("id"),
        "query": item["query"],
        "status": pack.get("status"),
        "facts": len(pack.get("direct_facts") or []),
        "evidence": len(pack.get("evidence") or []),
        **{stage: timings.get(stage, 0.0) for stage in STAGES},
        "stages": stages,
    }


def _summarize(rows: list[dict], keys) -> dict:
    summary = {}
    for key in keys:
        values = [float(row.get(key) or 0.0) for row in rows]
        summary[key] = {
            "p50": _percentile(values, 0.5),
            "p95": _percentile(values, 0.95),
            "mean": round(statistics.fmean(values), 1) if values else 0.0,
            "max": round(max(values), 1) if values else 0.0,
        }
    return summary


def run(dataset: list[dict], db_path: Path, *, limit: int = 0,
        warm: bool = True) -> dict:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    mode_eval._ensure_schema(conn)
    extraction = mode_eval._extract_gold(conn, dataset)
    items = dataset[:limit] if limit else dataset
    cold = None
    warmup_ms = 0.0
    if warm and items:
        # 先量化冷启动，再预热；冷启动只影响一次请求，不能混入稳态 P95。
        cold = _build_row(conn, items[0])
        cold["query"] = items[0]["query"]
        warmup_started = time.perf_counter()
        embeddings.warm_cache()
        warmup_ms = round((time.perf_counter() - warmup_started) * 1000, 1)
    rows = [_build_row(conn, item) for item in items]
    conn.close()
    nested_keys: list[str] = []
    for row in rows:
        for key in row["stages"]:
            if key not in nested_keys:
                nested_keys.append(key)
    slowest = sorted(rows, key=lambda row: row["total_ms"], reverse=True)[:10]
    return {
        "queries": len(rows),
        "extraction": extraction,
        "warmup_ms": warmup_ms,
        "cold": cold,
        "summary": _summarize(rows, STAGES),
        "stage_summary": _summarize(
            [{**key_row, **key_row["stages"]} for key_row in rows],
            sorted(nested_keys)),
        "slowest": slowest,
        "rows": rows,
    }


def _write_report(path: Path, result: dict) -> None:
    lines = [
        "# Knowledge Pack 分阶段性能（Task 48）",
        "",
        f"- 问题数：{result['queries']}",
        f"- 知识抽取：{result['extraction'].get('atoms')} 条原子，"
        f"{result['extraction'].get('seconds')} s",
        f"- 向量预热：{result['warmup_ms']} ms（不计入稳态分位数）",
        "",
        "## 阶段耗时（ms，预热后）",
        "",
        "| 阶段 | P50 | P95 | 平均 | 最大 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for stage, metrics in result["summary"].items():
        lines.append(
            f"| {stage} | {metrics['p50']} | {metrics['p95']} | "
            f"{metrics['mean']} | {metrics['max']} |")
    if result["stage_summary"]:
        lines.extend([
            "",
            "## 检索与证据阶段（ms，预热后）",
            "",
            "| 阶段 | P50 | P95 | 平均 | 最大 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ])
        for stage, metrics in result["stage_summary"].items():
            lines.append(
                f"| {stage} | {metrics['p50']} | {metrics['p95']} | "
                f"{metrics['mean']} | {metrics['max']} |")
    cold = result.get("cold")
    if cold:
        lines.extend([
            "",
            "## 冷缓存首个请求",
            "",
            "| ID | total | search | collect | 说明 |",
            "| --- | ---: | ---: | ---: | --- |",
            f"| {cold['id']} | {cold['total_ms']} | {cold['base_search_ms']} | "
            f"{cold['evidence_collect_ms']} | 本地向量模型未预热 |",
        ])
    lines.extend([
        "",
        "## 最慢 10 次请求",
        "",
        "| ID | total | atom | search | collect | align | status | facts |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |",
    ])
    for row in result["slowest"]:
        lines.append(
            f"| {row['id']} | {row['total_ms']} | {row['atom_search_ms']} | "
            f"{row['base_search_ms']} | {row['evidence_collect_ms']} | "
            f"{row['alignment_ms']} | {row['status']} | {row['facts']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 计时边界：`knowledge_pack.build` 内部；不包含 HTTP 序列化与网络。",
        "- `atom_search_ms` 已包含批量证据资产查询；",
        "- `search.*` 是混合检索内部阶段（含向量召回）；"
        "`collect.*` 是证据选择、主题/实体线索与章节上下文；",
        "- 冷缓存首个请求单独列示：本地向量模型加载是一次性成本，",
        "不能算作稳态 P95，但桌面端启动后应有预热避免用户首个查询承担；",
        "- 运行环境可能同时有本地模型任务，绝对延迟只作同批比较。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Knowledge Pack 分阶段性能剖析")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--db", default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--no-warm", action="store_true",
                        help="不预热向量模型，直接测量冷启动")
    args = parser.parse_args(argv)
    dataset = retrieval_eval.load_dataset(Path(args.dataset))
    if args.limit:
        dataset = dataset[: args.limit]
    db_path = Path(args.db) if args.db else Path("data/shiyuan.db")
    snapshot_dir = None
    db_path, snapshot_dir = _snapshot(db_path)
    try:
        result = run(dataset, db_path, warm=not args.no_warm)
    finally:
        shutil.rmtree(snapshot_dir, ignore_errors=True)
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _write_report(Path(args.report), result)
    print(json.dumps(result["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
