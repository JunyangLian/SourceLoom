"""派生索引状态：实体/主题索引是否落后于正文索引（Task 23）。

章节索引在解析时同步重建；实体与主题索引需要全量扫描，不能在每次增量解析时
自动重做。这里用 app_settings 记录脏标记，维护任务或构建脚本完成后清除。
"""

from __future__ import annotations

import sqlite3

ENTITY_KEY = "derived_entities_dirty"
TOPIC_KEY = "derived_topics_dirty"
ENTITY_BUILT_KEY = "derived_entities_built"
TOPIC_BUILT_KEY = "derived_topics_built"


def _set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value))


def _get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def mark_dirty(conn: sqlite3.Connection) -> None:
    """正文索引发生变化：实体与主题都需要重建。"""
    _set(conn, ENTITY_KEY, "1")
    _set(conn, TOPIC_KEY, "1")


def clear_entities(conn: sqlite3.Connection) -> None:
    _set(conn, ENTITY_KEY, "0")
    _set(conn, ENTITY_BUILT_KEY, "1")


def clear_topics(conn: sqlite3.Connection) -> None:
    _set(conn, TOPIC_KEY, "0")
    _set(conn, TOPIC_BUILT_KEY, "1")


def built(conn: sqlite3.Connection, kind: str) -> bool:
    """实体/主题是否至少成功构建过一次。"""
    key = ENTITY_BUILT_KEY if kind == "entities" else TOPIC_BUILT_KEY
    return _get(conn, key) == "1"


def status(conn: sqlite3.Connection) -> dict:
    return {
        "entities_stale": _get(conn, ENTITY_KEY) == "1",
        "topics_stale": _get(conn, TOPIC_KEY) == "1",
        "entities_built": _get(conn, ENTITY_BUILT_KEY) == "1",
        "topics_built": _get(conn, TOPIC_BUILT_KEY) == "1",
        "statement": "实体/主题索引落后于正文索引；可运行维护 organize 或对应构建脚本。",
    }
