"""确定性实体抽取与本地 jieba 词性标注的对照（Task 18）。

不是完整 NER 模型对比：jieba 的 nr/ns/nt/nz 词性只作为轻量本地基线，
用同一批文档比较实体数量、类型覆盖与识别结果差异。

用法：
    cd core
    python -m benchmarks.ner_compare --db D:/.../shiyuan.db --sample 200
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import entities  # noqa: E402


def _docs(conn: sqlite3.Connection, sample: int) -> list[tuple[str, str]]:
    ids = [row["asset_id"] for row in conn.execute(
        "SELECT DISTINCT l.asset_id FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = c.asset_id"
        " JOIN sources s ON s.source_id = l.source_id"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'"
        " ORDER BY l.asset_id")]
    if sample > 0 and len(ids) > sample:
        step = len(ids) / sample
        ids = [ids[min(len(ids) - 1, int(index * step))] for index in range(sample)]
    docs: list[tuple[str, str]] = []
    for asset_id in ids:
        rows = conn.execute(
            "SELECT c.text FROM chunks c"
            " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
            " WHERE c.asset_id = ? ORDER BY c.ordinal LIMIT 50", (asset_id,)).fetchall()
        text = "\n".join(row["text"] or "" for row in rows)[:20000]
        docs.append((asset_id, text))
    return docs


def run(db_path: Path, sample: int) -> dict:
    import jieba
    import jieba.posseg as posseg

    jieba.setLogLevel(20)
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        docs = _docs(conn, sample)
    finally:
        conn.close()

    deterministic: dict[str, set[str]] = defaultdict(set)
    jieba_entities: dict[str, set[str]] = defaultdict(set)
    started = time.perf_counter()
    for _asset_id, text in docs:
        for kind, canonical, _display, _offset in entities.extract_entities(
                text, include_terms=False):
            deterministic[kind].add(canonical)
    deterministic_seconds = time.perf_counter() - started
    started = time.perf_counter()
    for _asset_id, text in docs:
        for word, flag in posseg.cut(text):
            if flag in {"nr", "ns", "nt", "nz"} and len(word) >= 2:
                jieba_entities[flag].add(word)
    jieba_seconds = time.perf_counter() - started
    det_values = {value for values in deterministic.values() for value in values}
    jieba_values = {value for values in jieba_entities.values() for value in values}
    return {
        "documents": len(docs),
        "deterministic": {
            "unique": len(det_values),
            "by_kind": {kind: len(values) for kind, values in deterministic.items()},
            "seconds": round(deterministic_seconds, 2),
            "samples": sorted(det_values)[:20],
        },
        "jieba_pos": {
            "unique": len(jieba_values),
            "by_flag": {flag: len(values) for flag, values in jieba_entities.items()},
            "seconds": round(jieba_seconds, 2),
            "samples": sorted(jieba_values)[:20],
        },
        "overlap": len(det_values & jieba_values),
        "scope": "parsed_documents_sample",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="实体抽取与 jieba 词性基线对照")
    parser.add_argument("--db", required=True)
    parser.add_argument("--sample", type=int, default=200)
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)
    report = run(Path(args.db), args.sample)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
