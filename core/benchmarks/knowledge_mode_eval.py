"""K0–K5 三模式对照（v0.6 Task 38，可复现部分）。

K0：v0.5.5 检索基线（当前代码默认通道）
K1：K0 + 确定性知识引擎与 Knowledge Pack（不调用生成式模型）
K2–K5：需要本地/外部模型或 Agent，本机未配置时明确标记 untested

做法：
1. 用 SQLite backup 生成一致性快照，评测不改动活库；
2. 按数据集里的 gold 资产做知识抽取（默认只抽取评测涉及的资产，
   也可 --backfill-limit 抽取更多），并报告知识覆盖；
3. 每个问题分别跑检索与 Knowledge Pack，输出检索指标、知识包事实覆盖、
   延迟与知识覆盖，不把未测指标写 0。

用法：
    cd core
    python -m benchmarks.knowledge_mode_eval `
      --dataset D:/ShiyuanData/evals/real_world_set.jsonl `
      --json D:/tmp/v06/mode_eval.json --report docs/benchmarks/three_modes_v0_6.md
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config, db, knowledge_atoms, knowledge_pack, search  # noqa: E402

from benchmarks import eval_metrics, retrieval_eval  # noqa: E402


def _compact(text: str) -> str:
    return "".join((text or "").split()).lower()


def _snapshot(db_path: Path) -> tuple[Path, Path]:
    # 快照放在数据库同盘：4GB 级快照放系统盘会造成空间压力，影响延迟测量。
    workdir = Path(tempfile.mkdtemp(prefix="shiyuan-modes-", dir=str(db_path.parent)))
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


def _gold_assets(dataset: list[dict]) -> set[str]:
    tokens: set[str] = set()
    for item in dataset:
        tokens.update(item.get("gold_assets") or item.get("expect") or [])
        for evidence in item.get("gold_evidence") or []:
            if evidence.get("asset"):
                tokens.add(evidence["asset"])
        for evidence in item.get("gold_evidence") or []:
            if evidence.get("path"):
                tokens.add(Path(evidence["path"]).name)
    return {token for token in tokens if token}


def _asset_ids_for(conn: sqlite3.Connection, tokens: set[str]) -> list[str]:
    found: set[str] = set()
    for token in tokens:
        rows = conn.execute(
            "SELECT asset_id FROM asset_locations WHERE path LIKE ?"
            " AND availability = 'AVAILABLE' LIMIT 5", (f"%{token}%",)).fetchall()
        found.update(row["asset_id"] for row in rows)
    return sorted(found)


def _extract_gold(conn: sqlite3.Connection, dataset: list[dict]) -> dict:
    tokens = _gold_assets(dataset)
    asset_ids = _asset_ids_for(conn, tokens)
    started = time.monotonic()
    atoms = 0
    for asset_id in asset_ids:
        try:
            atoms += knowledge_atoms.extract_asset(conn, asset_id).get("atoms", 0)
        except Exception:
            continue
    conn.commit()
    return {
        "gold_tokens": len(tokens),
        "matched_assets": len(asset_ids),
        "atoms": atoms,
        "seconds": round(time.monotonic() - started, 2),
        "coverage": knowledge_atoms.coverage(conn),
    }


def _pack_blob(pack: dict) -> str:
    parts: list[str] = []
    for fact in pack.get("facts") or []:
        parts.extend([fact.get("statement") or "",
                      json.dumps(fact.get("value"), ensure_ascii=False)
                      if fact.get("value") is not None else ""])
    for item in pack.get("source_statements") or []:
        parts.append(item.get("quote") or "")
    for item in pack.get("evidence") or []:
        parts.append(item.get("snippet") or "")
    return "\n".join(parts)


def _pack_gold_asset_hits(pack: dict, gold_assets: list[str]) -> float | None:
    tokens = [token for token in gold_assets if token]
    if not tokens:
        return None
    pool = _compact(_pack_blob(pack))
    for item in pack.get("related_documents") or []:
        pool += _compact(f"{item.get('name') or ''}{item.get('path') or ''}")
    for item in pack.get("evidence") or []:
        pool += _compact(f"{item.get('name') or ''}{item.get('path') or ''}")
    return sum(1 for token in tokens if _compact(token) in pool) / len(tokens)


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return ordered[index]


def _summary(rows: list[dict], top: int) -> dict:
    answered = [row for row in rows if row["answerable"]]
    no_answer = [row for row in rows if not row["answerable"]]

    def ratio(values):
        values = [value for value in values if value is not None]
        return round(sum(1 for value in values if value) / len(values), 4) if values else None

    def mean(values):
        values = [value for value in values if value is not None]
        return round(statistics.fmean(values), 4) if values else None

    latencies = [row["k0_latency_ms"] for row in rows]
    pack_latencies = [row["k1_latency_ms"] for row in rows]
    return {
        "queries": len(rows),
        "answerable": len(answered),
        "hit@1": ratio([row["k0"]["hit@1"] for row in answered]),
        f"hit@{top}": ratio([row["k0"][f"hit@{top}"] for row in answered]),
        "mrr": mean([row["k0"]["mrr"] for row in answered]),
        "fact_coverage": mean([row["k0"]["fact_coverage"] for row in answered]),
        "no_answer_accuracy": ratio([row["k0"]["passed"] for row in no_answer]),
        "k0_no_answer_accuracy": ratio(
            [row["k0"]["passed"] for row in no_answer]),
        "k1_no_answer_accuracy": ratio(
            [row["k1_no_answer_pass"] for row in no_answer]),
        "k1_false_support_rate": ratio(
            [row["k1_direct_facts"] > 0 for row in no_answer]),
        "k1_answerable_direct_rate": ratio(
            [row["k1_direct_facts"] > 0 for row in answered]),
        "k0_latency_p50_ms": round(_percentile(latencies, 0.5), 1),
        "k0_latency_p95_ms": round(_percentile(latencies, 0.95), 1),
        "pack_fact_coverage": mean([row["pack_fact_coverage"] for row in answered]),
        "pack_gold_asset_coverage": mean(
            [row["pack_gold_asset_coverage"] for row in answered]),
        "pack_facts_avg": mean([row["pack_facts"] for row in answered]),
        "pack_evidence_avg": mean([row["pack_evidence"] for row in answered]),
        "k1_latency_p50_ms": round(_percentile(pack_latencies, 0.5), 1),
        "k1_latency_p95_ms": round(_percentile(pack_latencies, 0.95), 1),
    }


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """快照专用：补建 v4 表，跳过整库备份（快照本身可丢弃）。"""
    conn.executescript(db.SCHEMA)
    conn.executescript(db.POST_MIGRATION_INDEXES)
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES ('schema_version', ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(db.SCHEMA_VERSION),))
    conn.commit()


def run(dataset: list[dict], db_path: Path, top: int, *,
        backfill_limit: int = 0, gold_backfill: bool = True) -> dict:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    _ensure_schema(conn)
    extraction = {"gold": None, "backfill": None}
    if gold_backfill:
        extraction["gold"] = _extract_gold(conn, dataset)
    if backfill_limit > 0:
        extraction["backfill"] = knowledge_atoms.backfill(conn, limit=backfill_limit)
    rows = []
    for item in dataset:
        answerable = item.get("answerable", item.get("type") != "no_answer")
        started = time.monotonic()
        result = search.search(conn, item["query"], limit=top)
        k0_latency = (time.monotonic() - started) * 1000
        gold_assets = item.get("gold_assets") or item.get("expect") or []
        metrics = eval_metrics.evaluate_items(item, result["items"], top)
        metrics["passed"] = (
            metrics["rank"] > 0 if answerable else result.get("strong", 0) == 0)
        started = time.monotonic()
        pack = knowledge_pack.build(conn, item["query"], limit=8, max_chars=6000,
                                    level=2)
        k1_latency = (time.monotonic() - started) * 1000
        facts = [str(fact) for fact in item.get("required_facts") or []
                 if str(fact).strip()]
        blob = _compact(_pack_blob(pack))
        direct_facts = pack.get("direct_facts") or []
        status = pack.get("status")
        no_answer_pass = (
            not direct_facts and status in {
                "insufficient_evidence", "related_only", "no_match",
                "ambiguous_query",
            })
        rows.append({
            "id": item.get("question_id") or item.get("id"),
            "query": item["query"],
            "answerable": answerable,
            "k0": metrics,
            "k0_latency_ms": round(k0_latency, 1),
            "k1_latency_ms": round(k1_latency, 1),
            "k1_status": status,
            "k1_direct_facts": len(direct_facts),
            "k1_no_answer_pass": no_answer_pass,
            "pack_facts": len(pack.get("facts") or []),
            "pack_evidence": len(pack.get("evidence") or []),
            "pack_fact_coverage": (
                round(sum(1 for fact in facts if _compact(fact) in blob) / len(facts), 4)
                if facts else None),
            "pack_gold_asset_coverage": _pack_gold_asset_hits(pack, gold_assets),
        })
    summary = _summary(rows, top)
    summary["knowledge_coverage"] = knowledge_atoms.coverage(conn)
    summary["knowledge_stats"] = knowledge_atoms.stats(conn)
    conn.close()
    return {
        "dataset_size": len(dataset),
        "top": top,
        "db": str(db_path),
        "extraction": extraction,
        "summary": summary,
        "modes": {
            "K0": {"available": True},
            "K1": {"available": True},
            "K2": {"available": False, "reason": "未配置本地生成式模型，untested"},
            "K3": {"available": False, "reason": "未配置外部生成式模型，untested"},
            "K4": {"available": False, "reason": "依赖 K2/K3，untested"},
            "K5": {"available": False, "reason": "未配置外部 Agent，untested"},
        },
        "rows": rows,
    }


def _write_report(path: Path, result: dict) -> None:
    summary = result["summary"]
    extraction = result["extraction"]
    hit_key = f"hit@{result['top']}"
    lines = [
        "# 三模式对照 Benchmark（K0 / K1）",
        "",
        "> 自动生成；K2–K5 未配置模型/Agent，标记 untested。",
        "",
        f"- 数据集：{result['dataset_size']} 题（top={result['top']}）",
        f"- 数据库快照：`{result['db']}`",
    ]
    if extraction.get("gold"):
        lines.append(
            f"- 知识抽取：gold 资产 {extraction['gold']['matched_assets']} 个，"
            f"新增原子 {extraction['gold']['atoms']} 条，"
            f"耗时 {extraction['gold']['seconds']} s")
    lines.extend([
        f"- 知识覆盖：{json.dumps(summary['knowledge_coverage'], ensure_ascii=False)}",
        "",
        "## 指标",
        "",
        "| 指标 | K0 | K1 |",
        "| --- | ---: | ---: |",
        f"| hit@1 | {summary['hit@1']} | {summary['hit@1']} |",
        f"| {hit_key} | {summary.get(hit_key)} | {summary.get(hit_key)} |",
        f"| MRR | {summary['mrr']} | {summary['mrr']} |",
        f"| Fact Coverage（检索片段） | {summary['fact_coverage']} | {summary['fact_coverage']} |",
        f"| Pack Fact Coverage | — | {summary['pack_fact_coverage']} |",
        f"| Pack Gold Asset Coverage | — | {summary['pack_gold_asset_coverage']} |",
        f"| Pack facts / evidence 平均条数 | — | {summary['pack_facts_avg']} / {summary['pack_evidence_avg']} |",
        f"| 无答案准确率 | {summary['k0_no_answer_accuracy']} | {summary['k1_no_answer_accuracy']} |",
        f"| False Support Rate | — | {summary['k1_false_support_rate']} |",
        f"| 可答题 direct facts 比例 | — | {summary['k1_answerable_direct_rate']} |",
        f"| P50 / P95 ms | {summary['k0_latency_p50_ms']} / {summary['k0_latency_p95_ms']} | "
        f"{summary['k1_latency_p50_ms']} / {summary['k1_latency_p95_ms']} |",
        "",
        "## 说明",
        "",
        "- K1 的检索指标与 K0 相同：本阶段 Knowledge Pack 是独立增强通道，尚未进入默认排序；",
        "  把知识通道接入排序需要单独消融，不能直接假定有收益。",
        "- K1 无答案准确率按 Knowledge Pack 的 `status` 与 `direct_facts` 判定，",
        "  不再复用检索的 `strong==0`；两者不可混用。",
        "- Pack Fact Coverage 统计 required_facts 出现在知识包事实/原文/证据中的比例；",
        "  未标注 required_facts 的题记为 null，不按 0 计入。",
        "- 只抽取评测涉及的 gold 资产，不代表全库知识覆盖；全库覆盖见 knowledge_coverage。",
        "- knowledge quality（Precision/Recall、限定条件保留率）没有 gold 原子标注，本轮不测，",
        "  不能用这些数字声称知识准确率。",
        "- K2–K5 需要本地/外部模型或 Agent，本机未配置，保留 untested。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="K0–K5 三模式对照（可复现部分）")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--backfill-limit", type=int, default=0)
    parser.add_argument("--no-gold-backfill", action="store_true")
    parser.add_argument("--snapshot", action="store_true", default=True)
    args = parser.parse_args(argv)

    dataset = retrieval_eval.load_dataset(Path(args.dataset))
    db_path = config.db_path()
    snapshot_dir = None
    if args.snapshot:
        db_path, snapshot_dir = _snapshot(db_path)
    try:
        result = run(dataset, db_path, max(1, min(args.top, 50)),
                     backfill_limit=max(0, args.backfill_limit),
                     gold_backfill=not args.no_gold_backfill)
    finally:
        if snapshot_dir is not None:
            import shutil

            shutil.rmtree(snapshot_dir, ignore_errors=True)
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report:
        _write_report(Path(args.report), result)
    summary = result["summary"]
    print(json.dumps({key: summary[key] for key in (
        "hit@1", "mrr", "fact_coverage", "pack_fact_coverage",
        "pack_gold_asset_coverage", "k0_no_answer_accuracy",
        "k1_no_answer_accuracy", "k1_false_support_rate",
        "k1_answerable_direct_rate",
        "k0_latency_p50_ms", "k0_latency_p95_ms",
        "k1_latency_p50_ms", "k1_latency_p95_ms")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
