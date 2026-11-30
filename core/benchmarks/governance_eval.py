"""候选治理机制评测（v0.7 Task 51）。

在受控合成语料上验证治理规则本身（不是模型质量）：

- 确定性来源：应自动进入正式知识（A 级）；
- 逐字可核验的模型候选：应进入待审核，但允许批量通过（B 级）；
- 需要语义判断的候选：必须逐条审核（C 级）；
- 证据不成立：应在提交校验阶段拒绝（D）；
- 重复候选：应合并而不是重复入库；
- 超期候选：只能标记 expired，不能删除。

输出：治理判定准确率、误晋升率、可批量比例、重复合并率、
积压与过期后的审计保留情况。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import (db, indexer, knowledge_atoms, knowledge_governance,  # noqa: E402
                     scanner, store)

VERIFIABLE = 20
SEMANTIC = 20
INVALID = 10
DUPLICATES = 10


def _corpus() -> dict[str, str]:
    lines = ["# 批次记录"]
    for index in range(1, VERIFIABLE + 1):
        lines.append(f"第{index}批次的样本数为 {index * 10} 批。")
    for index in range(1, SEMANTIC + 1):
        lines.append(f"第{index}批次的处理结论为质量合格。")
    return {"批次记录.md": "\n".join(lines) + "\n"}


def _build(folder: Path):
    root = folder / "语料"
    root.mkdir(parents=True)
    for name, text in _corpus().items():
        (root / name).write_text(text, encoding="utf-8")
    conn = db.connect(folder / "governance.db")
    db.init_db(conn)
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    conn.commit()
    return conn


def _chunk(conn, index: int):
    return conn.execute(
        "SELECT * FROM chunks WHERE text LIKE ? ORDER BY ordinal LIMIT 1",
        (f"%第{index}批次%",)).fetchone()


def _evidence(chunk, quote: str) -> list[dict]:
    return [{"asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
             "chunk_id": chunk["chunk_id"], "quote": quote}]


def run() -> dict:
    with tempfile.TemporaryDirectory(prefix="shiyuan-governance-") as folder:
        conn = _build(Path(folder))
        try:
            expectations = []
            for index in range(1, VERIFIABLE + 1):
                chunk = _chunk(conn, index)
                quote = f"第{index}批次的样本数为 {index * 10} 批"
                result = knowledge_atoms.submit(conn, {
                    "knowledge_type": "measurement",
                    "subject": f"第{index}批次的样本数",
                    "predicate": "value", "value": index * 10,
                    "value_type": "number", "unit": "批",
                    "statement": quote + "。",
                }, source="external_model", evidence=_evidence(chunk, quote))
                expectations.append({"id": result["candidate_id"],
                                      "expected": "needs_review",
                                      "tier": "B"})
            for index in range(1, SEMANTIC + 1):
                chunk = _chunk(conn, index)
                quote = f"第{index}批次的处理结论为质量合格"
                result = knowledge_atoms.submit(conn, {
                    "knowledge_type": "conclusion",
                    "subject": f"第{index}批次", "predicate": "conclusion",
                    "value": "质量合格", "value_type": "string", "unit": "",
                    "statement": quote + "。",
                }, source="external_agent", evidence=_evidence(chunk, quote))
                expectations.append({"id": result["candidate_id"],
                                      "expected": "needs_review",
                                      "tier": "C"})
            for index in range(1, INVALID + 1):
                chunk = _chunk(conn, index)
                quote = f"第{index}批次的样本数为 {index * 10} 批"
                result = knowledge_atoms.submit(conn, {
                    "knowledge_type": "measurement",
                    "subject": f"第{index}批次的样本数",
                    "predicate": "value", "value": index * 10 + 1,
                    "value_type": "number", "unit": "批",
                    "statement": quote + "。",
                }, source="external_model", evidence=_evidence(chunk, quote))
                expectations.append({"id": result["candidate_id"],
                                      "expected": "rejected", "tier": "D"})
            for index in range(1, DUPLICATES + 1):
                chunk = _chunk(conn, index)
                quote = f"第{index}批次的样本数为 {index * 10} 批"
                result = knowledge_atoms.submit(conn, {
                    "knowledge_type": "measurement",
                    "subject": f"第{index}批次的样本数",
                    "predicate": "value", "value": index * 10,
                    "value_type": "number", "unit": "批",
                    "statement": quote + "。",
                }, source="external_model", evidence=_evidence(chunk, quote))
                expectations.append({"id": result["candidate_id"],
                                      "expected": "merged", "tier": "B"})
            conn.commit()

            rows = {}
            for item in expectations:
                row = conn.execute(
                    "SELECT status, tier FROM knowledge_candidates"
                    " WHERE candidate_id = ?", (item["id"],)).fetchone()
                rows[item["id"]] = {"status": row["status"], "tier": row["tier"],
                                    "expected": item["expected"]}
            matched = sum(1 for row in rows.values()
                          if row["status"] == row["expected"])
            wrong_promotions = sum(
                1 for row in rows.values()
                if row["expected"] in {"needs_review", "rejected"}
                and row["status"] in {"approved", "promoted"})
            backlog = knowledge_governance.backlog(conn, overdue_days=0)
            review_ids = [candidate_id for candidate_id, row in rows.items()
                          if row["status"] == "needs_review"]
            bulk = knowledge_governance.bulk_review(
                conn, review_ids, "approve", actor="benchmark")
            conn.commit()
            expired = knowledge_governance.expire_stale(
                conn, days=0, actor="benchmark")
            conn.commit()
            final = knowledge_governance.backlog(conn)
            total = len(rows)
            tiers = {}
            for row in rows.values():
                tiers[row["tier"]] = tiers.get(row["tier"], 0) + 1
            active_atoms = conn.execute(
                "SELECT COUNT(*) FROM knowledge_atoms"
                " WHERE lifecycle_status = 'active'").fetchone()[0]
            events = conn.execute(
                "SELECT COUNT(*) FROM knowledge_candidate_events").fetchone()[0]
            return {
                "candidates": total,
                "tiers": tiers,
                "governance_accuracy": round(matched / total, 4),
                "error_promotion_rate": round(wrong_promotions / total, 4),
                "bulk_approved": bulk["handled_count"],
                "bulk_skipped": bulk["skipped_count"],
                "review_queue_before": backlog["review_queue"],
                "auto_promoted_candidates": int(conn.execute(
                    "SELECT COUNT(*) FROM knowledge_candidates"
                    " WHERE tier = 'A' AND status IN ('promoted', 'approved')"
                ).fetchone()[0]),
                "duplicate_merged": sum(
                    1 for row in rows.values() if row["status"] == "merged"),
                "expired": expired["expired"],
                "queue_after": final["review_queue"],
                "active_atoms": int(active_atoms),
                "audit_events": int(events),
                "rows": rows,
            }
        finally:
            conn.close()


def _write_report(path: Path, result: dict) -> None:
    lines = [
        "# 候选治理机制评测（Task 51）",
        "",
        f"- 候选总数：{result['candidates']}；等级分布：{result['tiers']}",
        f"- 治理判定准确率：**{result['governance_accuracy']}**",
        f"- 误晋升率（应审核/应拒绝却进入正式知识）：**{result['error_promotion_rate']}**",
        f"- 批量通过：{result['bulk_approved']}；需逐条审核：{result['bulk_skipped']}",
        f"- 审核队列（批量前）：{result['review_queue_before']}；"
        f"过期标记：{result['expired']}；处理后队列：{result['queue_after']}",
        f"- 重复合并：{result['duplicate_merged']}；审计事件：{result['audit_events']}",
        f"- 正式知识原子（active）：{result['active_atoms']}",
        "",
        "## 说明",
        "",
        "- 这是治理规则在合成语料上的机制验证，不是模型质量评测；",
        "- B 级允许批量通过，C 级必须逐条审核；误晋升率按最终状态统计；",
        "- 过期只标记 expired，候选记录与审计事件保留，",
        "  因此不能用“清空队列”伪造治理完成率；",
        "- 真实用户语料上的审核成本取决于候选分布，本轮未做人工计时。",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="候选治理机制评测")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run()
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _write_report(Path(args.report), result)
    print(json.dumps({key: value for key, value in result.items() if key != "rows"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
