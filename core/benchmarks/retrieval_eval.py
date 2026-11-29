"""真实问句检索基线：Hit@K / Recall@K / Evidence Recall / MRR / 延迟分位。

数据集是 JSONL。旧格式（回归集）每行一条问句：

    {"id": "q01", "query": "SSR 在 CDS 区域有多少个",
     "type": "exact", "expect": ["SSR_distribution_result.csv"], "notes": ""}

`expect` 是答案所在文件的名字或路径子串；`type=no_answer` 表示库里没有答案，
期望检索不返回强结果。评测只读数据库，不改动任何索引。

v0.5 新增真实评测格式（字段见 docs 任务书 7.3）：

    {"question_id": "real_001", "query": "...", "question_type": "fact_lookup",
     "project_scope": null, "answerable": true,
     "gold_assets": ["file.md"], "gold_evidence": [{"asset": "file.md", "page": 3}],
     "required_facts": ["42"], "expected_answer": "42",
     "annotation_status": "verified"}

历史 `recall@K` 实际等价于 Hit@K，报告保留该字段名但标注为 legacy alias。

用法：
    cd core
    python -m benchmarks.retrieval_eval --dataset benchmarks/datasets/retrieval/seed.jsonl
    python -m benchmarks.retrieval_eval --dataset ... --top 10 --json report.json --diagnose
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config, projects, query, search  # noqa: E402

from benchmarks import eval_metrics  # noqa: E402

FAILURE_LABELS = {
    "F01": "文件未解析",
    "F02": "原文提取不完整",
    "F03": "全文索引遗漏",
    "F04": "中文分词错误",
    "F05": "语义召回不足",
    "F06": "正确证据排序过低",
    "F07": "Chunk 上下文不足",
    "F08": "文档家族冗余",
    "F09": "跨文档证据缺失",
    "F10": "项目语境错误",
    "F11": "查询歧义",
    "F12": "表格结构丢失",
    "F13": "实体别名未关联",
    "F14": "过期证据",
    "F15": "评测标注问题",
}


def load_dataset(path: Path) -> list[dict]:
    items = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise SystemExit(f"{path}:{number} 不是合法 JSON：{exc}") from exc
        if not item.get("query"):
            raise SystemExit(f"{path}:{number} 缺少 query")
        answerable = item.get("answerable", item.get("type") != "no_answer")
        if answerable and "expect" not in item and "gold_assets" not in item:
            raise SystemExit(f"{path}:{number} 可答题缺少 expect 或 gold_assets")
        item.setdefault("id", item.get("question_id") or item["query"])
        item.setdefault("type", item.get("question_type") or "exact")
        item.setdefault("source", item.get("annotation_status") or "curated")
        items.append(item)
    return items


def _snapshot(db_path: Path) -> tuple[Path, Path]:
    """用 SQLite backup 做一致性快照。

    桌面端运行时会持续扫描/索引，直接对活库评测会得到漂移的数字；
    快照把「本次评测看到的数据」冻结下来，报告才可复现。
    """
    workdir = Path(tempfile.mkdtemp(prefix="shiyuan-bench-"))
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


def _match_rank(items: list[dict], expect: list[str]) -> int:
    """返回第一个命中期望文件的位置（1 起）；没有命中返回 0。

    家族归并后同一份文档只保留一个代表，但 `family_versions` 里仍可展开
    其他版本；检索界面能直接看到这些版本，因此它们也算该名次命中。
    """
    for rank, item in enumerate(items, start=1):
        candidates = [item, *(item.get("family_versions") or [])]
        for entry in candidates:
            haystack = f"{entry.get('name') or ''}\n{entry.get('path') or ''}"
            if any(token and token in haystack for token in expect):
                return rank
    return 0


def run(dataset: list[dict], db_path: Path, top: int, *,
        use_vector: bool = True, use_family: bool = True,
        warm: bool = True, fusion: str = "weighted",
        use_bridge: bool = False, use_routing: bool = False,
        use_sections: bool = False, diagnose: bool = False) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        if warm and use_vector:
            # 应用启动时会在后台预热模型与向量矩阵；这里同步预热一次，
            # 让测得的延迟反映稳态，而不是首查询的冷启动。
            try:
                search.search(conn, "检索预热", limit=3)
            except Exception:
                pass
        rows = []
        for item in dataset:
            started = time.perf_counter()
            result = search.search(conn, item["query"], limit=top,
                                   use_vector=use_vector, use_family=use_family,
                                   fusion=fusion, use_bridge=use_bridge,
                                   use_routing=use_routing,
                                   use_sections=use_sections)
            elapsed = (time.perf_counter() - started) * 1000
            items = result.get("items") or []
            kind = item.get("type") or "exact"
            answerable = bool(item.get("answerable", kind != "no_answer"))
            measured = eval_metrics.evaluate_items(item, items, top)
            if not answerable:
                # 无答案问题：不返回强命中即算正确。
                strong = [entry for entry in items if not entry.get("weak")]
                passed = len(strong) == 0
                rank = 0 if passed else 1
            else:
                rank = measured["rank"]
                passed = rank > 0
            row = {
                "id": item.get("id") or item["query"],
                "type": kind,
                "source": item.get("source") or "curated",
                "annotation_status": item.get("annotation_status") or "legacy",
                "answerable": answerable,
                "query": item["query"],
                "rank": rank,
                "passed": passed,
                "latency_ms": round(elapsed, 1),
                "top": [entry.get("name") for entry in items[:3]],
                "expect": item.get("expect") or [],
                "answer": item.get("answer") or item.get("expected_answer") or "",
                "notes": item.get("notes") or "",
                **measured,
            }
            if diagnose and not passed:
                row["failure_codes"] = attribute_failures(conn, item, row, items, top,
                                                          answerable)
            rows.append(row)
    finally:
        conn.close()
    return summarize(rows, top)


# ---------------------------------------------------------------- 失败归因（启发式）
def _asset_paths(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(row["asset_id"], (row["path"] or "").replace("\\", "/"))
            for row in conn.execute("SELECT asset_id, path FROM asset_locations")]


def _asset_state(conn: sqlite3.Connection, asset_id: str) -> tuple[int, int]:
    """返回 (当前版本 chunk 数, 解析产物数)。"""
    chunks = conn.execute(
        "SELECT COUNT(*) FROM chunks c JOIN content_versions v"
        " ON v.version_id = c.version_id AND v.is_current = 1"
        " WHERE v.asset_id = ?", (asset_id,)).fetchone()[0]
    artifacts = conn.execute(
        "SELECT COUNT(*) FROM parse_artifacts a JOIN content_versions v"
        " ON v.version_id = a.version_id AND v.is_current = 1"
        " WHERE v.asset_id = ?", (asset_id,)).fetchone()[0]
    return int(chunks), int(artifacts)


def _gold_asset_ids(gold_assets: list[str],
                    paths: list[tuple[str, str]]) -> list[str]:
    return [asset_id for asset_id, path in paths
            if any(token.replace("\\", "/") in path for token in gold_assets if token)]


def _gold_text(conn: sqlite3.Connection, asset_ids: list[str]) -> str:
    if not asset_ids:
        return ""
    marks = ",".join("?" for _ in asset_ids)
    rows = conn.execute(
        "SELECT c.text FROM chunks c JOIN content_versions v"
        " ON v.version_id = c.version_id AND v.is_current = 1"
        f" WHERE v.asset_id IN ({marks})", asset_ids).fetchall()
    return "\n".join(row[0] or "" for row in rows)


def attribute_failures(conn: sqlite3.Connection, item: dict, row: dict,
                       items: list[dict], top: int, answerable: bool) -> list[str]:
    """按任务书 F01–F15 给出启发式归因；无法判断时标记 UNCLASSIFIED 供人工复核。"""
    if not answerable:
        return []
    codes: list[str] = []
    gold = row.get("gold_assets") or []
    paths = _asset_paths(conn)
    matched = _gold_asset_ids(gold, paths)
    if not matched:
        return ["F15"]

    for asset_id in matched:
        chunks, artifacts = _asset_state(conn, asset_id)
        if chunks == 0:
            codes.append("F01" if artifacts == 0 else "F03")

    if row["rank"]:
        matched_entries = [
            entry for item_row in items[:top]
            for entry in eval_metrics.candidate_entries(item_row)
            if any(eval_metrics.entry_matches_asset(entry, token) for token in gold)
        ]
        if any(entry.get("stale") for entry in matched_entries):
            codes.append("F14")
        evidence_recall = row.get(f"evidence_recall@{top}")
        if evidence_recall is not None and evidence_recall < 1:
            codes.append("F07")
            if item.get("question_type") == "multi_hop" and row.get("evidence_count", 0) > 1:
                codes.append("F09")
        if len(matched_entries) < len(gold) and len(gold) > 1:
            codes.append("F09")
        return sorted(set(codes))

    # 前 K 条没命中：用更深的结果区分「排序过低」与「完全召回不到」。
    deep = search.search(conn, item["query"], limit=100, use_vector=True,
                         use_family=True).get("items") or []
    deep_rank = eval_metrics.first_hit_rank(deep, gold)
    if deep_rank:
        codes.append("F06")
        if any(entry.get("stale") for entry in deep[:100]):
            codes.append("F14")
        if deep_rank > top and any(
                eval_metrics.entry_matches_asset(version, token)
                for entry in deep[top:deep_rank]
                for token in gold
                for version in (entry.get("family_versions") or [])):
            codes.append("F08")
    else:
        text = _gold_text(conn, matched)
        variants = [value for value in query.analyze(item["query"])["variants"]
                    if value and len(value) >= 2]
        if text and any(value in text for value in variants):
            # 原文里有查询词，但候选阶段没召回：优先怀疑索引/分词。
            codes.append("F04" if any(
                len(value) == 2 and not value.isascii() for value in variants)
                else "F03")
        else:
            codes.append("F05")

    scope = item.get("project_scope")
    if scope:
        allowed, _ = projects.asset_filter(conn, scope, "project")
        if allowed is not None and not any(asset_id in allowed for asset_id in matched):
            codes.append("F10")
    if len(re.sub(r"\s+", "", item["query"])) <= 4:
        codes.append("F11")
    if any(evidence.get("sheet") for evidence in item.get("gold_evidence") or []):
        if not any(entry.get("sheet") for entry in items[:top]):
            codes.append("F12")
    return sorted(set(codes)) or ["UNCLASSIFIED"]


def summarize(rows: list[dict], top: int) -> dict:
    answered = [row for row in rows if row.get("answerable", row["type"] != "no_answer")]
    latencies = sorted(row["latency_ms"] for row in rows)

    def ratio(values: list[float | bool | None]) -> float:
        values = [value for value in values if value is not None]
        return round(sum(1 for value in values if value) / len(values), 4) if values else 0.0

    def mean(values: list[float | None]) -> float | None:
        values = [value for value in values if value is not None]
        return round(statistics.fmean(values), 4) if values else None

    metrics = {
        "queries": len(rows),
        "answerable": len(answered),
        "hit@1": ratio([row.get("hit@1") for row in answered]),
        f"hit@{top}": ratio([row.get(f"hit@{top}") for row in answered]),
        # 历史字段：旧实现的 recall@K 实际是 Hit@K，保留名字并明确标注。
        "recall@5_legacy_hit": ratio([0 < row["rank"] <= 5 for row in answered]),
        f"recall@{top}_legacy_hit": ratio([0 < row["rank"] <= top for row in answered]),
        f"recall@{top}": mean([row.get(f"recall@{top}") for row in answered]) or 0.0,
        f"evidence_recall@{top}": mean(
            [row.get(f"evidence_recall@{top}") for row in answered]),
        f"all_evidence_recall@{top}": mean(
            [row.get(f"all_evidence_recall@{top}") for row in answered]),
        "fact_coverage": mean([row.get("fact_coverage") for row in answered]),
        "mrr": mean([row.get("mrr") for row in answered]) or 0.0,
        "no_answer_accuracy": ratio([row["passed"] for row in rows
                                     if not row.get("answerable", True)]),
        "latency_p50_ms": latencies[len(latencies) // 2] if latencies else 0,
        "latency_p95_ms": latencies[min(len(latencies) - 1,
                                        int(len(latencies) * 0.95))] if latencies else 0,
    }
    by_type: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_type[row["type"]].append(row)
    metrics["by_type"] = {}
    for kind, group in sorted(by_type.items()):
        group_answerable = [row for row in group if row.get("answerable", True)]
        metrics["by_type"][kind] = {
            "queries": len(group),
            "hit@1": ratio([row.get("hit@1") for row in group_answerable]),
            "passed": ratio([row["passed"] for row in group]),
        }
    by_source: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_source[row.get("source") or "curated"].append(row)
    metrics["by_source"] = {}
    for source, group in sorted(by_source.items()):
        # 无答案题没有正确答案文件，rank 恒为 0；把它算进 hit@1 会低估召回。
        group_answerable = [row for row in group if row.get("answerable", True)]
        metrics["by_source"][source] = {
            "queries": len(group),
            "answerable": len(group_answerable),
            "hit@1": ratio([row.get("hit@1") for row in group_answerable]),
            f"hit@{top}": ratio([row.get(f"hit@{top}") for row in group_answerable]),
            "mrr": mean([row.get("mrr") for row in group_answerable]) or 0.0,
            "passed": ratio([row["passed"] for row in group]),
        }
    statuses: dict[str, int] = defaultdict(int)
    for row in rows:
        statuses[row.get("annotation_status") or "legacy"] += 1
    metrics["annotation_status"] = dict(sorted(statuses.items()))
    failures: dict[str, int] = defaultdict(int)
    for row in rows:
        for code in row.get("failure_codes") or []:
            failures[code] += 1
    if failures:
        metrics["failure_codes"] = dict(sorted(failures.items()))
        metrics["failure_labels"] = {code: FAILURE_LABELS.get(code, code)
                                     for code in failures}
    return {"metrics": metrics, "rows": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SourceLoom 真实问句检索基线")
    parser.add_argument("--dataset", required=True, action="append",
                        help="JSONL 问句集，可重复传入多个文件")
    parser.add_argument("--db", default=None, help="知识库路径，默认取 app_home")
    parser.add_argument("--top", type=int, default=10, help="返回条数，默认 10")
    parser.add_argument("--json", default=None, help="把完整结果写入 JSON 文件")
    parser.add_argument("--quiet", action="store_true", help="只打印汇总")
    parser.add_argument("--no-vector", action="store_true", help="消融：关闭向量通道")
    parser.add_argument("--no-family", action="store_true", help="消融：关闭家族归并与注入")
    parser.add_argument("--no-warm", action="store_true",
                        help="不做向量预热，测量首查询冷启动（默认预热）")
    parser.add_argument("--fusion", choices=("weighted", "rrf"), default="weighted",
                        help="融合方式：默认整数加权，rrf 为名次倒数融合")
    parser.add_argument("--bridge", action="store_true",
                        help="实验：开启编号/版本型第二轮线索扩展")
    parser.add_argument("--routing", action="store_true",
                        help="实验：按问题类型路由家族归并（开放问题保留全部版本）")
    parser.add_argument("--sections", action="store_true",
                        help="实验：启用文档层级（章节标题加成与邻近上下文）")
    parser.add_argument("--snapshot", action="store_true",
                        help="先把活库备份成一致性快照再评测（桌面端运行时可复现）")
    parser.add_argument("--diagnose", action="store_true",
                        help="对未命中的题做 F01–F15 启发式失败归因（会额外做深召回）")
    args = parser.parse_args(argv)

    dataset_paths = []
    for value in args.dataset:
        path = Path(value)
        if not path.is_absolute():
            path = ROOT / path
        dataset_paths.append(path)
    db_path = Path(args.db) if args.db else config.db_path()
    if not db_path.exists():
        raise SystemExit(f"数据库不存在：{db_path}")

    dataset: list[dict] = []
    for path in dataset_paths:
        dataset.extend(load_dataset(path))
    snapshot_dir: Path | None = None
    if args.snapshot:
        db_path, snapshot_dir = _snapshot(db_path)
    try:
        report = run(dataset, db_path, max(1, args.top),
                     use_vector=not args.no_vector, use_family=not args.no_family,
                     warm=not args.no_warm, fusion=args.fusion,
                     use_bridge=args.bridge, use_routing=args.routing,
                     use_sections=args.sections, diagnose=args.diagnose)
    finally:
        if snapshot_dir is not None:
            shutil.rmtree(snapshot_dir, ignore_errors=True)
    metrics = report["metrics"]
    channels = ("+".join(name for name, on in (
        ("path/name", True), ("fulltext", True),
        ("vector", not args.no_vector), ("family", not args.no_family)) if on))
    names = "+".join(path.name for path in dataset_paths)
    if args.fusion != "weighted":
        channels += f" · fusion={args.fusion}"
    if args.bridge:
        channels += " · bridge"
    if args.routing:
        channels += " · routing"
    if args.sections:
        channels += " · sections"
    print(f"# {names} · {metrics['queries']} 题 · 库 {db_path.name} · 通道 {channels}")
    print(f"标注状态: {metrics['annotation_status']}")
    for key in ("hit@1", f"hit@{args.top}", f"recall@{args.top}_legacy_hit",
                f"recall@{args.top}", f"evidence_recall@{args.top}",
                f"all_evidence_recall@{args.top}", "fact_coverage", "mrr",
                "no_answer_accuracy", "latency_p50_ms", "latency_p95_ms"):
        value = metrics.get(key)
        print(f"{key}: {'—' if value is None else value}")
    for kind, stats in metrics["by_type"].items():
        print(f"  [{kind}] {stats['queries']} 题 · hit@1={stats['hit@1']} · "
              f"passed={stats['passed']}")
    for source, stats in metrics.get("by_source", {}).items():
        print(f"  <{source}> {stats['queries']} 题（可答 {stats['answerable']}）· "
              f"hit@1={stats['hit@1']} · hit@{args.top}={stats[f'hit@{args.top}']} · "
              f"MRR={stats['mrr']}")
    if metrics.get("failure_codes"):
        print("\n失败归因（启发式，需人工复核）:")
        for code, count in metrics["failure_codes"].items():
            print(f"  {code} {metrics['failure_labels'][code]}: {count} 题")
    if not args.quiet:
        print("\n失败与明细：")
        for row in report["rows"]:
            status = "OK " if row["passed"] else "MISS"
            codes = f" [{','.join(row['failure_codes'])}]" if row.get("failure_codes") else ""
            print(f"{status} {row['id']} rank={row['rank']}{codes} "
                  f"{row['query'][:40]} -> {row['top']} (期望 {row['expect']})")
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
