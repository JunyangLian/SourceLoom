"""生成真实评测集待标注队列。

任务书要求「缺少人工标注或用户资料时，不得编造真实问题来源，可以建立待标注队列」。
本脚本从真实库抽样文档与原文片段，预填 gold_assets / gold_evidence（文件、页码、
字符区间、引文），把问题留给人工补写；输出记录统一标记 `annotation_status=pending`，
不会被计入正式真实评测结果。

用法：
    cd core
    python -m benchmarks.annotation_queue --db D:/.../shiyuan.db \
        --out D:/ShiyuanData/evals/real_world_queue.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db as shiyuan_db  # noqa: E402 - 需要先补 sys.path

# 按任务书 7.2 的建议分布（共 100 道可答题 + 20 道无答案占位）。
PLAN = (
    ("fact_lookup", 20, None),
    ("semantic", 20, None),
    ("multi_hop", 20, None),
    ("topic", 15, None),
    ("structured", 15, {"xlsx", "xls", "xlsm", "csv", "tsv"}),
    ("version", 10, "versioned"),
)
NO_ANSWER_SLOTS = 20
QUOTE_CHARS = 160


def _open(db_path: Path) -> shiyuan_db.Connection:
    return shiyuan_db.connect(db_path)


def _candidates(conn: shiyuan_db.Connection, *, exts: set[str] | None,
                versioned: bool, limit: int,
                exclude: set[str] | None = None) -> list:
    where = [
        "l.availability = 'AVAILABLE'",
        "s.state = 'active'",
        "length(c.text) >= 80",
        "v.is_current = 1",
    ]
    params: list = []
    if exts:
        where.append("l.ext IN (" + ",".join("?" for _ in exts) + ")")
        params.extend(sorted(exts))
    if versioned:
        where.append(
            "l.asset_id IN (SELECT m.asset_id FROM document_family_members m"
            " WHERE m.family_id IN (SELECT family_id FROM document_family_members"
            " GROUP BY family_id HAVING COUNT(*) > 1))")
    # PostgreSQL 没有 rowid，用 row_number 生成稳定的抽样序号。
    base = (
        "WITH sampled AS ("
        " SELECT c.chunk_id, c.text, c.page, c.sheet, c.char_start, c.char_end,"
        " l.asset_id, l.path, l.ext, l.source_id, l.mtime_ns,"
        " ROW_NUMBER() OVER (ORDER BY c.chunk_id) AS rn"
        " FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " JOIN sources s ON s.source_id = l.source_id"
        " WHERE " + " AND ".join(where)
        + ") SELECT * FROM sampled WHERE (rn % ?) = 0 ORDER BY rn LIMIT ?"
    )
    total = conn.execute(
        "SELECT COUNT(*) FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " JOIN sources s ON s.source_id = l.source_id"
        " WHERE " + " AND ".join(where), params).fetchone()[0]
    # 按总行数选步长再逐级减半，避免抽样集中在最早索引的少数工作簿。
    stride = max(1, int(total) // max(1, limit * 20))
    strides = [stride]
    while stride > 1:
        stride = max(1, stride // 4)
        strides.append(stride)
    picked: list = []
    for step in strides:
        rows = conn.execute(base, [*params, step, max(limit * 12, 400)]).fetchall()
        seen: set[str] = set(exclude or ())
        picked = []
        for row in rows:
            if row["asset_id"] in seen:
                continue
            seen.add(row["asset_id"])
            picked.append(row)
            if len(picked) >= limit:
                return picked
    return picked


def _record(index: int, message_type: str, row) -> dict:
    base = {
        "question_id": f"real_{index:03d}",
        "query": "",
        "question_type": message_type,
        "project_scope": None,
        "answerable": message_type != "no_answer",
        "gold_assets": [],
        "gold_evidence": [],
        "required_facts": [],
        "acceptable_evidence_alternatives": [],
        "expected_answer": "",
        "forbidden_sources": [],
        "annotation_status": "pending",
        "annotation_notes": "",
    }
    if row is None:
        base["annotation_notes"] = (
            "无答案题占位：请填写一个库里确实没有答案的真实问题，并人工确认全库无答案。")
        return base
    quote = " ".join((row["text"] or "").split())[:QUOTE_CHARS]
    evidence = {"asset": row["path"], "quote": quote}
    if row["page"] is not None:
        evidence["page"] = int(row["page"])
    if row["sheet"] is not None:
        evidence["sheet"] = row["sheet"]
    if row["char_start"] is not None and row["char_end"] is not None:
        evidence["char_start"] = int(row["char_start"])
        evidence["char_end"] = int(row["char_end"])
    base["gold_assets"] = [row["path"]]
    base["gold_evidence"] = [evidence]
    base["annotation_notes"] = (
        "请根据片段写一个用户会问的问题，并填写 expected_answer / required_facts；"
        "如答案需要其他文件，补充 gold_assets 与 gold_evidence。")
    return base


def build(db_path: Path, out: Path) -> dict:
    conn = _open(db_path)
    try:
        records: list[dict] = []
        index = 0
        used: set[str] = set()
        for message_type, count, rule in PLAN:
            if rule == "versioned":
                rows = _candidates(conn, exts=None, versioned=True, limit=count,
                                   exclude=used)
            elif isinstance(rule, set):
                rows = _candidates(conn, exts=rule, versioned=False, limit=count,
                                   exclude=used)
            else:
                rows = _candidates(conn, exts=None, versioned=False, limit=count,
                                   exclude=used)
            for row in rows:
                used.add(row["asset_id"])
                index += 1
                records.append(_record(index, message_type, row))
        for _ in range(NO_ANSWER_SLOTS):
            index += 1
            records.append(_record(index, "no_answer", None))
        by_type: dict[str, int] = {}
        by_ext: dict[str, int] = {}
        for record in records:
            by_type[record["question_type"]] = by_type.get(record["question_type"], 0) + 1
            if record["gold_assets"]:
                ext = Path(record["gold_assets"][0]).suffix.lower().lstrip(".")
                by_ext[ext] = by_ext.get(ext, 0) + 1
    finally:
        conn.close()

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"records": len(records), "by_type": by_type, "by_ext": by_ext,
            "out": str(out)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成真实评测集待标注队列")
    parser.add_argument("--db", required=True)
    parser.add_argument("--out", default="D:/ShiyuanData/evals/real_world_queue.jsonl")
    args = parser.parse_args(argv)
    if not args.db.startswith(("postgres://", "postgresql://")) and not Path(args.db).exists():
        raise SystemExit(f"数据库不存在：{args.db}")
    summary = build(args.db, Path(args.out))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("注意：pending 记录只是待标注队列，未人工核验，不能计入正式评测结果。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
