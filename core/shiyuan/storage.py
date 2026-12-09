"""数据存储位置：查看当前目录，并把全部用户数据迁移到用户选择的位置。

数据目录包含数据库、收件箱、知识库副本、向量索引与访问令牌。迁移只做
“复制 + 写指针”，原目录保留不删；核心仍在运行时写入的少量新数据以
复制结束时的快照为准，因此完成后需要重启软件。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import config

DB_NAME = "shiyuan.db"
# 软件自己管理的子目录；数据目录里可能混有用户的其它文件，迁移时不能整盘照搬。
DATA_DIRS = ("inbox", "libraries")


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
    """主数据库及其 WAL/SHM 文件；历史备份不参与统计与迁移。"""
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
        elif _is_current_db(entry.name) or entry.name == "api-token":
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
    """当前数据目录、默认位置与来源（默认 / 用户指定 / 环境变量）。"""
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


def migrate(target_dir: str) -> dict:
    """把当前数据目录完整复制到 target_dir，并写下新的数据目录指针。"""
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
                # 只迁移软件自己的目录；数据目录里混着的其它文件夹不碰。
                if entry.name in DATA_DIRS:
                    _copy_entry(entry, dst / entry.name)
                    copied += 1
                continue
            # 主数据库用备份接口保证 WAL 下的一致性；历史备份留在原目录。
            if _is_current_db(entry.name) or entry.resolve() == pointer.resolve():
                continue
            if entry.name == "api-token":
                _copy_entry(entry, dst / entry.name)
                copied += 1
        # 数据库已迁移到 PostgreSQL，不再复制 shiyuan.db 文件。
    except OSError as exc:
        raise ValueError(f"复制数据失败：{exc}") from exc

    try:
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text(str(dst), encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"写入存储位置失败：{exc}") from exc

    return {
        "data_dir": str(dst),
        "default_dir": str(config.default_app_home()),
        "restart_required": True,
        "copied_entries": copied,
    }
