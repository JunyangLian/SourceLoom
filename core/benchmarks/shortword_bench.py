"""Phase 2.1：两字词兜底方案对照（S0–S4）。

在真实 chunk 抽样上比较：
    S0  当前 instr 全表兜底
    S1  Bigram 倒排索引（CJK 2-gram + 2–3 字符 ASCII 词）
    S2  预分词 FTS5（jieba 词）
    S3  路径预过滤 + 精确匹配
    S4  S1 + 长词 trigram 的 RRF 合并

指标：候选召回、hit@10、P50/P95、候选数、构建时间与索引体积。
只评估「期望文件出现在本次抽样语料中」的题，避免把抽样缺失算成召回失败。

用法：
    cd core
    python -m benchmarks.shortword_bench --db D:/ShiyuanData/shiyuan.db --sizes 20000 100000
"""

from __future__ import annotations

import argparse
import json
import math
import re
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

from shiyuan import query  # noqa: E402

from benchmarks.retrieval_eval import load_dataset  # noqa: E402
from benchmarks.storage_bench import load_chunks  # noqa: E402

CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
ASCII_SHORT = re.compile(r"[A-Za-z0-9_]{2,3}")


def short_units(analysis: dict) -> list[str]:
    """与生产一致：ASCII 2–3 字符优先，其次 CJK 2 字词，最多 3 个。"""
    ascii_units = [value for value in analysis["variants"]
                   if value.isascii() and 2 <= len(value) <= 3]
    cjk_units = [value for value in analysis["variants"]
                 if len(value) == 2 and not value.isascii()]
    return (ascii_units + cjk_units)[:3]


def long_units(analysis: dict) -> list[str]:
    return [value for value in analysis["variants"]
            if len(value) >= 3 and not (value.isascii() and len(value) <= 2)][:8]


def bigram_tokens(text: str) -> str:
    tokens: set[str] = set()
    for run in CJK_RUN.findall(text or ""):
        for index in range(len(run) - 1):
            tokens.add(run[index:index + 2])
    for word in ASCII_SHORT.findall(text or ""):
        tokens.add(word.lower())
    return " ".join(sorted(tokens))


def jieba_tokens(text: str) -> str:
    import jieba

    jieba.setLogLevel(20)
    tokens = {word.lower() for word in jieba.lcut(text or "") if len(word) >= 2}
    for word in ASCII_SHORT.findall(text or ""):
        tokens.add(word.lower())
    return " ".join(sorted(tokens))


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = OFF")
    conn.execute("PRAGMA synchronous = OFF")
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def _size_mb(path: Path) -> float:
    return round(path.stat().st_size / 1024 / 1024, 1)


def build_chunks(workdir: Path, chunks: list[dict], paths: dict[str, str]) -> dict:
    path = workdir / "chunks.db"
    started = time.perf_counter()
    conn = _open(path)
    conn.execute("CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, text TEXT, path TEXT)")
    conn.executemany(
        "INSERT INTO chunks(chunk_id, text, path) VALUES (?, ?, ?)",
        [(chunk["chunk_id"], chunk["text"], paths.get(chunk["chunk_id"], ""))
         for chunk in chunks])
    conn.commit()
    build_s = time.perf_counter() - started
    conn.close()
    return {"build_s": round(build_s, 2), "index_mb": _size_mb(path)}


def build_fts(workdir: Path, name: str, chunks: list[dict], paths: dict[str, str],
              tokens) -> dict:
    path = workdir / f"{name}.db"
    started = time.perf_counter()
    conn = _open(path)
    if name == "trigram":
        conn.execute("CREATE VIRTUAL TABLE fts USING fts5(text, chunk_id UNINDEXED,"
                     " path UNINDEXED, tokenize='trigram')")
    else:
        conn.execute("CREATE VIRTUAL TABLE fts USING fts5(tokens, chunk_id UNINDEXED,"
                     " path UNINDEXED, tokenize='unicode61')")
    batch = []
    for chunk in chunks:
        text = chunk["text"]
        value = text if name == "trigram" else tokens(text)
        batch.append((value, chunk["chunk_id"], paths.get(chunk["chunk_id"], "")))
        if len(batch) >= 2000:
            conn.executemany("INSERT INTO fts VALUES (?, ?, ?)", batch)
            batch = []
    if batch:
        conn.executemany("INSERT INTO fts VALUES (?, ?, ?)", batch)
    conn.commit()
    build_s = time.perf_counter() - started
    conn.close()
    return {"build_s": round(build_s, 2), "index_mb": _size_mb(path)}


def _rows(conn: sqlite3.Connection, sql: str, params: list) -> list[tuple[str, str]]:
    return [(row[0], row[1]) for row in conn.execute(sql, params).fetchall()]


