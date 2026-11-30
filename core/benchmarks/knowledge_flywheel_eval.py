"""F0–F5 知识飞轮机制实验（v0.6 Task 39，可复现部分）。

当前没有可用于“真实项目连续任务”的人工标注，因此这里先用受控小语料验证
飞轮机制本身，不把结果外推为真实用户收益：

- F0：每个任务独立检索，不沉淀知识；
- F1：只缓存完全相同的查询；
- F2：确定性知识沉淀，后续不同任务复用；
- F3–F5：需要本地/外部模型或 Agent，标记 untested。

另外验证文件变化后：旧值失效、新值可见、无来源知识不残留。

用法：
    cd core
    python -m benchmarks.knowledge_flywheel_eval `
      --json D:/tmp/v06/flywheel.json --report docs/benchmarks/knowledge_flywheel_v0_6.md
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

from shiyuan import (db, indexer, knowledge_atoms, knowledge_pack, scanner,  # noqa: E402
                     store)

TASKS = [
    {"id": "T1", "query": "计划采集多少个样本", "facts": ["130"]},
    {"id": "T2", "query": "实际采集多少个样本", "facts": ["70"]},
    {"id": "T3", "query": "质控后保留多少个样本", "facts": ["65"]},
    {"id": "T4", "query": "样本来自哪些地点", "facts": ["海南", "广东"]},
    {"id": "T5", "query": "使用什么组装软件", "facts": ["Hifiasm"]},
    {"id": "T6", "query": "不同阶段样本数量是否一致", "facts": ["130", "70", "65"]},
]

FILES = {
    "研究计划.md": "本研究的计划采集 130 个样本。\n",
    "采样记录.md": "本次实际采集 70 个样本，样本来自海南与广东。\n",
    "质控报告.md": "质量控制后保留 65 个样本。\n",
    "方法.md": "组装使用 Hifiasm 软件，参数为默认设置。\n",
}


def _compact(text: str) -> str:
    return "".join((text or "").split()).lower()


def _seed(root: Path) -> sqlite3.Connection:
    conn = db.connect(root / "flywheel.db")
    db.init_db(conn)
    corpus = root / "语料"
    corpus.mkdir()
    for name, text in FILES.items():
        (corpus / name).write_text(text, encoding="utf-8")
    source = store.add_source(conn, corpus)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return conn


def _pack_blob(pack: dict) -> str:
    parts: list[str] = []
    for fact in pack.get("facts") or []:
        parts.append(fact.get("statement") or "")
        if fact.get("value") is not None:
            parts.append(str(fact["value"]))
    for item in pack.get("source_statements") or []:
        parts.append(item.get("quote") or "")
    for item in pack.get("evidence") or []:
        parts.append(item.get("snippet") or "")
    return _compact("\n".join(parts))


def _evaluate(conn: sqlite3.Connection, task: dict) -> dict:
    started = time.perf_counter()
    pack = knowledge_pack.build(conn, task["query"], limit=8, max_chars=6000,
                                level=1)
    latency = (time.perf_counter() - started) * 1000
    blob = _pack_blob(pack)
    covered = [fact for fact in task["facts"] if _compact(fact) in blob]
    atom_ids = [fact["atom_id"] for fact in pack.get("facts") or []]
    evidence_ids = [item.get("chunk_id") for item in pack.get("evidence") or []]
    return {
        "task": task["id"],
        "query": task["query"],
        "required_facts": task["facts"],
        "covered_facts": covered,
        "fact_coverage": round(len(covered) / len(task["facts"]), 4),
        "success": len(covered) == len(task["facts"]),
        "latency_ms": round(latency, 1),
        "atom_ids": atom_ids,
        "evidence_ids": evidence_ids,
    }


def _purge_all(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM knowledge_atom_evidence")
    conn.execute("DELETE FROM knowledge_atoms")
    conn.execute("DELETE FROM knowledge_atom_assets")
    conn.commit()


def _rebuild_atoms(conn: sqlite3.Connection) -> None:
    for row in conn.execute(
            "SELECT asset_id FROM content_versions WHERE is_current = 1").fetchall():
        knowledge_atoms.extract_asset(conn, row["asset_id"])
    conn.commit()


def _run_mode(conn: sqlite3.Connection, mode: str) -> dict:
    rows: list[dict] = []
    cache: dict[str, dict] = {}
    seen_atoms: set[str] = set()
    seen_evidence: set[str] = set()
    for task in TASKS:
        if mode == "F0":
            _purge_all(conn)
            _rebuild_atoms(conn)
            # 不沉淀：每题都视为第一次看到知识，不能把稳定哈希 ID 算作复用。
            seen_atoms.clear()
            seen_evidence.clear()
        elif mode == "F1":
            if task["query"] in cache:
                row = dict(cache[task["query"]])
                row["latency_ms"] = 0.0
                rows.append(row)
                continue
        row = _evaluate(conn, task)
        row["reused_atoms"] = len(set(row["atom_ids"]) & seen_atoms)
        row["reused_evidence"] = len(set(filter(None, row["evidence_ids"]))
                                     & seen_evidence)
        seen_atoms.update(row["atom_ids"])
        seen_evidence.update(filter(None, row["evidence_ids"]))
        cache[task["query"]] = row
        rows.append(row)
    return {
        "tasks": rows,
        "success_rate": round(sum(1 for row in rows if row["success"]) / len(rows), 4),
        "mean_fact_coverage": round(
            statistics.fmean(row["fact_coverage"] for row in rows), 4),
        "reused_atoms": sum(row["reused_atoms"] for row in rows),
        "reused_evidence": sum(row["reused_evidence"] for row in rows),
        "p50_latency_ms": round(statistics.median(
            row["latency_ms"] for row in rows), 1),
        "p95_latency_ms": round(sorted(row["latency_ms"] for row in rows)[-1], 1),
    }


def _file_change_experiment(conn: sqlite3.Connection, root: Path) -> dict:
    before = conn.execute(
        "SELECT value_json FROM knowledge_atoms WHERE knowledge_type='measurement'"
        " AND statement LIKE '%实际采集%'").fetchall()
    path = root / "语料" / "采样记录.md"
    path.write_text("本次实际采集 80 个样本，样本来自海南与广东。\n", encoding="utf-8")
    source_id = store.list_sources(conn)[0]["source_id"]
    scanner.scan_source(conn, source_id)
    indexer.index_pending(conn, source_id)
    values = [row["value_json"] for row in conn.execute(
        "SELECT value_json FROM knowledge_atoms WHERE knowledge_type='measurement'"
        " AND statement LIKE '%实际采集%'").fetchall()]
    old_gone = not any("70" in (value or "") for value in values)
    new_visible = any("80" in (value or "") for value in values)
    # 删除来源后，知识应变成 unsupported 或被清除，而不是继续作为 active 返回。
    store.remove_source(conn, source_id)
    remaining = conn.execute(
        "SELECT COUNT(*) FROM knowledge_atom_evidence WHERE asset_id IN"
        " (SELECT asset_id FROM assets)").fetchone()[0]
    return {
        "before_atoms": len(before),
        "after_values": values,
        "old_value_removed": old_gone,
        "new_value_visible": new_visible,
        "evidence_after_source_removed": remaining,
        "statement": "来源删除后证据应被清理；本实验只验证证据不残留，未实现 unsupported 归档。",
    }


def run() -> dict:
    workdir = Path(tempfile.mkdtemp(prefix="shiyuan-flywheel-"))
    try:
        conn = _seed(workdir)
        _rebuild_atoms(conn)
        f0 = _run_mode(conn, "F0")
        f1 = _run_mode(conn, "F1")
        # F2 使用已沉淀知识，不重建。
        f2 = _run_mode(conn, "F2")
        change = _file_change_experiment(conn, workdir)
        conn.close()
        return {
            "modes": {
                "F0": f0, "F1": f1, "F2": f2,
                "F3": {"available": False, "reason": "未配置本地模型，untested"},
                "F4": {"available": False, "reason": "未配置外部模型，untested"},
                "F5": {"available": False, "reason": "未配置 Agent 回流，untested"},
            },
            "file_change": change,
            "corpus": "受控小语料（4 个文档，6 个连续任务），不是真实项目标注",
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _report(path: Path, result: dict) -> None:
    modes = result["modes"]
    lines = [
        "# 知识飞轮实验（F0 / F1 / F2）",
        "",
        "> 自动生成；受控小语料，验证机制而非真实用户收益。F3–F5 标记 untested。",
        "",
        "| 模式 | 任务成功 | 平均事实覆盖 | 复用原子 | 复用证据 | P50 / P95 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in ("F0", "F1", "F2"):
        data = modes[name]
        lines.append(
            f"| {name} | {data['success_rate']} | {data['mean_fact_coverage']} | "
            f"{data['reused_atoms']} | {data['reused_evidence']} | "
            f"{data['p50_latency_ms']} / {data['p95_latency_ms']} |")
    change = result["file_change"]
    lines.extend([
        "",
        "## 文件变化实验",
        "",
        f"- 修改前实际采集值：{change['before_atoms']} 条",
        f"- 修改后值：{change['after_values']}",
        f"- 旧值已移除：{change['old_value_removed']}",
        f"- 新值可见：{change['new_value_visible']}",
        f"- 删除来源后剩余证据：{change['evidence_after_source_removed']}",
        "",
        "## 说明",
        "",
        "- F0 每题清空知识并重建，模拟“不沉淀”；F1 只缓存完全相同查询；",
        "  F2 复用已沉淀原子知识。",
        "- 复用原子/证据按同一 atom_id/chunk_id 在后续任务再次出现统计。",
        "- 受控小语料无法证明真实项目中“减少重复阅读/降低成本”，",
        "  只能证明机制可运行、文件变化能失效旧值。",
        "- F3–F5、真实项目连续任务与 Token/成本指标仍需模型/Agent 或人工标注，",
        "  本轮不测、不声称已完成。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F0–F5 知识飞轮机制实验")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run()
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps({name: {key: result["modes"][name][key] for key in (
        "success_rate", "mean_fact_coverage", "reused_atoms",
        "reused_evidence", "p50_latency_ms", "p95_latency_ms")}
        for name in ("F0", "F1", "F2")}, ensure_ascii=False))
    print(json.dumps(result["file_change"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
