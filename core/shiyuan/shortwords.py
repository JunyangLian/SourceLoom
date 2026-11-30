"""两字词倒排的共享分词：建库与查询必须使用同一套切分。"""

from __future__ import annotations

import re
import sqlite3
import time

CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
ASCII_SHORT = re.compile(r"[A-Za-z0-9_]{2,3}")

WATERMARK_KEY = "bigram_backfill_rowid"


def tokens(text: str) -> str:
    """把正文切成 CJK 2-gram 与 2–3 字符 ASCII 词；每块只保留唯一 token。"""
    values: set[str] = set()
    for run in CJK_RUN.findall(text or ""):
        for index in range(len(run) - 1):
            values.add(run[index:index + 2])
    for word in ASCII_SHORT.findall(text or ""):
        values.add(word.lower())
    return " ".join(sorted(values))


def backfill(conn: sqlite3.Connection, *, batch: int = 500,
             limit: int = 0, progress=None) -> int:
    """按 rowid 水位回填已有 chunk 的 bigram；可重复执行，升级后使用。"""
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (WATERMARK_KEY,)).fetchone()
    start = int(row[0]) if row and str(row[0]).isdigit() else 0
    done = 0
    started = time.perf_counter()
    while True:
        rows = conn.execute(
            "SELECT rowid, text FROM chunks WHERE rowid > ?"
            " ORDER BY rowid LIMIT ?", (start, batch)).fetchall()
        if not rows:
            break
        first, last = int(rows[0][0]), int(rows[-1][0])
        conn.execute(
            "DELETE FROM chunk_bigram WHERE rowid BETWEEN ? AND ?", (first, last))
        conn.executemany(
            "INSERT INTO chunk_bigram(rowid, tokens) VALUES (?, ?)",
            [(int(row[0]), tokens(row[1] or "")) for row in rows],
        )
        start = last
        conn.execute(
            "INSERT INTO app_settings(key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (WATERMARK_KEY, str(start)),
        )
        conn.commit()
        done += len(rows)
        if progress is not None:
            progress(done, time.perf_counter() - started)
        if limit and done >= limit:
            break
    return done


def covered(conn: sqlite3.Connection) -> bool:
    """判断 bigram 索引是否已覆盖当前全部 chunk（O(1)，不数行数）。

    水位只会由回填和 indexer 推进，两者写入 chunk 时都同步写了 bigram，
    因此「最大 chunk rowid ≤ 水位」等价于「没有未被索引的 chunk」。
    `SELECT COUNT(*) FROM chunk_bigram` 在 70 万行库上约 500 ms，
    不能放进每次短词查询的热路径。
    """
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (WATERMARK_KEY,)).fetchone()
    if row is None or not str(row[0]).isdigit():
        return False
    watermark = int(row[0])
    max_rowid = int(conn.execute("SELECT MAX(rowid) FROM chunks").fetchone()[0] or 0)
    if max_rowid <= watermark:
        return True
    # 水位之后新增的 chunk 通常由 indexer 同步写入 bigram，只检查这一段尾部，
    # 而不是统计整张倒排表的行数。
    missing = conn.execute(
        "SELECT COUNT(*) FROM chunks c WHERE c.rowid > ?"
        " AND NOT EXISTS (SELECT 1 FROM chunk_bigram WHERE rowid = c.rowid)",
        (watermark,)).fetchone()[0]
    return int(missing) == 0


def advance(conn: sqlite3.Connection, rowid: int) -> None:
    """indexer 写入 chunk + bigram 后推进水位；只增不减，避免并发写回退。"""
    conn.execute(
        "INSERT INTO app_settings(key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        " WHERE CAST(app_settings.value AS INTEGER) < CAST(excluded.value AS INTEGER)",
        (WATERMARK_KEY, str(int(rowid))))


def match_query(units: list[str]) -> str:
    """把查询短词拼成 FTS5 的 OR 匹配串；ASCII 统一小写，与建库一致。"""
    seen: list[str] = []
    for unit in units:
        value = unit.lower() if unit.isascii() else unit
        if value and value not in seen:
            seen.append(value)
    return " OR ".join('"' + unit.replace('"', '""') + '"' for unit in seen)
