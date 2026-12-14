"""知识库（资料库）：用户可创建多个，每个只收录主动放入的文件。

每个知识库是一个 kind='library' 的内部数据源，文件复制保存到
`app_home/libraries/<source_id>/`，放入后立即勾选并触发深度解析。
默认知识库沿用现有收件箱目录，历史文件夹来源以只读形式列出。
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from . import config, ingest_records, origins, scanner, sprite, store

LIBRARY_KIND = "library"
MAX_FILES = sprite.MAX_COLLECT
DEFAULT_NAME = "默认知识库"


def library_root() -> Path:
    root = config.app_home() / "libraries"
    root.mkdir(parents=True, exist_ok=True)
    return root


def unique_target(root: Path, name: str) -> Path:
    target = root / name
    if not target.exists():
        return target
    stem, suffix = Path(name).stem, Path(name).suffix
    for index in range(1, 1000):
        candidate = root / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError("同名文件过多")


def _stats(conn: sqlite3.Connection, source_id: str) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS files FROM asset_locations"
        " WHERE source_id = ? AND selected = 1 AND availability = 'AVAILABLE'",
        (source_id,),
    ).fetchone()
    chars = conn.execute(
        "SELECT COALESCE(SUM(LENGTH(c.text)), 0) AS chars FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = c.asset_id AND l.source_id = ?"
        " AND l.selected = 1 AND l.availability = 'AVAILABLE'",
        (source_id,),
    ).fetchone()
    updated = conn.execute(
        "SELECT MAX(first_seen_at) AS updated FROM asset_locations WHERE source_id = ?",
        (source_id,),
    ).fetchone()
    return {
        "file_count": int(row["files"] or 0),
        "char_count": int(chars["chars"] or 0),
        "updated_at": updated["updated"] or None,
    }


def _item(conn: sqlite3.Connection, row: sqlite3.Row, *, kind: str,
          can_add: bool, can_delete: bool) -> dict:
    stats = _stats(conn, row["source_id"])
    return {
        "library_id": row["source_id"],
        "name": DEFAULT_NAME if kind == "inbox" else row["label"],
        "kind": kind,
        "path": row["root_uri"],
        "is_default": kind == "inbox",
        "can_add": can_add,
        "can_delete": can_delete,
        "update_count": origins.update_count(conn, row["source_id"]),
        **stats,
    }


def activity(conn, recent_ids: list[str]) -> dict:
    """返回侧栏待办和首页最近使用的资料，只按当前仍可访问的位置回查。"""
    pending = conn.execute(
        "SELECT COUNT(*) FROM asset_locations l JOIN sources s USING (source_id)"
        " WHERE s.kind = 'inbox' AND l.selected = 0 AND l.availability = 'AVAILABLE'"
    ).fetchone()[0]
    updates = conn.execute(
        "SELECT COUNT(*) FROM version_candidates c JOIN sources s USING (source_id)"
        " WHERE c.kind = 'origin_update' AND s.state = 'active'"
        " AND c.state IN ('pending', 'confirming', 'failed')"
    ).fetchone()[0]
    rows = conn.execute(
        "SELECT l.location_id, l.path, l.ext, s.label FROM asset_locations l"
        " JOIN sources s USING (source_id) WHERE l.location_id = ANY(?)"
        " AND l.selected = 1 AND s.state = 'active' AND l.availability = 'AVAILABLE'",
        (recent_ids[:20],),
    ) if recent_ids else []
    by_id = {row["location_id"]: {**dict(row), "name": Path(row["path"]).name} for row in rows}
    collected = conn.execute(
        "SELECT l.path FROM asset_locations l JOIN sources s USING (source_id)"
        " WHERE s.kind = 'inbox' AND l.selected = 0 AND l.availability = 'AVAILABLE'"
        " ORDER BY l.first_seen_at DESC, l.path LIMIT 3"
    ) if pending else []
    return {"pending": pending, "updates": updates,
            "collected": [Path(item["path"]).name for item in collected],
            "recent": [by_id[key] for key in recent_ids if key in by_id][:5]}


def list_libraries(conn: sqlite3.Connection) -> dict:
    sprite.ensure_inbox(conn)
    items = []
    for row in conn.execute(
        "SELECT * FROM sources WHERE kind IN ('library', 'inbox') ORDER BY created_at"
    ):
        kind = row["kind"]
        items.append(_item(conn, row, kind=kind, can_add=True,
                           can_delete=kind == LIBRARY_KIND))
    # 历史文件夹来源只读列出，避免旧资料在界面上消失。
    for row in conn.execute(
        "SELECT s.* FROM sources s WHERE s.kind = 'folder' AND EXISTS ("
        " SELECT 1 FROM asset_locations l WHERE l.source_id = s.source_id"
        " AND l.selected = 1 AND l.availability = 'AVAILABLE')"
        " ORDER BY s.created_at"
    ):
        items.append(_item(conn, row, kind="legacy", can_add=False, can_delete=False))
    return {"items": items, "count": len(items)}


def get_library(conn: sqlite3.Connection, library_id: str) -> sqlite3.Row:
    row = store.get_source(conn, library_id)
    if row is None or row["kind"] not in ("library", "inbox", "folder"):
        raise KeyError("知识库不存在")
    return row


def _validate_name(conn: sqlite3.Connection, name: str,
                   exclude_id: str | None = None) -> str:
    clean = (name or "").strip()
    if not clean:
        raise ValueError("请填写知识库名称")
    if len(clean) > 30:
        raise ValueError("名称最多 30 个字")
    for row in conn.execute(
        "SELECT source_id, label, kind FROM sources WHERE kind IN ('library', 'inbox')"
    ):
        label = DEFAULT_NAME if row["kind"] == "inbox" else row["label"]
        if row["source_id"] != exclude_id and label.lower() == clean.lower():
            raise ValueError("已经有同名知识库")
    return clean


def create_library(conn: sqlite3.Connection, name: str) -> dict:
    clean = _validate_name(conn, name)
    source_id = store.new_id("lib")
    root = library_root() / source_id
    root.mkdir(parents=True, exist_ok=True)
    conn.execute(
        "INSERT INTO sources (source_id, root_uri, label, policy, excludes, state,"
        " health, selection_mode, kind, created_at)"
        " VALUES (?, ?, ?, 'readonly', '[]', 'active', 'ok', 1, ?, ?)",
        (source_id, str(root), clean, LIBRARY_KIND, store.now_iso()),
    )
    conn.commit()
    return _item(conn, get_library(conn, source_id), kind=LIBRARY_KIND,
                 can_add=True, can_delete=True)


def rename_library(conn: sqlite3.Connection, library_id: str, name: str) -> dict:
    row = get_library(conn, library_id)
    if row["kind"] == "inbox":
        raise ValueError("默认知识库不能改名")
    if row["kind"] != LIBRARY_KIND:
        raise ValueError("这个知识库不能改名")
    clean = _validate_name(conn, name, exclude_id=library_id)
    conn.execute("UPDATE sources SET label = ? WHERE source_id = ?",
                 (clean, library_id))
    conn.commit()
    return _item(conn, get_library(conn, library_id), kind=LIBRARY_KIND,
                 can_add=True, can_delete=True)


def delete_library(conn: sqlite3.Connection, library_id: str) -> dict:
    row = get_library(conn, library_id)
    if row["kind"] != LIBRARY_KIND:
        raise ValueError("默认知识库和历史资料不能删除")
    if scanner.is_running(library_id):
        raise ValueError("知识库正在解析，请稍后再删除")
    # 只允许删除拾源自己管理的 libraries/<source_id> 目录。
    # root_uri 来自数据库，若被改写必须拒绝，不能递归删除任意路径。
    base = library_root().resolve()
    root = Path(row["root_uri"]).resolve()
    if base not in root.parents:
        raise ValueError("知识库目录不在拾源管理范围内，已拒绝删除")
    if root.exists():
        try:
            shutil.rmtree(root)
        except OSError as exc:
            raise ValueError(f"知识库目录清理失败：{exc}") from exc
    result = store.remove_source(conn, library_id)
    return {"library_id": library_id, "assets_cleared": result["assets_cleared"]}


def add_files(conn: sqlite3.Connection, library_id: str, paths: list[str]) -> dict:
    if not paths:
        raise ValueError("没有收到文件")
    if len(paths) > MAX_FILES:
        raise ValueError(f"一次最多放入 {MAX_FILES} 个文件")
    row = get_library(conn, library_id)
    if row["kind"] == "folder":
        raise ValueError("历史资料不能直接放入文件")
    root = sprite.inbox_root() if row["kind"] == "inbox" else Path(row["root_uri"])
    root.mkdir(parents=True, exist_ok=True)
    items = []
    location_ids = []
    for raw in paths:
        source_path = Path(raw)
        item = {"source_path": str(source_path), "name": source_path.name}
        if not source_path.exists() or not source_path.is_file():
            item.update(status="failed", message="文件不存在或不是普通文件")
            items.append(item)
            continue
        try:
            target = unique_target(root, source_path.name)
            shutil.copy2(source_path, target)
            scanner.sync_paths(conn, library_id, [str(target)])
        except Exception as exc:  # noqa: BLE001
            item.update(status="failed", message=f"保存失败：{exc}")
            items.append(item)
            continue
        location = conn.execute(
            "SELECT location_id FROM asset_locations WHERE source_id = ? AND path = ?",
            (library_id, str(target)),
        ).fetchone()
        location_id = location["location_id"] if location else None
        if location_id:
            location_ids.append(location_id)
            # 记录用户原始路径，之后源文件变化时在「文件更新」里提醒。
            origins.record_for_location(conn, library_id, location_id, str(source_path))
        item.update(status="collected", message="已保存到知识库",
                    path=str(target), location_id=location_id)
        items.append(item)
    if location_ids:
        store.set_locations_selected(conn, location_ids, True)
        conn.commit()
    started = scanner.scan_in_background(library_id, force_parse=True) if location_ids else False
    return {
        "library_id": library_id,
        "collected": sum(1 for item in items if item["status"] == "collected"),
        "started": started,
        "items": items,
    }


def remove_files(conn: sqlite3.Connection, library_id: str,
                 location_ids: list[str], *, pending_only: bool = False) -> dict:
    """把文件从知识库彻底移除：删除索引记录与拾源保存的副本。

    不再“取消勾选”退回收件箱；历史文件夹资料只删索引，原目录文件保持不动。
    """
    if not location_ids:
        raise ValueError("没有选择文件")
    row = get_library(conn, library_id)
    if scanner.is_running(library_id):
        raise ValueError("知识库正在解析，请稍后再移出")
    if row["kind"] == LIBRARY_KIND:
        managed_root: Path | None = Path(row["root_uri"]).resolve()
    elif row["kind"] == "inbox":
        managed_root = sprite.inbox_root().resolve()
    else:
        managed_root = None

    if pending_only and row["kind"] != "inbox":
        raise ValueError("只能丢弃收件箱内的待处理文件")
    targets: list[tuple[str, Path | None]] = []
    # 验证待处理状态和移除记录必须在同一事务内，防止与入库并发。
    with conn:
        for location_id in sorted(set(location_ids)):
            location = conn.execute(
                "SELECT location_id, path, selected FROM asset_locations"
                " WHERE location_id = ? AND source_id = ? FOR UPDATE",
                (location_id, library_id),
            ).fetchone()
            if location is None:
                continue
            if pending_only and location["selected"]:
                raise ValueError("文件已入库，请刷新收件箱。")
            targets.append((location_id, Path(location["path"])))
        if not targets:
            return {"library_id": library_id, "removed": 0}
        removed = [location_id for location_id, _ in targets]
        marks = ",".join("?" for _ in removed)
        conn.execute(
            f"DELETE FROM ingest_records WHERE location_id IN ({marks})", removed)
        for location_id in removed:
            origins.forget_location(conn, location_id)
        store.drop_locations(conn, removed)

    files_failed = 0
    for _, path in targets:
        if managed_root is None:
            continue
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        # 只删除拾源自己保存的副本，避免误删用户原目录里的文件。
        if managed_root not in resolved.parents:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            files_failed += 1
    return {"library_id": library_id, "removed": len(removed),
            "files_failed": files_failed}


def import_locations(conn: sqlite3.Connection, library_id: str,
                     location_ids: list[str]) -> dict:
    """把收件箱里的文件移入指定知识库；默认知识库则原地勾选。"""
    if not location_ids:
        raise ValueError("没有选择文件")
    row = get_library(conn, library_id)
    if row["kind"] == "folder":
        raise ValueError("历史资料不能接收新文件")
    if row["kind"] == "inbox":
        result = store.set_locations_selected(conn, location_ids, True)
        # 默认知识库（收件箱原地勾选）同样留入库记录。
        for location_id in location_ids:
            ingest_records.record(conn, location_id, library_id, DEFAULT_NAME)
        conn.commit()
        started = scanner.scan_in_background(library_id, force_parse=True)
        return {
            "library_id": library_id,
            "library_name": DEFAULT_NAME,
            "moved": result["changed"],
            "started": started,
        }
    root = Path(row["root_uri"])
    root.mkdir(parents=True, exist_ok=True)
    moved = 0
    skipped = 0
    for location_id in sorted(set(location_ids)):
        target = None
        try:
            with conn:
                location = conn.execute(
                    "SELECT l.path FROM asset_locations l JOIN sources s USING (source_id)"
                    " WHERE l.location_id = ? AND l.selected = 0 AND s.kind = 'inbox'"
                    " FOR UPDATE OF l", (location_id,),
                ).fetchone()
                if location is None or not Path(location["path"]).is_file():
                    skipped += 1
                    continue
                source_path = Path(location["path"])
                # 串行分配同一目标库内的重名文件，记录写入失败时退回收件箱。
                conn.execute("SELECT source_id FROM sources WHERE source_id = ? FOR UPDATE",
                             (library_id,))
                target = unique_target(root, source_path.name)
                shutil.move(str(source_path), str(target))
                conn.execute(
                    "UPDATE asset_locations SET source_id = ?, path = ?, rel_path = ?,"
                    " availability = 'AVAILABLE' WHERE location_id = ?",
                    (library_id, str(target), target.name, location_id),
                )
                ingest_records.record(conn, location_id, library_id, row["label"],
                                      name=target.name, source_path=str(target))
                origins.rebind_location(conn, location_id, library_id)
                store.set_locations_selected(conn, [location_id], True)
        except Exception:
            if target and target.is_file() and not source_path.exists():
                shutil.move(str(target), str(source_path))
            raise
        moved += 1
    started = scanner.scan_in_background(library_id, force_parse=True) if moved else False
    return {
        "library_id": library_id,
        "library_name": row["label"],
        "moved": moved,
        "skipped": skipped,
        "started": started,
    }
