"""来源文件跟踪：记录复制入库文件的原始路径，检测源文件更新并生成待处理版本。

设计要点：
- 只有“复制入库”的文件（收件箱收集 / 直接放入知识库）才有来源记录；
  文件夹数据源原地监控，origin 就是 location.path 本身，不写这里。
- 轮询只读用户磁盘，确认前不改库内副本；点开差异时才按需解析源文件。
- 待处理更新复用 version_candidates（kind='origin_update'），占位版本用
  state='origin_pending'，不会被后台解析队列选中。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
from pathlib import Path

from . import config, scanner, store


class BusyError(RuntimeError):
    """知识库正在同步/解析，稍后再试。"""


# 差异解析缓存：同一来源文件的同一版本只解析一次（最多保留 3 条）。
_DIFF_CACHE: dict[tuple, dict] = {}
_DIFF_LOCK = threading.Lock()


def _now() -> str:
    return store.now_iso()


def _inside_app_home(path: Path) -> bool:
    try:
        home = config.app_home().resolve()
        target = path.resolve()
    except OSError:
        return False
    return target == home or home in target.parents


def record(conn, *, library_id: str, location_id: str | None, asset_id: str,
           origin_path: str, native_file_id: str | None = None,
           size: int = 0, mtime_ns: int = 0,
           content_hash: str | None = None) -> str:
    """写入/更新一个来源绑定；同一库内同一来源路径只保留一条。"""
    target = Path(origin_path)
    directory = str(target.parent)
    name = target.name
    stamp = _now()
    existing = conn.execute(
        "SELECT origin_id FROM source_origins"
        " WHERE library_id = ? AND lower(origin_path) = lower(?)",
        (library_id, str(target)),
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE source_origins SET location_id = ?, asset_id = ?, origin_path = ?,"
            " origin_dir = ?, origin_name = ?, native_file_id = ?, size = ?,"
            " mtime_ns = ?, content_hash = ?, state = 'active', baseline_at = ?,"
            " last_checked_at = ?, last_error = NULL WHERE origin_id = ?",
            (location_id, asset_id, str(target), directory, name, native_file_id,
             int(size), int(mtime_ns), content_hash, stamp, stamp, existing["origin_id"]),
        )
        return existing["origin_id"]
    origin_id = store.new_id("org")
    conn.execute(
        "INSERT INTO source_origins (origin_id, library_id, location_id, asset_id,"
        " origin_path, origin_dir, origin_name, native_file_id, size, mtime_ns,"
        " content_hash, state, baseline_at, last_checked_at, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
        (origin_id, library_id, location_id, asset_id, str(target), directory, name,
         native_file_id, int(size), int(mtime_ns), content_hash, stamp, stamp, stamp),
    )
    return origin_id


def record_for_location(conn, library_id: str, location_id: str,
                        origin_path: str) -> str | None:
    """在复制入库后调用：把用户磁盘上的原始文件登记为来源。"""
    source = Path(origin_path)
    if _inside_app_home(source):
        return None
    location = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE location_id = ?", (location_id,)
    ).fetchone()
    if location is None:
        return None
    try:
        st = os.stat(source, follow_symlinks=False)
        digest = scanner._hash_file(source, st.st_size, st.st_mtime_ns)
    except OSError:
        return None
    return record(
        conn, library_id=library_id, location_id=location_id,
        asset_id=location["asset_id"], origin_path=str(source.resolve()),
        native_file_id=scanner._native_id(st), size=st.st_size,
        mtime_ns=st.st_mtime_ns, content_hash=digest,
    )


def rebind_location(conn, location_id: str, library_id: str) -> int:
    """收件箱文件移入知识库时只换绑定，来源路径保持不变。"""
    cursor = conn.execute(
        "UPDATE source_origins SET library_id = ? WHERE location_id = ?",
        (library_id, location_id),
    )
    return cursor.rowcount


def forget_location(conn, location_id: str) -> int:
    cursor = conn.execute(
        "DELETE FROM source_origins WHERE location_id = ?", (location_id,))
    return cursor.rowcount


def forget_library(conn, library_id: str) -> int:
    cursor = conn.execute(
        "DELETE FROM source_origins WHERE library_id = ?", (library_id,))
    return cursor.rowcount


def _recover_renamed(conn, origin) -> bool:
    """源路径不存在时，按文件 ID 在同目录找回改名后的文件。"""
    native = origin["native_file_id"]
    directory = Path(origin["origin_dir"])
    if not native or not directory.is_dir():
        return False
    found: Path | None = None
    try:
        for count, entry in enumerate(os.scandir(directory)):
            if count > 20000:
                break
            try:
                if not entry.is_file():
                    continue
                st = os.stat(entry.path, follow_symlinks=False)
            except OSError:
                continue
            if scanner._native_id(st) == native:
                found = Path(entry.path)
                break
    except OSError:
        return False
    if found is None:
        return False
    conn.execute(
        "UPDATE source_origins SET origin_path = ?, origin_dir = ?, origin_name = ?,"
        " state = 'renamed', last_checked_at = ?, last_error = NULL WHERE origin_id = ?",
        (str(found), str(found.parent), found.name, _now(), origin["origin_id"]),
    )
    return True


def _refresh_baseline(conn, origin_id: str, path: str, *, state: str = "active") -> None:
    """把来源基线推进到文件当前状态；读不到时只记录状态，不清库内副本。"""
    stamp = _now()
    try:
        st = os.stat(path, follow_symlinks=False)
        digest = scanner._hash_file(Path(path), st.st_size, st.st_mtime_ns)
    except OSError as exc:
        conn.execute(
            "UPDATE source_origins SET state = 'missing', last_checked_at = ?,"
            " last_error = ? WHERE origin_id = ?",
            (stamp, str(exc)[:200], origin_id),
        )
        return
    conn.execute(
        "UPDATE source_origins SET size = ?, mtime_ns = ?, content_hash = ?,"
        " state = ?, baseline_at = ?, last_checked_at = ?, last_error = NULL"
        " WHERE origin_id = ?",
        (st.st_size, st.st_mtime_ns, digest, state, stamp, stamp, origin_id),
    )


def _current_version_id(conn, asset_id: str) -> str | None:
    row = conn.execute(
        "SELECT version_id FROM content_versions WHERE asset_id = ? AND is_current = 1"
        " ORDER BY observed_at DESC LIMIT 1", (asset_id,),
    ).fetchone()
    return row["version_id"] if row else None


def _placeholder_hash(st: os.stat_result) -> str:
    return f"origin:size={st.st_size};mtime_ns={st.st_mtime_ns}"


def _ensure_candidate(conn, origin, st: os.stat_result) -> str | None:
    """为一次来源变化创建/刷新待处理版本与候选。"""
    asset_id = origin["asset_id"]
    current = _current_version_id(conn, asset_id)
    if current is None:
        return None
    stamp = _now()
    with conn:
        existing = conn.execute(
            "SELECT candidate_id, right_version_id, state FROM version_candidates"
            " WHERE source_id = ? AND kind = 'origin_update' AND asset_id = ?"
            " AND state IN ('pending', 'confirming', 'failed')"
            " ORDER BY updated_at DESC LIMIT 1 FOR UPDATE",
            (origin["library_id"], asset_id),
        ).fetchone()
        if existing is not None:
            if existing["state"] == "confirming":
                return None
            right = existing["right_version_id"]
            if right:
                conn.execute(
                    "UPDATE content_versions SET hash = ?, size = ?, mtime_ns = ?"
                    " WHERE version_id = ? AND state = 'origin_pending'",
                    (_placeholder_hash(st), st.st_size, st.st_mtime_ns, right),
                )
            conn.execute(
                "UPDATE version_candidates SET state = 'pending', error = NULL,"
                " updated_at = ? WHERE candidate_id = ?",
                (stamp, existing["candidate_id"]),
            )
            conn.execute(
                "UPDATE source_origins SET last_change_at = ?, last_checked_at = ?,"
                " last_error = NULL WHERE origin_id = ?",
                (stamp, stamp, origin["origin_id"]),
            )
            return existing["candidate_id"]
        # 清理历史占位版本，避免同一资产堆积多个 origin_pending。
        conn.execute(
            "DELETE FROM content_versions WHERE asset_id = ? AND is_current = 0"
            " AND state = 'origin_pending'", (asset_id,),
        )
        version_id = store.new_id("ver")
        conn.execute(
            "INSERT INTO content_versions (version_id, asset_id, hash, size, mtime_ns,"
            " observed_at, is_current, state) VALUES (?, ?, ?, ?, ?, ?, 0, 'origin_pending')",
            (version_id, asset_id, _placeholder_hash(st), st.st_size,
             st.st_mtime_ns, stamp),
        )
        candidate_id = store.new_id("vc")
        conn.execute(
            "INSERT INTO version_candidates (candidate_id, source_id, kind, asset_id,"
            " base_asset_id, family_id, left_version_id, right_version_id, similarity,"
            " reason, state, created_at, updated_at)"
            " VALUES (?, ?, 'origin_update', ?, ?, NULL, ?, ?, 1.0, 'origin_changed',"
            " 'pending', ?, ?)",
            (candidate_id, origin["library_id"], asset_id, asset_id, current,
             version_id, stamp, stamp),
        )
        conn.execute(
            "UPDATE source_origins SET last_change_at = ?, last_checked_at = ?,"
            " last_error = NULL WHERE origin_id = ?",
            (stamp, stamp, origin["origin_id"]),
        )
    return candidate_id


def detect_origin(conn, origin) -> str:
    """检查一条来源记录：unchanged/renamed/changed/missing/unreadable/skipped。"""
    if origin["state"] == "detached":
        return "skipped"
    path = Path(origin["origin_path"])
    stamp = _now()
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        if _recover_renamed(conn, origin):
            conn.commit()
            return "renamed"
        conn.execute(
            "UPDATE source_origins SET state = 'missing', last_checked_at = ?,"
            " last_error = '来源文件不存在' WHERE origin_id = ?",
            (stamp, origin["origin_id"]),
        )
        conn.commit()
        return "missing"
    except OSError as exc:
        conn.execute(
            "UPDATE source_origins SET state = 'unreadable', last_checked_at = ?,"
            " last_error = ? WHERE origin_id = ?",
            (stamp, str(exc)[:200], origin["origin_id"]),
        )
        conn.commit()
        return "unreadable"

    if int(origin["size"]) == st.st_size and int(origin["mtime_ns"]) == st.st_mtime_ns:
        conn.execute(
            "UPDATE source_origins SET state = 'active', last_checked_at = ?,"
            " last_error = NULL WHERE origin_id = ?",
            (stamp, origin["origin_id"]),
        )
        conn.commit()
        return "unchanged"

    # 只是 touch 或元数据抖动：小文件做一次哈希，内容没变就不打扰用户。
    if st.st_size <= scanner.MAX_HASH_BYTES and origin["content_hash"]:
        try:
            digest = scanner._hash_file(path, st.st_size, st.st_mtime_ns)
        except OSError:
            digest = None
        if digest is not None and digest == origin["content_hash"]:
            _refresh_baseline(conn, origin["origin_id"], str(path))
            conn.commit()
            return "unchanged"

    candidate_id = _ensure_candidate(conn, origin, st)
    return "changed" if candidate_id else "unchanged"


def poll_once(conn, *, limit: int = 200, library_id: str | None = None) -> dict:
    """检查一批来源记录；返回计数，单轮最多建 50 个候选。"""
    clauses = ["o.state IN ('active', 'renamed', 'missing', 'unreadable')",
               "s.state = 'active'"]
    params: list = []
    if library_id:
        clauses.append("o.library_id = ?")
        params.append(library_id)
    rows = conn.execute(
        "SELECT o.* FROM source_origins o"
        " JOIN sources s ON s.source_id = o.library_id"
        " WHERE " + " AND ".join(clauses)
        + " ORDER BY COALESCE(o.last_checked_at, '') ASC LIMIT ?",
        [*params, max(1, min(limit, 1000))],
    ).fetchall()
    counters = {"checked": 0, "changed": 0, "created": 0, "missing": 0,
                "renamed": 0, "unreadable": 0}
    created = 0
    for row in rows:
        counters["checked"] += 1
        result = detect_origin(conn, row)
        if result == "changed":
            counters["changed"] += 1
            if created < 50:
                created += 1
                counters["created"] += 1
        elif result in counters:
            counters[result] += 1
    return counters


def check_library(conn, library_id: str, limit: int = 200) -> dict:
    return poll_once(conn, limit=limit, library_id=library_id)


def update_count(conn, library_id: str) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM version_candidates WHERE source_id = ?"
        " AND kind = 'origin_update' AND state IN ('pending', 'confirming', 'failed')",
        (library_id,),
    ).fetchone()[0])


def _origin_for_asset(conn, library_id: str, asset_id: str):
    return conn.execute(
        "SELECT * FROM source_origins WHERE library_id = ? AND asset_id = ? LIMIT 1",
        (library_id, asset_id),
    ).fetchone()


def _fmt_ts(ns: int | None) -> str | None:
    if not ns:
        return None
    from datetime import datetime
    return datetime.fromtimestamp(int(ns) / 1e9).astimezone().isoformat(
        timespec="seconds")


def _item(conn, candidate) -> dict:
    from . import versioning
    origin = _origin_for_asset(conn, candidate["source_id"], candidate["asset_id"])
    left = versioning._side(conn, candidate["base_asset_id"] or candidate["asset_id"],
                            candidate["left_version_id"])
    right = versioning._side(conn, candidate["asset_id"], candidate["right_version_id"])
    origin_info = None
    if origin is not None:
        origin_info = {
            "origin_id": origin["origin_id"],
            "path": origin["origin_path"],
            "name": origin["origin_name"],
            "state": origin["state"],
            "baseline": {"size": int(origin["size"] or 0),
                         "mtime": _fmt_ts(origin["mtime_ns"])},
            "last_checked_at": origin["last_checked_at"],
            "last_change_at": origin["last_change_at"],
            "last_error": origin["last_error"],
        }
    return {
        "candidate_id": candidate["candidate_id"],
        "kind": candidate["kind"],
        "state": candidate["state"],
        "reason": candidate["reason"],
        "error": candidate["error"],
        "created_at": candidate["created_at"],
        "updated_at": candidate["updated_at"],
        "origin": origin_info,
        "left": left,
        "right": right,
        "has_diff": False,
    }


def _candidate(conn, library_id: str, candidate_id: str):
    row = conn.execute(
        "SELECT * FROM version_candidates WHERE candidate_id = ? AND source_id = ?"
        " AND kind = 'origin_update'", (candidate_id, library_id),
    ).fetchone()
    if row is None:
        raise KeyError("这条更新不存在")
    return row


def list_updates(conn, library_id: str, limit: int = 100) -> dict:
    rows = conn.execute(
        "SELECT * FROM version_candidates WHERE source_id = ? AND kind = 'origin_update'"
        " AND state IN ('pending', 'confirming', 'failed')"
        " ORDER BY updated_at DESC LIMIT ?",
        (library_id, max(1, min(limit, 300))),
    ).fetchall()
    items = [_item(conn, row) for row in rows]
    return {"items": items, "count": len(items)}


def update_detail(conn, library_id: str, candidate_id: str, *,
                  diff: bool = False) -> dict:
    item = _item(conn, _candidate(conn, library_id, candidate_id))
    if diff:
        item["diff"] = diff_origin(conn, candidate_id)
    return item


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class SourceChanged(ValueError):
    def __init__(self):
        super().__init__("来源文件已再次修改，请重新查看差异后确认。")


def _verify_snapshot(path: Path, expected: str | None) -> None:
    if expected and _fingerprint(path) != expected:
        raise SourceChanged()


def diff_origin(conn, candidate_id: str) -> dict:
    """只读解析来源文件并与当前版对比；不写 artifact/chunks，不改库内副本。"""
    from . import extractors, indexer, versioning
    row = conn.execute(
        "SELECT c.*, o.origin_path"
        " FROM version_candidates c"
        " JOIN source_origins o ON o.asset_id = c.asset_id AND o.library_id = c.source_id"
        " WHERE c.candidate_id = ? AND c.kind = 'origin_update'", (candidate_id,),
    ).fetchone()
    if row is None:
        raise KeyError("这条更新不存在")
    if not row["left_version_id"] or not row["origin_path"]:
        return {"available": False, "reason": "缺少可对比的版本"}
    target = Path(row["origin_path"])
    ext = target.suffix.lstrip(".").lower()
    try:
        fingerprint = _fingerprint(target)
    except OSError:
        return {"available": False, "reason": "来源文件不可访问"}
    key = (row["left_version_id"], fingerprint)
    with _DIFF_LOCK:
        cached = _DIFF_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        sections = extractors.extract(target, ext)
        _verify_snapshot(target, fingerprint)
        chunks = indexer.chunk_sections(sections)
        right = [{"chunk_id": None, "page": chunk.page, "ordinal": index,
                  "text": chunk.text}
                 for index, chunk in enumerate(chunks)]
        left = [{"chunk_id": item["chunk_id"], "page": item["page"],
                 "ordinal": item["ordinal"], "text": item["text"]}
                for item in versioning._chunks(conn, row["left_version_id"])]
        result = versioning.diff_chunk_lists(left, right)
        result["fingerprint"] = fingerprint
    except SourceChanged as exc:
        return {"available": False, "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 解析失败只影响差异展示
        return {"available": False, "reason": str(exc)[:200], "fingerprint": fingerprint}
    with _DIFF_LOCK:
        if len(_DIFF_CACHE) >= 3:
            _DIFF_CACHE.pop(next(iter(_DIFF_CACHE)))
        _DIFF_CACHE[key] = result
    return result


def _library_copy(conn, library_id: str, asset_id: str) -> tuple[str, Path] | None:
    row = conn.execute(
        "SELECT location_id, path FROM asset_locations WHERE source_id = ? AND asset_id = ?"
        " ORDER BY CASE availability WHEN 'AVAILABLE' THEN 0 ELSE 1 END, path LIMIT 1",
        (library_id, asset_id),
    ).fetchone()
    if row is None:
        return None
    return row["location_id"], Path(row["path"])


def _claim(conn, candidate_id: str, resolution: str) -> None:
    cursor = conn.execute(
        "UPDATE version_candidates SET state = 'confirming', resolution = ?,"
        " error = NULL, updated_at = ? WHERE candidate_id = ? AND kind = 'origin_update'"
        " AND state IN ('pending', 'failed')",
        (resolution, _now(), candidate_id),
    )
    if cursor.rowcount == 0:
        raise ValueError("这条更新已被处理")
    conn.commit()


def _drop_placeholder(conn, version_id: str | None) -> None:
    if not version_id:
        return
    conn.execute("DELETE FROM chunks WHERE version_id = ?", (version_id,))
    conn.execute("DELETE FROM parse_artifacts WHERE version_id = ?", (version_id,))
    conn.execute("DELETE FROM content_versions WHERE version_id = ? AND state = 'origin_pending'",
                 (version_id,))


def _clear_artifacts(conn, version_id: str | None) -> None:
    """保留占位版本行，只清掉之前的解析产物，便于重试。"""
    if not version_id:
        return
    conn.execute("DELETE FROM chunks WHERE version_id = ?", (version_id,))
    conn.execute("DELETE FROM parse_artifacts WHERE version_id = ?", (version_id,))


def adopt(conn, library_id: str, candidate_id: str, *,
              fingerprint: str | None = None) -> dict:
    """使用新版本：源文件替换库内副本，解析成功后切换当前版；旧版保留在历史。"""
    from . import indexer
    row = _candidate(conn, library_id, candidate_id)
    origin = _origin_for_asset(conn, library_id, row["asset_id"])
    if origin is None:
        raise ValueError("这条文件没有来源记录")
    copy = _library_copy(conn, library_id, row["asset_id"])
    if copy is None:
        raise ValueError("知识库里找不到这份文件")
    source = Path(origin["origin_path"])
    if not source.is_file():
        raise ValueError("来源文件不可访问")
    if not scanner.request_scan(library_id):
        raise BusyError("知识库正在解析，请稍后再试")
    location_id, copy_path = copy
    backup = copy_path.with_name(f".{copy_path.name}.origin-bak")
    try:
        tmp = copy_path.with_name(f".{copy_path.name}.origin-tmp")
        try:
            shutil.copy2(source, tmp)
            _verify_snapshot(tmp, fingerprint)
            _claim(conn, candidate_id, "adopt")
            _clear_artifacts(conn, row["right_version_id"])
            if copy_path.exists():
                os.replace(copy_path, backup)
            os.replace(tmp, copy_path)
            st = os.stat(copy_path)
            digest = scanner._hash_file(copy_path, st.st_size, st.st_mtime_ns)
        except ValueError:
            tmp.unlink(missing_ok=True)
            raise
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            if backup.exists() and not copy_path.exists():
                os.replace(backup, copy_path)
            conn.execute(
                "UPDATE version_candidates SET state = 'failed', error = ?,"
                " updated_at = ? WHERE candidate_id = ?",
                (f"替换库内副本失败：{exc}"[:300], _now(), candidate_id),
            )
            conn.commit()
            return {"candidate_id": candidate_id, "state": "failed",
                    "message": "无法替换库内副本，原版本继续可用"}
        conn.execute(
            "UPDATE content_versions SET hash = ?, size = ?, mtime_ns = ?,"
            " state = 'confirming' WHERE version_id = ?",
            (digest, st.st_size, st.st_mtime_ns, row["right_version_id"]),
        )
        conn.commit()
        ext = (copy_path.suffix or "").lstrip(".").lower()
        state = indexer.index_version(conn, {
            "version_id": row["right_version_id"],
            "asset_id": row["asset_id"],
            "path": str(copy_path),
            "ext": ext,
            "source_id": library_id,
        })
        if state == "ok":
            backup.unlink(missing_ok=True)
            _refresh_baseline(conn, origin["origin_id"], str(copy_path))
            conn.execute(
                "UPDATE version_candidates SET state = 'resolved', resolution = 'adopt',"
                " error = NULL, updated_at = ? WHERE candidate_id = ?",
                (_now(), candidate_id),
            )
            conn.commit()
            return {"candidate_id": candidate_id, "state": "resolved",
                    "resolution": "adopt", "needs_parse": False}
        # 解析失败：恢复旧副本，旧当前版继续可用。
        if backup.exists():
            os.replace(backup, copy_path)
        conn.execute(
            "UPDATE content_versions SET state = 'failed' WHERE version_id = ?",
            (row["right_version_id"],),
        )
        conn.execute(
            "UPDATE version_candidates SET state = 'failed', error = ?,"
            " updated_at = ? WHERE candidate_id = ?",
            ("新版本解析失败，原当前版继续可用", _now(), candidate_id),
        )
        conn.commit()
        return {"candidate_id": candidate_id, "state": "failed",
                "message": "新版本解析失败，原当前版继续可用"}
    finally:
        scanner.release_scan(library_id)


def keep_both(conn, library_id: str, candidate_id: str, *,
              fingerprint: str | None = None) -> dict:
    """两份都保留：新内容另存为「原名 (更新版)」，与旧版并存。"""
    from . import libraries
    row = _candidate(conn, library_id, candidate_id)
    origin = _origin_for_asset(conn, library_id, row["asset_id"])
    if origin is None:
        raise ValueError("这条文件没有来源记录")
    source = Path(origin["origin_path"])
    if not source.is_file():
        raise ValueError("来源文件不可访问")
    library = conn.execute(
        "SELECT root_uri FROM sources WHERE source_id = ?", (library_id,),
    ).fetchone()
    if library is None:
        raise KeyError("知识库不存在")
    if not scanner.request_scan(library_id):
        raise BusyError("知识库正在解析，请稍后再试")
    try:
        suffix = source.suffix
        name = f"{source.stem} (更新版){suffix}"
        target = libraries.unique_target(Path(library["root_uri"]), name)
        try:
            shutil.copy2(source, target)
            _verify_snapshot(target, fingerprint)
            _claim(conn, candidate_id, "independent_copy")
            scanner.sync_paths(conn, library_id, [str(target)])
        except ValueError:
            target.unlink(missing_ok=True)
            raise
        except OSError as exc:
            target.unlink(missing_ok=True)
            conn.execute(
                "UPDATE version_candidates SET state = 'failed', error = ?,"
                " updated_at = ? WHERE candidate_id = ?",
                (f"另存新版本失败：{exc}"[:300], _now(), candidate_id),
            )
            conn.commit()
            return {"candidate_id": candidate_id, "state": "failed",
                    "message": "另存新版本失败，原文件未受影响"}
        location = conn.execute(
            "SELECT location_id, asset_id FROM asset_locations"
            " WHERE source_id = ? AND path = ?", (library_id, str(target)),
        ).fetchone()
        if location is not None:
            store.set_locations_selected(conn, [location["location_id"]], True)
            conn.execute(
                "UPDATE source_origins SET location_id = ?, asset_id = ? WHERE origin_id = ?",
                (location["location_id"], location["asset_id"], origin["origin_id"]),
            )
        _drop_placeholder(conn, row["right_version_id"])
        conn.execute(
            "UPDATE version_candidates SET state = 'resolved',"
            " resolution = 'independent_copy', error = NULL, updated_at = ?"
            " WHERE candidate_id = ?", (_now(), candidate_id),
        )
        _refresh_baseline(conn, origin["origin_id"], str(target))
        conn.commit()
        scanner.scan_in_background(library_id, force_parse=True)
        return {"candidate_id": candidate_id, "state": "resolved",
                "resolution": "independent_copy", "needs_parse": True,
                "path": str(target)}
    finally:
        scanner.release_scan(library_id)


def dismiss(conn, library_id: str, candidate_id: str, *,
            fingerprint: str | None = None) -> dict:
    """保持旧版：只推进来源基线，库内文件与当前版完全不动。"""
    row = _candidate(conn, library_id, candidate_id)
    origin = _origin_for_asset(conn, library_id, row["asset_id"])
    if origin is not None and fingerprint:
        try:
            _verify_snapshot(Path(origin["origin_path"]), fingerprint)
        except OSError as exc:
            raise SourceChanged() from exc
    _claim(conn, candidate_id, "keep_old")
    _drop_placeholder(conn, row["right_version_id"])
    if origin is not None:
        _refresh_baseline(conn, origin["origin_id"], origin["origin_path"])
    conn.execute(
        "UPDATE version_candidates SET state = 'resolved', resolution = 'keep_old',"
        " error = NULL, updated_at = ? WHERE candidate_id = ?",
        (_now(), candidate_id),
    )
    conn.commit()
    return {"candidate_id": candidate_id, "state": "resolved",
            "resolution": "keep_old", "needs_parse": False}


class OriginMonitor:
    """后台来源轮询：启动后立即检查一次，之后按间隔执行。"""

    def __init__(self, interval: int) -> None:
        self.interval = max(60, int(interval))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="origin-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._cycle()
            except Exception:  # noqa: BLE001 - 检测失败不能拖垮核心
                pass
            if self._stop.wait(self.interval):
                break

    def _cycle(self) -> None:
        from . import db
        conn = db.connect()
        try:
            poll_once(conn, limit=200)
        finally:
            conn.close()