def query_s0(conn, units: list[str], top: int) -> list[tuple[str, str]]:
    clauses = " OR ".join(
        "instr(lower(text), ?) > 0" if unit.isascii() else "instr(text, ?) > 0"
        for unit in units)
    params = [unit.lower() if unit.isascii() else unit for unit in units]
    return _rows(conn, f"SELECT chunk_id, path FROM chunks WHERE ({clauses}) LIMIT {top}", params)


def query_s1(conn, units: list[str], top: int) -> list[tuple[str, str]]:
    match = " OR ".join('"' + unit.replace('"', '""') + '"' for unit in units)
    return _rows(conn, "SELECT chunk_id, path FROM fts WHERE fts MATCH ?"
                       f" ORDER BY rank LIMIT {top}", [match])


def query_s2(conn, question: str, top: int) -> list[tuple[str, str]]:
    import jieba

    jieba.setLogLevel(20)
    units = [word.lower() for word in jieba.lcut(question) if len(word) >= 2][:8]
    if not units:
        return []
    match = " OR ".join('"' + unit.replace('"', '""') + '"' for unit in units)
    return _rows(conn, "SELECT chunk_id, path FROM fts WHERE fts MATCH ?"
                       f" ORDER BY rank LIMIT {top}", [match])


def query_s3(conn, units: list[str], top: int) -> list[tuple[str, str]]:
    path_clauses = " OR ".join("instr(lower(path), ?) > 0" for _ in units)
    text_clauses = " OR ".join(
        "instr(lower(text), ?) > 0" if unit.isascii() else "instr(text, ?) > 0"
        for unit in units)
    params = [unit.lower() for unit in units]
    params += [unit.lower() if unit.isascii() else unit for unit in units]
    return _rows(conn, "SELECT chunk_id, path FROM chunks WHERE"
                       f" ({path_clauses}) AND ({text_clauses}) LIMIT {top}", params)


def _merge_rrf(short_rows: list[tuple[str, str]],
               long_rows: list[tuple[str, str]], top: int) -> list[tuple[str, str]]:
    scores: dict[str, float] = {}
    paths: dict[str, str] = {}
    for rows in (short_rows, long_rows):
        for rank, (chunk_id, path) in enumerate(rows, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (60 + rank)
            paths[chunk_id] = path
    ranked = sorted(scores, key=lambda chunk_id: -scores[chunk_id])[:top]
    return [(chunk_id, paths[chunk_id]) for chunk_id in ranked]


def query_s4(bigram_conn, trigram_conn, units: list[str], longs: list[str],
             top: int) -> list[tuple[str, str]]:
    short_rows = query_s1(bigram_conn, units, top) if units else []
    long_rows = []
    if longs:
        match = " OR ".join('"' + unit.replace('"', '""') + '"' for unit in longs)
        long_rows = _rows(trigram_conn, "SELECT chunk_id, path FROM fts WHERE fts MATCH ?"
                                        f" ORDER BY rank LIMIT {top}", [match])
    return _merge_rrf(short_rows, long_rows, top)


def query_s0_long(chunks_conn, trigram_conn, units: list[str], longs: list[str],
                  top: int) -> list[tuple[str, str]]:
    short_rows = query_s0(chunks_conn, units, top) if units else []
    long_rows = []
    if longs:
        match = " OR ".join('"' + unit.replace('"', '""') + '"' for unit in longs)
        long_rows = _rows(trigram_conn, "SELECT chunk_id, path FROM fts WHERE fts MATCH ?"
                                        f" ORDER BY rank LIMIT {top}", [match])
    return _merge_rrf(short_rows, long_rows, top)


def _match(rows: list[tuple[str, str]], expect: list[str]) -> int:
    for rank, (_, path) in enumerate(rows, start=1):
        haystack = (path or "").replace("\\", "/")
        name = haystack.rsplit("/", 1)[-1]
        if any(token and (token in haystack or token in name) for token in expect):
            return rank
    return 0


def _pct(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * ratio))], 1)


