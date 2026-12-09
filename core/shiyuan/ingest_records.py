"""收件箱「入库记录」：文件加入知识库后留存的结果台账。

成功/失败以解析结果为准：正文解析成功=入库成功，解析失败/未提取到文字=入库失败；
解析尚未结束时先记为处理中。记录在入库动作发生时快照当前版本，之后正文变化属于
新的入库事件，不会覆盖这条历史记录。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import store


def record(conn: sqlite3.Connection, location_id: str, library_id: str,
           library_name: str, *, name: str | None = None,
           source_path: str | None = None,
           status_override: str | None = None,
           message: str | None = None) -> str | None:
    """写入/刷新一条入库记录，返回 version_id。"""
    location = conn.execute(
        "SELECT location_id, asset_id, path FROM asset_locations WHERE location_id = ?",
        (location_id,),
    ).fetchone()
    if location is None:
        return None
    asset_id = location["asset_id"]
    version = conn.execute(
        "SELECT version_id FROM content_versions WHERE asset_id = ?"
        " ORDER BY is_current DESC, observed_at DESC LIMIT 1",
        (asset_id,),
    ).fetchone()
    version_id = version["version_id"] if version else None
    path = source_path or location["path"]
    display = name or Path(path).name
    existing = conn.execute(
        "SELECT record_id FROM ingest_records WHERE asset_id = ? AND library_id = ?"
        " AND COALESCE(version_id, '') = COALESCE(?, '')",
        (asset_id, library_id, version_id),
    ).fetchone()
    stamp = store.now_iso()
    if existing is not None:
        conn.execute(
            "UPDATE ingest_records SET name = ?, source_path = ?, status_override = ?,"
            " message = ?, created_at = ? WHERE record_id = ?",
            (display, path, status_override, message, stamp, existing["record_id"]),
        )
        return version_id
    conn.execute(
        "INSERT INTO ingest_records (record_id, asset_id, version_id, location_id,"
        " name, source_path, library_id, library_name, status_override, message, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (store.new_id("ing"), asset_id, version_id, location_id, display, path,
         library_id, library_name, status_override, message, stamp),
    )
    return version_id


def list_recent(conn: sqlite3.Connection, limit: int = 50) -> dict:
    """最近入库记录；状态按记录版本的解析产物实时计算。"""
    limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT r.record_id, r.asset_id, r.location_id, r.name, r.source_path,"
        " r.library_id, r.library_name, r.status_override, r.message AS override_message,"
        " r.created_at,"
        " a.state AS parse_state, a.message AS parse_message, a.char_count,"
        " j.status AS job_status, j.error AS job_error"
        " FROM ingest_records r"
        " LEFT JOIN parse_artifacts a ON a.artifact_id = ("
        "   SELECT artifact_id FROM parse_artifacts WHERE version_id = r.version_id"
        "   ORDER BY CASE state WHEN 'ok' THEN 0 ELSE 1 END, created_at DESC LIMIT 1)"
        " LEFT JOIN index_jobs j ON j.job_id = ("
        "   SELECT job_id FROM index_jobs WHERE version_id = r.version_id"
        "   AND status = 'failed' ORDER BY updated_at DESC LIMIT 1)"
        " ORDER BY r.created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    items = []
    for row in rows:
        if row["status_override"]:
            status, message = row["status_override"], row["override_message"]
        elif row["parse_state"] == "ok":
            status, message = "success", None
        elif row["parse_state"] in {"failed", "empty"} or row["job_status"] == "failed":
            status = "failed"
            message = row["parse_message"] or row["job_error"] or "未能识别出文字"
        else:
            status, message = "processing", None
        items.append({
            "record_id": row["record_id"],
            "asset_id": row["asset_id"],
            "location_id": row["location_id"],
            "name": row["name"],
            "path": row["source_path"],
            "library_id": row["library_id"],
            "library_name": row["library_name"],
            "status": status,
            "message": message,
            "chars": int(row["char_count"] or 0),
            "created_at": row["created_at"],
        })
    return {"items": items}
