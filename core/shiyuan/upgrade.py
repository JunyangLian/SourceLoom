"""升级后的派生索引补齐（Task 24）。

新版本只会 `CREATE TABLE IF NOT EXISTS`，旧库升级后新表是空的：
- `chunk_bigram`：短词倒排，缺省会退回 `instr`，查询明显变慢；
- `document_sections`：章节层级，缺省时章节工具不可用；
- `document_topics` / `doc_entities`：主题与实体索引，缺省时相关工具为空。

这里提供统一的“缺什么补什么”检查与执行入口。构建完成后清除脏标记；
整个过程可以重复运行。
"""

from __future__ import annotations

import sqlite3

from . import (derived, entities, knowledge_atoms, sections, shortwords,
               topics)


def _count(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def pending(conn: sqlite3.Connection) -> dict:
    """返回哪些派生索引还没建；空库全部为 False。

    实体/主题除了“从未构建”外，正文变化后的脏标记也算待处理。
    旧实现只看 built 标记，导致脏索引被 organize 无条件清掉却未重建。
    """
    chunks = _count(conn, "chunks")
    if not chunks:
        return {"bigram": False, "sections": False, "topics": False,
                "entities": False, "atoms": False, "chunks": 0}
    missing_sections = conn.execute(
        "SELECT 1 FROM content_versions v"
        " WHERE EXISTS (SELECT 1 FROM chunks c WHERE c.version_id = v.version_id)"
        " AND NOT EXISTS (SELECT 1 FROM document_sections s"
        "  WHERE s.version_id = v.version_id) LIMIT 1").fetchone() is not None
    status = derived.status(conn)
    return {
        "bigram": _count(conn, "chunk_bigram") < chunks,
        "sections": missing_sections,
        "topics": not status["topics_built"] or status["topics_stale"],
        "entities": not status["entities_built"] or status["entities_stale"],
        "atoms": knowledge_atoms.pending_count(conn) > 0,
        "chunks": chunks,
    }


def run(conn: sqlite3.Connection, *, progress=None) -> dict:
    """补齐缺失的派生索引；返回每个步骤的结果。"""
    todo = pending(conn)
    result: dict = {"pending": todo, "steps": {}}
    if todo["bigram"]:
        result["steps"]["bigram"] = shortwords.backfill(conn)
    if todo["sections"]:
        result["steps"]["sections"] = sections.rebuild_missing(conn)
    if todo["entities"]:
        result["steps"]["entities"] = entities.rebuild(conn)
        derived.clear_entities(conn)
    if todo["topics"]:
        result["steps"]["topics"] = topics.rebuild(conn)
        derived.clear_topics(conn)
    if todo["atoms"]:
        result["steps"]["atoms"] = knowledge_atoms.backfill(conn, limit=500)
    conn.commit()
    result["remaining"] = pending(conn)
    return result
