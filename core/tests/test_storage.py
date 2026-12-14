"""数据存储位置：默认目录、指针优先级与迁移。"""

from __future__ import annotations

from pathlib import Path

import pytest

from shiyuan import config, db, storage


def _isolate(tmp_path, monkeypatch):
    monkeypatch.delenv("SHIYUAN_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))


def test_default_home_and_pointer_priority(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    default = config.app_home()
    assert default == tmp_path / "local" / config.APP_DIR_NAME
    assert config.home_source() == "default"
    assert config.default_app_home() == default

    custom = tmp_path / "D盘数据"
    custom.mkdir()
    config.data_pointer_path().parent.mkdir(parents=True, exist_ok=True)
    config.data_pointer_path().write_text(str(custom), encoding="utf-8")
    assert config.app_home() == custom
    assert config.home_source() == "custom"

    # 环境变量（测试隔离）优先级最高。
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "env"))
    assert config.app_home() == tmp_path / "env"
    assert config.home_source() == "env"

    # 指针指向的目录不存在（换盘未接回）时回退默认位置。
    monkeypatch.delenv("SHIYUAN_HOME")
    custom.rename(tmp_path / "移走了")
    assert config.app_home() == default
    assert config.home_source() == "default"


def test_migrate_copies_data_and_writes_pointer(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    source = config.app_home()
    conn = db.connect(config.db_path())
    db.init_db(conn)
    conn.execute("INSERT INTO app_settings (key, value) VALUES ('probe', '1')")
    conn.commit()
    conn.close()
    (source / "inbox").mkdir()
    (source / "inbox" / "收下.md").write_text("样本量 42", encoding="utf-8")
    # 数据目录里混着的其它文件夹（例如开发用的 venv）不应被复制。
    (source / "venvs").mkdir()
    (source / "venvs" / "pyvenv.cfg").write_text("home = x", encoding="utf-8")
    assert storage.info()["size_bytes"] > 0

    target = tmp_path / "新位置"
    result = storage.migrate(str(target))
    assert result["restart_required"] is True
    assert Path(result["data_dir"]) == target.resolve()
    assert (target / "inbox" / "收下.md").read_text(encoding="utf-8") == "样本量 42"
    assert not (target / "venvs").exists()
    # 原目录保留，不删任何东西。
    assert (source / "inbox" / "收下.md").exists()
    # 新库是一致快照。
    copied = db.connect(target / "shiyuan.db")
    assert copied.execute(
        "SELECT value FROM app_settings WHERE key = 'probe'").fetchone()[0] == "1"
    copied.close()
    # 指针写入固定引导目录，之后 app_home 指向新位置。
    assert config.data_pointer_path().read_text(encoding="utf-8").strip() == str(target.resolve())
    assert config.app_home() == target.resolve()
    assert config.home_source() == "custom"


def test_migrate_rejects_unsafe_targets(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    source = config.app_home()
    conn = db.connect(config.db_path())
    db.init_db(conn)
    conn.close()

    with pytest.raises(ValueError):
        storage.migrate(str(source))
    with pytest.raises(ValueError):
        storage.migrate(str(source / "子目录"))

    busy = tmp_path / "已有内容"
    busy.mkdir()
    (busy / "文件.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        storage.migrate(str(busy))
    assert not config.data_pointer_path().exists()


def test_migrate_relocates_inbox_and_library_db_records(tmp_path, monkeypatch):
    from shiyuan import libraries, sprite

    _isolate(tmp_path, monkeypatch)
    ext_dir = tmp_path / "外部原件"
    ext_dir.mkdir()
    orig_file = ext_dir / "报告.md"
    orig_file.write_text("重要结论：迁移后记录仍能打开", encoding="utf-8")

    conn = db.connect(config.db_path())
    db.init_db(conn)
    try:
        inbox = sprite.ensure_inbox(conn)
        lib = libraries.create_library(conn, "科研库")
        libraries.add_files(conn, lib["library_id"], [str(orig_file)])
    finally:
        conn.close()

    target = tmp_path / "新数据目录"
    result = storage.migrate(str(target))
    assert result["relocated_records"] >= 3

    conn2 = db.connect(config.db_path())
    try:
        inbox_after = conn2.execute(
            "SELECT root_uri FROM sources WHERE source_id = ?", (inbox["source_id"],)
        ).fetchone()
        lib_after = conn2.execute(
            "SELECT root_uri FROM sources WHERE source_id = ?", (lib["library_id"],)
        ).fetchone()
        loc_after = conn2.execute(
            "SELECT path FROM asset_locations WHERE source_id = ?", (lib["library_id"],)
        ).fetchone()
        assert Path(inbox_after["root_uri"]) == (target / "inbox").resolve()
        assert str((target / "libraries").resolve()) in lib_after["root_uri"]
        assert Path(loc_after["path"]).is_file()
        assert str(target.resolve()) in loc_after["path"]
    finally:
        conn2.close()
