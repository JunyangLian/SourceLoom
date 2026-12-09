"""版本发现与确认：磁盘上的新版先进入候选，用户确认且解析成功后才切换。

设计要点：
- 同路径覆盖：`content_versions` 保留旧 confirmed 版本作为知识库当前版，
  新版本以 pending/preview 状态存在，不参与检索；
- 不同路径的相似文件：只生成候选，不自动入库；确认后再勾选并解析；
- 所有切换都以“解析成功”为前提，失败时旧版继续可用。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from . import families, store

ACTIVE_STATES = ("pending", "later", "confirming", "awaiting_parse", "failed")


def _side(conn: sqlite3.Connection, asset_id: str | None,
          version_id: str | None) -> dict:
    if not asset_id:
        return {}
    location = conn.execute(
        "SELECT location_id, path, rel_path, size, mtime_ns, selected"
        " FROM asset_locations WHERE asset_id = ?"
        " ORDER BY CASE availability WHEN 'AVAILABLE' THEN 0 ELSE 1 END, path LIMIT 1",
        (asset_id,),
    ).fetchone()
    version = conn.execute(
        "SELECT version_id, hash, size, observed_at, is_current, state"
        " FROM content_versions WHERE version_id = ?",
        (version_id,),
    ).fetchone() if version_id else None
    artifact = None
    if version is not None:
        artifact = conn.execute(
            "SELECT state, char_count, created_at FROM parse_artifacts"
            " WHERE version_id = ?"
            " ORDER BY CASE state WHEN 'ok' THEN 0 ELSE 1 END, created_at DESC LIMIT 1",
            (version["version_id"],),
        ).fetchone()
    path = location["path"] if location else ""
    return {
        "asset_id": asset_id,
        "location_id": location["location_id"] if location else None,
        "name": Path(path).name if path else None,
        "path": path or None,
        "date": version["observed_at"] if version else None,
        "size": int(version["size"] if version else (location["size"] if location else 0)),
        "version_id": version["version_id"] if version else None,
        "is_current": bool(version["is_current"]) if version else False,
        "version_state": version["state"] if version else None,
        "selected": bool(location["selected"]) if location else False,
        "parse_state": artifact["state"] if artifact else None,
        "chars": int(artifact["char_count"] or 0) if artifact else 0,
    }


def _candidate_rows(conn: sqlite3.Connection, candidate_id: str | None = None,
                    states: tuple[str, ...] | None = None,
                    limit: int = 100,
                    source_id: str | None = None,
                    kinds: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
    sql = ["SELECT * FROM version_candidates"]
    clauses: list[str] = []
    params: list = []
    if candidate_id:
        clauses.append("candidate_id = ?")
        params.append(candidate_id)
    if states:
        clauses.append("state IN (" + ",".join("?" for _ in states) + ")")
        params.extend(states)
    if source_id:
        clauses.append("source_id = ?")
        params.append(source_id)
    if kinds:
        clauses.append("kind IN (" + ",".join("?" for _ in kinds) + ")")
        params.extend(kinds)
    if clauses:
        sql.append("WHERE " + " AND ".join(clauses))
    sql.append("ORDER BY updated_at DESC LIMIT ?")
    params.append(max(1, min(limit, 500)))
    return conn.execute(" ".join(sql), params).fetchall()


def list_candidates(conn: sqlite3.Connection, *,
                    states: tuple[str, ...] | None = None,
                    limit: int = 100,
                    source_id: str | None = None,
                    kinds: tuple[str, ...] | None = None) -> dict:
    states = states or ACTIVE_STATES
    items = []
    for row in _candidate_rows(conn, states=states, limit=limit,
                               source_id=source_id, kinds=kinds):
        right = _side(conn, row["asset_id"], row["right_version_id"])
        left = _side(conn, row["base_asset_id"] or row["asset_id"],
                     row["left_version_id"])
        items.append({
            "candidate_id": row["candidate_id"],
            "source_id": row["source_id"],
            "kind": row["kind"],
            "state": row["state"],
            "resolution": row["resolution"],
            "similarity": row["similarity"],
            "reason": row["reason"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "left": left,
            "right": right,
            "latest_disk": right,
            "kb_current": left,
            "has_preview": bool(right.get("parse_state") == "ok"),
        })
    counts: dict[str, int] = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {"items": items, "counts": counts}


def _chunks(conn: sqlite3.Connection, version_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT chunk_id, text, page, ordinal FROM chunks"
        " WHERE version_id = ? ORDER BY ordinal", (version_id,),
    ).fetchall()


def version_text(conn: sqlite3.Connection, version_id: str,
                 max_chars: int = 200_000) -> str:
    result = ""
    for row in _chunks(conn, version_id):
        text = row["text"] or ""
        if not text:
            continue
        if not result:
            result = text
        else:
            for size in range(min(200, len(result), len(text)), 0, -1):
                if result.endswith(text[:size]):
                    result += text[size:]
                    break
            else:
                result += "\n" + text
        if len(result) >= max_chars:
            return result[:max_chars]
    return result


def diff_versions(conn: sqlite3.Connection, left_version_id: str,
                  right_version_id: str, limit: int = 80) -> dict:
    left_rows = [
        {"chunk_id": row["chunk_id"], "page": row["page"], "text": row["text"]}
        for row in _chunks(conn, left_version_id)
    ]
    right_rows = [
        {"chunk_id": row["chunk_id"], "page": row["page"], "text": row["text"]}
        for row in _chunks(conn, right_version_id)
    ]
    if not left_rows and not right_rows:
        return {"available": False, "reason": "两侧都还没有解析内容"}
    return diff_chunk_lists(left_rows, right_rows, limit)


def diff_chunk_lists(left_rows: list[dict], right_rows: list[dict],
                     limit: int = 80) -> dict:
    """对比两组正文块；调用方负责提供 chunk_id/page/text。"""
    if not left_rows and not right_rows:
        return {"available": False, "reason": "两侧都还没有解析内容"}

    def item(row: dict) -> dict:
        return {
            "chunk_id": row.get("chunk_id"),
            "page": row.get("page"),
            "text": (row.get("text") or "")[:600],
        }

    def normalized(row: dict) -> str:
        return families._normalize_text(row.get("text") or "").strip()

    left_map = {normalized(row): row for row in left_rows if normalized(row)}
    right_map = {normalized(row): row for row in right_rows if normalized(row)}
    shared_keys = set(left_map) & set(right_map)
    removed_keys = set(left_map) - shared_keys
    added_keys = set(right_map) - shared_keys

    modified = []
    left_ids = list(removed_keys)
    used_left: set[str] = set()
    for right_key in list(added_keys):
        best = None
        for left_key in left_ids:
            if left_key in used_left:
                continue
            overlap = families._text_overlap(left_key, right_key)
            if overlap < 0.55:
                continue
            if best is None or overlap > best[1]:
                best = (left_key, overlap)
        if best is not None:
            used_left.add(best[0])
            modified.append({
                "similarity": round(best[1], 3),
                "left": item(left_map[best[0]]),
                "right": item(right_map[right_key]),
            })
            removed_keys.discard(best[0])
            added_keys.discard(right_key)
    return {
        "available": True,
        "summary": {
            "left_chunks": len(left_rows),
            "right_chunks": len(right_rows),
            "shared": len(shared_keys),
            "removed": len(removed_keys),
            "added": len(added_keys),
            "modified": len(modified),
        },
        "shared": [item(left_map[key]) for key in list(shared_keys)[:limit]],
        "removed": [item(left_map[key]) for key in list(removed_keys)[:limit]],
        "added": [item(right_map[key]) for key in list(added_keys)[:limit]],
        "modified": modified[:limit],
        "truncated": {
            "shared": len(shared_keys) > limit,
            "removed": len(removed_keys) > limit,
            "added": len(added_keys) > limit,
            "modified": len(modified) > limit,
        },
    }


def candidate_detail(conn: sqlite3.Connection, candidate_id: str) -> dict:
    rows = _candidate_rows(conn, candidate_id=candidate_id, limit=1)
    if not rows:
        raise KeyError("版本候选不存在")
    row = rows[0]
    item = next((entry for entry in list_candidates(
        conn, states=ACTIVE_STATES + ("resolved",), limit=500)["items"]
        if entry["candidate_id"] == candidate_id), None)
    if item is None:
        raise KeyError("版本候选不存在")
    if row["kind"] == "origin_update":
        item["diff"] = {"available": False, "reason": "请在知识库的「文件更新」里查看差异"}
    elif row["left_version_id"] and row["right_version_id"]:
        item["diff"] = diff_versions(conn, row["left_version_id"],
                                     row["right_version_id"])
    else:
        item["diff"] = {"available": False, "reason": "缺少版本信息"}
    return item


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _name_tokens(path: str) -> set[str]:
    stem = Path(path).stem.lower()
    tokens = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", stem))
    drop = {"final", "draft", "copy", "new", "old", "version", "修订", "终稿", "初稿", "副本"}
    return {token for token in tokens if token not in drop and not token.isdigit()}


def discover_similar(conn: sqlite3.Connection, source_id: str,
                     limit: int = 200) -> int:
    """为未入库的新文件寻找疑似原版；只登记候选，不解析、不入库。"""
    source = conn.execute(
        "SELECT kind FROM sources WHERE source_id = ?", (source_id,)).fetchone()
    if source is not None and source["kind"] == "inbox":
        # 收件箱是用户主动拖入的副本；重复拖入不当作目录里的“疑似新版”打扰用户。
        return 0
    pending_files = conn.execute(
        "SELECT l.location_id, l.asset_id, l.path, l.size, l.ext,"
        " v.version_id, v.hash"
        " FROM asset_locations l"
        " JOIN sources s ON s.source_id = l.source_id"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.state = 'observed'"
        " WHERE l.source_id = ? AND s.selection_mode = 1"
        " AND l.selected = 0 AND l.availability = 'AVAILABLE'"
        " LIMIT ?",
        (source_id, limit),
    ).fetchall()
    created = 0
    for pending in pending_files:
        bases = conn.execute(
            "SELECT l.asset_id, l.path, l.size, v.version_id, v.hash"
            " FROM asset_locations l"
            " JOIN assets a ON a.asset_id = l.asset_id"
            " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
            " JOIN sources s ON s.source_id = l.source_id"
            " WHERE l.selected = 1 AND l.availability = 'AVAILABLE'"
            " AND s.state = 'active' AND a.superseded_by IS NULL"
            " AND l.asset_id != ? AND lower(l.ext) = ?"
            " ORDER BY CASE WHEN l.source_id = ? THEN 0 ELSE 1 END,"
            "  abs(l.size - ?) LIMIT 20",
            (pending["asset_id"], (pending["ext"] or "").lower(),
             source_id, pending["size"]),
        ).fetchall()
        best = None
        pending_name = _name_tokens(pending["path"])
        for base in bases:
            similarity = 0.0
            reason = ""
            if pending["hash"] == base["hash"]:
                similarity, reason = 1.0, "same_hash"
            else:
                base_name = _name_tokens(base["path"])
                normalized = families.normalize_name(Path(pending["path"]).name)
                base_normalized = families.normalize_name(Path(base["path"]).name)
                if normalized and normalized == base_normalized:
                    similarity, reason = 0.9, "same_name"
                else:
                    score = _jaccard(pending_name, base_name)
                    if score >= 0.55:
                        similarity, reason = 0.5 + 0.3 * score, "similar_name"
            if similarity <= 0 or (best is not None and similarity <= best[0]):
                continue
            best = (similarity, reason, base)
        if best is None:
            continue
        similarity, reason, base = best
        exists = conn.execute(
            "SELECT 1 FROM version_candidates WHERE source_id = ? AND kind = 'similar'"
            " AND asset_id = ? AND left_version_id = ?"
            " AND state IN ('pending', 'later', 'confirming', 'awaiting_parse', 'failed')",
            (source_id, pending["asset_id"], base["version_id"]),
        ).fetchone()
        if exists is not None:
            continue
        stamp = store.now_iso()
        conn.execute(
            "INSERT INTO version_candidates (candidate_id, source_id, kind,"
            " asset_id, base_asset_id, family_id, left_version_id, right_version_id,"
            " similarity, reason, state, created_at, updated_at)"
            " VALUES (?, ?, 'similar', ?, ?, NULL, ?, ?, ?, ?, 'pending', ?, ?)"
            " ON CONFLICT DO NOTHING",
            (store.new_id("vc"), source_id, pending["asset_id"], base["asset_id"],
             base["version_id"], pending["version_id"], similarity, reason,
             stamp, stamp),
        )
        created += 1
    return created


def _resolve(conn: sqlite3.Connection, right_version_id: str,
             success: bool, error: str | None = None) -> None:
    rows = conn.execute(
        "SELECT * FROM version_candidates WHERE right_version_id = ?"
        " AND state IN ('confirming', 'awaiting_parse')",
        (right_version_id,),
    ).fetchall()
    stamp = store.now_iso()
    for row in rows:
        if not success:
            conn.execute(
                "UPDATE version_candidates SET state = 'failed', error = ?, updated_at = ?"
                " WHERE candidate_id = ?",
                (error or "新版解析失败，原当前版继续可用", stamp, row["candidate_id"]),
            )
            continue
        if row["kind"] == "similar" and row["resolution"] != "independent":
            # 只有“设为当前版”才让旧资产退出检索；独立保留时两者并存。
            store.mark_superseded(conn, row["base_asset_id"], row["asset_id"])
        conn.execute(
            "UPDATE version_candidates SET state = 'resolved', error = NULL,"
            " updated_at = ? WHERE candidate_id = ?",
            (stamp, row["candidate_id"]),
        )


def on_version_indexed(conn: sqlite3.Connection, version_id: str, state: str,
                       stage: str = "l1") -> None:
    """解析回调：成功才激活新版；失败保留旧版。"""
    row = conn.execute(
        "SELECT version_id, asset_id, state FROM content_versions"
        " WHERE version_id = ?", (version_id,),
    ).fetchone()
    if row is None:
        return
    version_state = row["state"]
    if state == "ok":
        if version_state == "confirming":
            store.activate_version(conn, version_id)
            _resolve(conn, version_id, True)
        elif version_state in ("pending", "preview"):
            conn.execute(
                "UPDATE content_versions SET state = 'preview_ready' WHERE version_id = ?",
                (version_id,),
            )
        return
    if state in ("failed", "locked", "skipped"):
        if version_state in ("confirming", "pending", "preview"):
            conn.execute(
                "UPDATE content_versions SET state = 'failed' WHERE version_id = ?",
                (version_id,),
            )
            _resolve(conn, version_id, False)
        return
    if state == "empty" and stage == "l1":
        # 扫描件可能由后续 OCR 补出文本；先保留确认状态，等 L2 结果。
        return
    if state == "empty" and version_state == "confirming":
        conn.execute(
            "UPDATE content_versions SET state = 'failed' WHERE version_id = ?",
            (version_id,),
        )
        _resolve(conn, version_id, False, "未提取到可用文本")
    elif state == "empty" and version_state in ("pending", "preview"):
        conn.execute(
            "UPDATE content_versions SET state = 'failed' WHERE version_id = ?",
            (version_id,),
        )
        _resolve(conn, version_id, False, "未提取到可用文本")


def act(conn: sqlite3.Connection, candidate_id: str, action: str, *,
        trigger: bool = True) -> dict:
    """用户确认动作：current / independent / later。"""
    if action not in {"current", "independent", "later"}:
        raise ValueError("未知的处理方式")
    row = conn.execute(
        "SELECT * FROM version_candidates WHERE candidate_id = ?", (candidate_id,)
    ).fetchone()
    if row is None:
        raise KeyError("版本候选不存在")
    if row["kind"] == "origin_update":
        raise ValueError("请在知识库的「文件更新」里处理来源更新")
    if row["state"] == "resolved":
        return {"candidate_id": candidate_id, "state": "resolved",
                "resolution": row["resolution"]}
    stamp = store.now_iso()
    if action == "later":
        conn.execute(
            "UPDATE version_candidates SET state = 'later', updated_at = ?"
            " WHERE candidate_id = ?", (stamp, candidate_id),
        )
        conn.commit()
        return {"candidate_id": candidate_id, "state": "later"}

    artifact = conn.execute(
        "SELECT state FROM parse_artifacts WHERE version_id = ?"
        " ORDER BY created_at DESC LIMIT 1", (row["right_version_id"],),
    ).fetchone() if row["right_version_id"] else None
    version = conn.execute(
        "SELECT state FROM content_versions WHERE version_id = ?",
        (row["right_version_id"],),
    ).fetchone() if row["right_version_id"] else None

    if row["kind"] == "overwrite":
        if artifact is not None and artifact["state"] == "ok":
            store.activate_version(conn, row["right_version_id"])
            conn.execute(
                "UPDATE version_candidates SET state = 'resolved', resolution = ?,"
                " error = NULL, updated_at = ? WHERE candidate_id = ?",
                (action, stamp, candidate_id),
            )
            conn.commit()
            return {"candidate_id": candidate_id, "state": "resolved",
                    "resolution": action, "needs_parse": False}
        if (version is not None and version["state"] == "failed") or (
                artifact is not None and artifact["state"] in {"failed", "empty"}):
            conn.commit()
            return {"candidate_id": candidate_id, "state": "failed",
                    "message": "新版解析失败，原当前版继续可用", "needs_parse": False}
        conn.execute(
            "UPDATE content_versions SET state = 'confirming' WHERE version_id = ?",
            (row["right_version_id"],),
        )
        conn.execute(
            "UPDATE version_candidates SET state = 'confirming', resolution = ?,"
            " error = NULL, updated_at = ? WHERE candidate_id = ?",
            (action, stamp, candidate_id),
        )
        conn.commit()
    else:
        locations = [item["location_id"] for item in conn.execute(
            "SELECT location_id FROM asset_locations WHERE asset_id = ?",
            (row["asset_id"],),
        )]
        store.set_locations_selected(conn, locations, True)
        conn.execute(
            "UPDATE version_candidates SET state = 'awaiting_parse', resolution = ?,"
            " error = NULL, updated_at = ? WHERE candidate_id = ?",
            (action, stamp, candidate_id),
        )
        conn.commit()
    # 触发后台解析；成功后 on_version_indexed 才会真正切换。
    if trigger:
        try:
            from . import scanner
            scanner.scan_in_background(row["source_id"], force_parse=True)
        except Exception:  # noqa: BLE001
            pass
    return {"candidate_id": candidate_id,
            "state": "confirming" if row["kind"] == "overwrite" else "awaiting_parse",
            "resolution": action, "needs_parse": True}


def history(conn: sqlite3.Connection, asset_id: str) -> dict:
    asset = conn.execute("SELECT asset_id, superseded_by FROM assets WHERE asset_id = ?",
                         (asset_id,)).fetchone()
    if asset is None:
        raise KeyError("资产不存在")
    location = conn.execute(
        "SELECT path, rel_path, selected FROM asset_locations WHERE asset_id = ?"
        " ORDER BY CASE availability WHEN 'AVAILABLE' THEN 0 ELSE 1 END, path LIMIT 1",
        (asset_id,),
    ).fetchone()
    items = []
    for row in conn.execute(
        "SELECT version_id, hash, size, observed_at, is_current, state"
        " FROM content_versions WHERE asset_id = ? ORDER BY observed_at DESC",
        (asset_id,),
    ):
        artifact = conn.execute(
            "SELECT state, char_count FROM parse_artifacts WHERE version_id = ?"
            " ORDER BY CASE state WHEN 'ok' THEN 0 ELSE 1 END, created_at DESC LIMIT 1",
            (row["version_id"],),
        ).fetchone()
        items.append({
            "version_id": row["version_id"],
            "date": row["observed_at"],
            "size": int(row["size"] or 0),
            "is_current": bool(row["is_current"]),
            "state": row["state"],
            "parse_state": artifact["state"] if artifact else None,
            "chars": int(artifact["char_count"] or 0) if artifact else 0,
        })
    return {
        "asset_id": asset_id,
        "superseded_by": asset["superseded_by"],
        "path": location["path"] if location else None,
        "selected": bool(location["selected"]) if location else False,
        "versions": items,
    }
