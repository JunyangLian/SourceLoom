"""知识库：新建、放入文件、重命名与删除。"""

from __future__ import annotations

from pathlib import Path

import pytest

from shiyuan import config, db, indexer, libraries, scanner, sprite


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    conn = db.connect(tmp_path / "libraries.db")
    db.init_db(conn)
    return conn


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_create_add_rename_delete_library(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(scanner, "scan_in_background", lambda *a, **k: True)

    listing = libraries.list_libraries(conn)
    default = next(item for item in listing["items"] if item["is_default"])
    assert default["name"] == "默认知识库"

    created = libraries.create_library(conn, "研究甲")
    assert created["kind"] == "library"
    assert created["file_count"] == 0
    assert Path(created["path"]).is_dir()

    source = _write(tmp_path / "src", "笔记.md", "样本量 42，质控后保留 40 例。" * 12)
    result = libraries.add_files(conn, created["library_id"], [str(source)])
    assert result["collected"] == 1
    copied = Path(result["items"][0]["path"])
    assert copied.exists()
    assert copied.parent.parent == config.app_home() / "libraries"

    indexer.index_pending(conn, created["library_id"], ignore_budget=True)
    item = next(
        entry for entry in libraries.list_libraries(conn)["items"]
        if entry["library_id"] == created["library_id"]
    )
    assert item["file_count"] == 1
    assert item["char_count"] > 0

    renamed = libraries.rename_library(conn, created["library_id"], "研究乙")
    assert renamed["name"] == "研究乙"
    with pytest.raises(ValueError):
        libraries.create_library(conn, "研究乙")

    libraries.delete_library(conn, created["library_id"])
    assert not Path(created["path"]).exists()
    assert all(
        entry["library_id"] != created["library_id"]
        for entry in libraries.list_libraries(conn)["items"]
    )
    with pytest.raises(ValueError):
        libraries.delete_library(conn, default["library_id"])
    conn.close()


def test_delete_library_refuses_path_outside_management(tmp_path, monkeypatch):
    """root_uri 被改写时不能递归删除拾源管理目录之外的东西。"""
    conn = _open(tmp_path, monkeypatch)
    created = libraries.create_library(conn, "研究丙")
    outside = tmp_path / "重要资料"
    outside.mkdir()
    (outside / "原始数据.txt").write_text("不要删我", encoding="utf-8")
    conn.execute(
        "UPDATE sources SET root_uri = ? WHERE source_id = ?",
        (str(outside), created["library_id"]),
    )
    conn.commit()

    with pytest.raises(ValueError):
        libraries.delete_library(conn, created["library_id"])
    assert (outside / "原始数据.txt").exists()
    conn.close()


def test_import_inbox_file_into_library(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(scanner, "scan_in_background", lambda *a, **k: True)

    source = _write(tmp_path / "src", "收件.md", "样本量 66，质控后保留 60 例。" * 10)
    collected = sprite.collect(conn, [str(source)])
    location_id = collected["items"][0]["location_id"]
    inbox_path = collected["items"][0]["inbox_path"]
    assert Path(inbox_path).exists()

    created = libraries.create_library(conn, "研究丙")
    result = libraries.import_locations(conn, created["library_id"], [location_id])
    assert result["moved"] == 1

    row = conn.execute(
        "SELECT source_id, path, selected, availability FROM asset_locations"
        " WHERE location_id = ?", (location_id,),
    ).fetchone()
    assert row["source_id"] == created["library_id"]
    assert row["selected"] == 1
    assert row["availability"] == "AVAILABLE"
    assert Path(row["path"]).exists()
    assert Path(row["path"]).parent == Path(created["path"])
    assert not Path(inbox_path).exists()

    listing = libraries.list_libraries(conn)["items"]
    item = next(entry for entry in listing
                if entry["library_id"] == created["library_id"])
    assert item["file_count"] == 1

    default = next(entry for entry in listing if entry["is_default"])
    again = sprite.collect(conn, [str(source)])
    inbox_location = again["items"][0]["location_id"]
    libraries.import_locations(conn, default["library_id"], [inbox_location])
    selected = conn.execute(
        "SELECT selected FROM asset_locations WHERE location_id = ?",
        (inbox_location,),
    ).fetchone()["selected"]
    assert selected == 1
    conn.close()


def test_with_conn_rolls_back_on_error(tmp_path, monkeypatch):
    """autocommit 连接上，`with conn:` 必须是真事务。"""
    conn = _open(tmp_path, monkeypatch)
    conn.execute("CREATE TABLE tx_probe (id INTEGER PRIMARY KEY)")
    with pytest.raises(RuntimeError):
        with conn:
            conn.execute("INSERT INTO tx_probe (id) VALUES (1)")
            raise RuntimeError("boom")
    assert conn.execute("SELECT COUNT(*) AS n FROM tx_probe").fetchone()["n"] == 0
    conn.close()


def test_remove_file_deletes_records_and_managed_copy(tmp_path, monkeypatch):
    """移出知识库 = 删除索引记录与拾源副本，不放回收件箱。"""
    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(scanner, "scan_in_background", lambda *a, **k: True)

    created = libraries.create_library(conn, "研究丁")
    source = _write(tmp_path / "src", "资料.md", "样本量 12，质控后保留 10 例。" * 20)
    added = libraries.add_files(conn, created["library_id"], [str(source)])
    location_id = added["items"][0]["location_id"]
    copied = Path(added["items"][0]["path"])
    indexer.index_pending(conn, created["library_id"], ignore_budget=True)
    assert copied.exists()

    result = libraries.remove_files(conn, created["library_id"], [location_id])

    assert result["removed"] == 1
    assert not copied.exists()  # 拾源副本一并删除
    assert source.exists()      # 用户原始文件不受影响
    assert conn.execute("SELECT COUNT(*) AS n FROM asset_locations"
                        " WHERE location_id = ?", (location_id,)).fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM ingest_records"
                        " WHERE location_id = ?", (location_id,)).fetchone()["n"] == 0
    item = next(entry for entry in libraries.list_libraries(conn)["items"]
                if entry["library_id"] == created["library_id"])
    assert item["file_count"] == 0
    conn.close()


def test_remove_from_default_library_does_not_return_to_inbox(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(scanner, "scan_in_background", lambda *a, **k: True)

    source = _write(tmp_path / "src", "收件.md", "样本量 66。" * 10)
    collected = sprite.collect(conn, [str(source)])
    location_id = collected["items"][0]["location_id"]
    inbox_path = Path(collected["items"][0]["inbox_path"])
    default = next(item for item in libraries.list_libraries(conn)["items"]
                   if item["is_default"])
    libraries.import_locations(conn, default["library_id"], [location_id])

    libraries.remove_files(conn, default["library_id"], [location_id])

    assert not inbox_path.exists()
    assert conn.execute("SELECT COUNT(*) AS n FROM asset_locations"
                        " WHERE location_id = ?", (location_id,)).fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM ingest_records"
                        " WHERE location_id = ?", (location_id,)).fetchone()["n"] == 0
    remaining = conn.execute("SELECT COUNT(*) AS n FROM asset_locations"
                             " WHERE source_id = ?",
                             (default["library_id"],)).fetchone()["n"]
    assert remaining == 0
    conn.close()

def test_inbox_activity_and_discard_only_pending(tmp_path, monkeypatch):
    from shiyuan import inventory, store

    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(sprite, "_schedule_immediate_parse", lambda *_: None)
    original = _write(tmp_path / "src", "临时笔记.md", "临时笔记")
    kept = _write(tmp_path / "src", "已入库.md", "已入库")
    result = sprite.collect(conn, [str(original), str(kept)])
    pending, saved = [item["location_id"] for item in result["items"]]
    source = result["source_id"]
    store.set_locations_selected(conn, [saved], True)
    conn.commit()
    listing = inventory.files(conn, source, selected=False, limit=1)
    assert listing["total"] == 1 and listing["items"][0]["location_id"] == pending
    activity = libraries.activity(conn, [pending, saved])
    assert activity["pending"] == 1 and activity["collected"] == [original.name]
    assert [row["location_id"] for row in activity["recent"]] == [saved]
    with pytest.raises(ValueError):
        libraries.remove_files(conn, source, [pending, saved], pending_only=True)
    assert Path(result["items"][0]["inbox_path"]).is_file()
    libraries.remove_files(conn, source, [pending], pending_only=True)
    assert original.is_file() and not Path(result["items"][0]["inbox_path"]).exists()
    assert Path(result["items"][1]["inbox_path"]).is_file()
    assert libraries.activity(conn, [])["pending"] == 0
    conn.close()
