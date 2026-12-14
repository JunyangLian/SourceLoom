"""数据存储位置：查看当前存储目录，并将既有副本与关联数据库记录完整迁移到新目录。

默认位置：安装版默认位于用户安装目录下的 `data` 文件夹（当安装到无普通写权限的目录时回退用户本地目录）；
更改位置时：
1. 复制应用托管的子目录（`inbox`、`libraries`、`models`、`backups`、`cache`、`updates`）与关键运行文件；
2. 原子更新 PostgreSQL 中内部数据源（`kind IN ('inbox', 'library')`）的 `sources.root_uri`
   与 `asset_locations.path`，使既有收件箱、知识库记录直接指向新位置，无需重新解析；
3. 写入固定引导指针 `data-location.txt`，原目录保留不强删以确保零丢失安全。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import config

DB_NAME = "shiyuan.db"
# 软件自己管理的子目录；数据目录里可能混有用户的其它文件，迁移时不能整盘照搬。
DATA_DIRS = ("inbox", "libraries", "models", "backups", "cache", "updates")
DATA_FILES = ("api-token", "pg0-uri")


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _tree_size(root: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            total += _file_size(Path(dirpath) / name)
    return total


def _is_current_db(name: str) -> bool:
    """历史 SQLite 主库及其 WAL/SHM 文件；历史备份不参与统计与迁移。"""
    return name == DB_NAME or name.startswith(DB_NAME + "-")


def _data_size(root: Path) -> int:
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    total = 0
    for entry in entries:
        if entry.is_dir():
            if entry.name in DATA_DIRS:
                total += _tree_size(entry)
        elif _is_current_db(entry.name) or entry.name in DATA_FILES:
            total += _file_size(entry)
    return total


def _db_size() -> int:
    """PostgreSQL 数据库占用（由数据库自己统计，不计入数据目录）。"""
    try:
        from . import db as db_module

        conn = db_module.connect()
        try:
            return int(conn.execute(
                "SELECT pg_database_size(current_database())").fetchone()[0] or 0)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 未连接数据库时返回 0
        return 0


def info() -> dict:
    """当前数据目录与统计信息。"""
    current = config.app_home()
    return {
        "data_dir": str(current),
        "default_dir": str(config.default_app_home()),
        "source": config.home_source(),
        "env_home": os.environ.get("SHIYUAN_HOME") or None,
        "pointer": str(config.data_pointer_path()),
        "packaged": bool(getattr(sys, "frozen", False)),
        "database_url": config.database_url(),
        "size_bytes": _data_size(current) + _db_size(),
    }


def _copy_entry(source: Path, target: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
    else:
        shutil.copy2(source, target)


def relocate_internal_records(conn, target_home: Path,
                              old_home: Path | None = None) -> int:
    """将内部托管数据源（inbox / library）及其文件定位记录重映射到 target_home。"""
    dst_root = target_home.resolve()
    src_root = old_home.resolve() if old_home is not None else None
    rows = conn.execute(
        "SELECT source_id, root_uri, kind FROM sources WHERE kind IN ('inbox', 'library')"
    ).fetchall()
    relocated = 0
    with conn:
        for row in rows:
            source_id = row["source_id"]
            kind = row["kind"]
            current_root = Path(row["root_uri"])
            if kind == "inbox":
                new_root = dst_root / "inbox"
            else:
                # 优先保持相对旧 data_dir 的目录结构，否则落到 libraries/<目录名>
                new_root = None
                if src_root is not None:
                    try:
                        rel = current_root.resolve().relative_to(src_root)
                        new_root = dst_root / rel
                    except ValueError:
                        new_root = None
                if new_root is None:
                    folder_name = current_root.name or source_id
                    new_root = dst_root / "libraries" / folder_name

            new_root_str = str(new_root)
            if str(current_root) != new_root_str:
                # 若目标路径尚未占用则直接更新
                conflict = conn.execute(
                    "SELECT source_id FROM sources WHERE root_uri = ? AND source_id != ?",
                    (new_root_str, source_id),
                ).fetchone()
                if conflict is not None:
                    continue
                conn.execute(
                    "UPDATE sources SET root_uri = ? WHERE source_id = ?",
                    (new_root_str, source_id),
                )
                relocated += 1

            locations = conn.execute(
                "SELECT location_id, path, rel_path FROM asset_locations WHERE source_id = ?",
                (source_id,),
            ).fetchall()
            for loc in locations:
                rel_part = loc["rel_path"] or Path(loc["path"]).name
                new_file_path = str(new_root / Path(rel_part))
                if loc["path"] != new_file_path:
                    conn.execute(
                        "UPDATE asset_locations SET path = ? WHERE location_id = ?",
                        (new_file_path, loc["location_id"]),
                    )
                    relocated += 1
    return relocated


def reconcile_internal_records(conn) -> int:
    """启动时对账：确保内部收件箱与知识库记录始终指向当前生效的 app_home()。"""
    return relocate_internal_records(conn, config.app_home())


def migrate(target_dir: str) -> dict:
    """把当前数据目录中的托管文件与数据库内部记录完整迁移到 target_dir。"""
    source = config.app_home().resolve()
    raw = (target_dir or "").strip()
    dst = Path(raw).expanduser() if raw else None
    if dst is None or not dst.is_absolute():
        raise ValueError("请选择一个完整的数据目录路径")
    dst = dst.resolve()
    if dst == source:
        raise ValueError("新位置与当前数据目录相同")
    if dst.exists() and not dst.is_dir():
        raise ValueError("目标位置已存在同名文件，请换一个空目录")
    if source in dst.parents or dst in source.parents:
        raise ValueError("不能选择当前数据目录的上级或子目录")
    if dst.exists() and any(dst.iterdir()):
        raise ValueError("目标目录不是空的，请选择一个空目录")
    try:
        dst.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"无法创建目标目录：{exc}") from exc

    pointer = config.data_pointer_path()
    copied = 0
    try:
        for entry in source.iterdir():
            if entry.is_dir():
                if entry.name in DATA_DIRS:
                    _copy_entry(entry, dst / entry.name)
                    copied += 1
                continue
            if _is_current_db(entry.name) or entry.resolve() == pointer.resolve():
                continue
            if entry.name in DATA_FILES:
                _copy_entry(entry, dst / entry.name)
                copied += 1
    except OSError as exc:
        raise ValueError(f"迁移数据文件失败：{exc}") from exc

    relocated_records = 0
    try:
        from . import db as db_module

        conn = db_module.connect()
        try:
            relocated_records = relocate_internal_records(conn, dst, old_home=source)
        finally:
            conn.close()
    except Exception:
        # 未初始化数据库的纯目录场景保持兼容
        relocated_records = 0

    try:
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text(str(dst), encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"写入存储位置失败：{exc}") from exc

    return {
        "data_dir": str(dst),
        "default_dir": str(config.default_app_home()),
        "source": "custom",
        "env_home": os.environ.get("SHIYUAN_HOME") or None,
        "pointer": str(pointer),
        "packaged": bool(getattr(sys, "frozen", False)),
        "size_bytes": _data_size(dst) + _db_size(),
        "restart_required": True,
        "copied_entries": copied,
        "relocated_records": relocated_records,
    }