def evaluate(name: str, questions: list[dict], run_query, build: dict,
             top: int) -> dict:
    run_query(questions[0])  # 预热
    latencies: list[float] = []
    ranks: list[int] = []
    counts: list[int] = []
    for item in questions:
        started = time.perf_counter()
        rows = run_query(item)
        latencies.append((time.perf_counter() - started) * 1000)
        ranks.append(_match(rows, item.get("expect") or []))
        counts.append(len(rows))
    total = len(ranks) or 1
    return {
        "method": name,
        "queries": len(ranks),
        "recall": round(sum(1 for rank in ranks if rank > 0) / total, 4),
        "hit@10": round(sum(1 for rank in ranks if 0 < rank <= 10) / total, 4),
        "mrr": round(statistics.fmean([1 / rank if rank else 0.0 for rank in ranks]), 4),
        "avg_candidates": round(statistics.fmean(counts), 1) if counts else 0,
        "p50_ms": _pct(latencies, 0.50),
        "p95_ms": _pct(latencies, 0.95),
        "p99_ms": _pct(latencies, 0.99),
        **build,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="两字词兜底方案 S0–S4 对照")
    parser.add_argument("--db", required=True)
    parser.add_argument("--dataset", action="append", default=None)
    parser.add_argument("--sizes", type=int, nargs="+", default=[20000])
    parser.add_argument("--top", type=int, default=5000)
    parser.add_argument("--max-questions", type=int, default=0)
    parser.add_argument("--skip-jieba", action="store_true",
                        help="跳过 jieba 预分词（大规模构建很慢）")
    parser.add_argument("--skip-trigram", action="store_true",
                        help="跳过 trigram 长词表（大规模只测短词索引时使用）")
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)

    paths = [Path(value) for value in (args.dataset or [
        r"D:/ShiyuanData/evals/retrieval_seed.jsonl",
        r"D:/ShiyuanData/evals/retrieval_auto.jsonl",
    ])]
    dataset: list[dict] = []
    for path in paths:
        dataset.extend(load_dataset(path))
    dataset = [item for item in dataset
               if (item.get("type") or "exact") != "no_answer"
               and short_units(query.analyze(item["query"]))]
    if args.max_questions:
        dataset = dataset[: args.max_questions]

    report = {"questions": len(dataset), "top": args.top, "results": []}
    for size in args.sizes:
        chunks, chunk_paths = load_chunks(Path(args.db), size)
        # 只保留期望文件确实在本次抽样里的题，避免把抽样缺失算召回失败。
        path_blob = "\n".join(
            (path or "").replace("\\", "/") for path in chunk_paths.values())
        available = [
            item for item in dataset
            if any(token and token in path_blob for token in (item.get("expect") or []))
        ]
        if not available:
            print(f"\n== {len(chunks)} chunks == 没有可评估题（期望文件未抽样到）")
            continue
        workdir = Path(tempfile.mkdtemp(prefix="shiyuan-shortword-"))
        print(f"\n== {len(chunks)} chunks · {len(available)} 题可评估 ==")
        try:
            base = build_chunks(workdir, chunks, chunk_paths)
            bigram = build_fts(workdir, "bigram", chunks, chunk_paths, bigram_tokens)
            jieba = (None if args.skip_jieba else
                     build_fts(workdir, "jieba", chunks, chunk_paths, jieba_tokens))
            trigram = (None if args.skip_trigram else
                       build_fts(workdir, "trigram", chunks, chunk_paths, lambda text: text))

            chunks_conn = sqlite3.connect(workdir / "chunks.db")
            bigram_conn = sqlite3.connect(workdir / "bigram.db")
            jieba_conn = (None if jieba is None else
                          sqlite3.connect(workdir / "jieba.db"))
            trigram_conn = (None if trigram is None else
                            sqlite3.connect(workdir / "trigram.db"))
            try:
                builders = [
                    ("s0", lambda item: query_s0(
                        chunks_conn, short_units(query.analyze(item["query"])), args.top), base),
                    ("s1", lambda item: query_s1(
                        bigram_conn, short_units(query.analyze(item["query"])), args.top), bigram),
                ]
                if jieba is not None:
                    builders.append(
                        ("s2", lambda item: query_s2(jieba_conn, item["query"], args.top),
                         jieba))
                builders.extend([
                    ("s3", lambda item: query_s3(
                        chunks_conn, short_units(query.analyze(item["query"])), args.top), base),
                ])
                if trigram is not None:
                    builders.extend([
                        ("s0_long", lambda item: query_s0_long(
                            chunks_conn, trigram_conn,
                            short_units(query.analyze(item["query"])),
                            long_units(query.analyze(item["query"])), args.top),
                         {"build_s": round(base["build_s"] + trigram["build_s"], 2),
                          "index_mb": round(base["index_mb"] + trigram["index_mb"], 1)}),
                        ("s4", lambda item: query_s4(
                            bigram_conn, trigram_conn,
                            short_units(query.analyze(item["query"])),
                            long_units(query.analyze(item["query"])), args.top),
                         {"build_s": round(bigram["build_s"] + trigram["build_s"], 2),
                          "index_mb": round(bigram["index_mb"] + trigram["index_mb"], 1)}),
                    ])
                for name, runner, build in builders:
                    result = evaluate(name, available, runner, build, args.top)
                    result["size"] = len(chunks)
                    print(f"  {name}: {json.dumps(result, ensure_ascii=False)}")
                    report["results"].append(result)
            finally:
                for conn in (chunks_conn, bigram_conn, jieba_conn, trigram_conn):
                    if conn is not None:
                        conn.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
