"""选择性入库与版本确认的端到端测试（不启动 HTTP/桌面端）。"""

from __future__ import annotations

import time
from pathlib import Path

from shiyuan import db, indexer, inventory, scanner, search, sprite, store, versioning


def _open(tmp_path):
    conn = db.connect(tmp_path / "select.db")
    db.init_db(conn)
    return conn


def _write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _scan_and_index(conn, source_id):
    scanner.scan_source(conn, source_id)
    indexer.index_pending(conn, source_id, ignore_budget=True)


def _select(conn, source_id, path_values, selected=True):
    ids = [
        row["location_id"] for row in conn.execute(
            "SELECT location_id, path FROM asset_locations WHERE source_id = ?",
            (source_id,))
        if row["path"] in {str(item) for item in path_values}
    ]
    store.set_locations_selected(conn, ids, selected)
    conn.commit()
    return ids


def test_selection_mode_only_selected_files_are_indexed(tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    keep_a = _write(root, "保留A.md", "阿尔法样本 11 例")
    keep_b = _write(root, "保留B.md", "贝塔样本 22 例")
    skip = _write(root, "不选.md", "伽马样本 33 例")

    conn = _open(tmp_path)
    source = store.add_source(conn, root, selection_mode=True)
    source_id = source["source_id"]
    _scan_and_index(conn, source_id)

    assert search.search(conn, "阿尔法")["total"] == 0
    listing = inventory.files(conn, source_id)
    assert listing["total"] == 3
    assert all(item["status"] == "discovered" for item in listing["items"])

    _select(conn, source_id, [keep_a, keep_b])
    indexer.index_pending(conn, source_id, ignore_budget=True)

    assert search.search(conn, "阿尔法")["total"] == 1
    assert search.search(conn, "贝塔")["total"] == 1
    assert search.search(conn, "伽马")["total"] == 0

    # 重扫 + 监听新增文件：选择仍然有效，新文件只进入待选列表。
    _write(root, "后来新增.md", "德尔塔样本 44 例")
    _scan_and_index(conn, source_id)
    scanner.sync_paths(conn, source_id, [str(root / "后来新增.md")])
    indexer.index_pending(conn, source_id, ignore_budget=True)

    assert search.search(conn, "阿尔法")["total"] == 1
    assert search.search(conn, "伽马")["total"] == 0
    assert search.search(conn, "德尔塔")["total"] == 0
    selected_paths = {
        row["path"] for row in conn.execute(
            "SELECT path FROM asset_locations WHERE source_id = ? AND selected = 1",
            (source_id,))
    }
    assert selected_paths == {str(keep_a), str(keep_b)}
    conn.close()

    # 重启后选择仍有效。
    conn = db.connect(tmp_path / "select.db")
    db.init_db(conn)
    assert search.search(conn, "阿尔法")["total"] == 1
    assert search.search(conn, "伽马")["total"] == 0
    conn.close()


def test_overwrite_requires_confirmation_and_old_stays_current(tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    target = _write(root, "论文.md", "第一版：样本量 42 例。")

    conn = _open(tmp_path)
    source = store.add_source(conn, root, selection_mode=True)
    source_id = source["source_id"]
    _scan_and_index(conn, source_id)
    _select(conn, source_id, [target])
    _scan_and_index(conn, source_id)
    assert search.search(conn, "第一版")["total"] == 1

    time.sleep(0.01)
    target.write_text("第二版：样本量 48 例。", encoding="utf-8")
    _scan_and_index(conn, source_id)

    # 确认前：检索仍是旧版。
    assert search.search(conn, "第一版")["total"] == 1
    assert search.search(conn, "第二版")["total"] == 0
    candidates = versioning.list_candidates(conn)
    overwrite = [item for item in candidates["items"] if item["kind"] == "overwrite"]
    assert len(overwrite) == 1
    assert overwrite[0]["state"] == "pending"
    assert overwrite[0]["left"]["is_current"] is True
    assert overwrite[0]["right"]["is_current"] is False

    detail = versioning.candidate_detail(conn, overwrite[0]["candidate_id"])
    assert detail["diff"]["available"] is True
    assert detail["diff"]["summary"]["added"] + detail["diff"]["summary"]["modified"] >= 1

    result = versioning.act(conn, overwrite[0]["candidate_id"], "current",
                            trigger=False)
    assert result["state"] == "resolved"
    indexer.index_pending(conn, source_id, ignore_budget=True)

    assert search.search(conn, "第二版")["total"] == 1
    assert search.search(conn, "第一版")["total"] == 0

    history = versioning.history(conn, overwrite[0]["right"]["asset_id"])
    old = [item for item in history["versions"] if not item["is_current"]]
    assert old and "第一版" in versioning.version_text(conn, old[0]["version_id"])
    conn.close()


def test_failed_new_version_keeps_old_searchable(tmp_path):
    import docx

    root = tmp_path / "资料"
    root.mkdir()
    target = root / "报告.docx"
    document = docx.Document()
    document.add_paragraph("可靠内容：样本量 42 例。")
    document.save(str(target))

    conn = _open(tmp_path)
    source = store.add_source(conn, root, selection_mode=True)
    source_id = source["source_id"]
    _scan_and_index(conn, source_id)
    _select(conn, source_id, [target])
    _scan_and_index(conn, source_id)
    assert search.search(conn, "可靠内容")["total"] == 1

    # 覆盖成损坏的 docx：同一路径、同一扩展名，解析会失败。
    target.write_bytes(b"PK\x03\x04\x00\x00broken")
    _scan_and_index(conn, source_id)

    candidates = [item for item in versioning.list_candidates(conn)["items"]
                  if item["kind"] == "overwrite"]
    assert candidates
    details = versioning.candidate_detail(conn, candidates[0]["candidate_id"])
    assert details["left"]["is_current"] is True
    result = versioning.act(conn, candidates[0]["candidate_id"], "current",
                            trigger=False)
    assert result["state"] == "failed"
    assert search.search(conn, "可靠内容")["total"] == 1
    conn.close()


def test_similar_new_file_becomes_candidate_then_current(tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    original = _write(root, "项目报告.md", "原始版本：样本量 42 例，方法 A。")

    conn = _open(tmp_path)
    source = store.add_source(conn, root, selection_mode=True)
    source_id = source["source_id"]
    _scan_and_index(conn, source_id)
    _select(conn, source_id, [original])
    _scan_and_index(conn, source_id)

    revised = _write(root, "项目报告-修订.md", "修订版本：样本量 48 例，方法 B。")
    _scan_and_index(conn, source_id)
    versioning.discover_similar(conn, source_id)
    conn.commit()

    assert search.search(conn, "修订版本")["total"] == 0
    similar = [item for item in versioning.list_candidates(conn)["items"]
               if item["kind"] == "similar"]
    assert similar
    result = versioning.act(conn, similar[0]["candidate_id"], "current",
                            trigger=False)
    assert result["needs_parse"] is True
    indexer.index_pending(conn, source_id, ignore_budget=True)
    conn.commit()

    assert search.search(conn, "修订版本")["total"] == 1
    # 旧资产退出检索，但历史仍然可查。
    assert search.search(conn, "原始版本")["total"] == 0
    conn.close()


def test_sprite_window_state_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    conn = db.connect()
    db.init_db(conn)

    assert sprite.window_state(conn) == {
        "x": None, "y": None, "visible": True, "appearance": "hamster"}
    saved = sprite.save_window_state(conn, x=1696, y=798, visible=False)
    assert saved == {
        "x": 1696, "y": 798, "visible": False, "appearance": "hamster"}
    conn.close()

    conn = db.connect()
    db.init_db(conn)
    assert sprite.window_state(conn) == {
        "x": 1696, "y": 798, "visible": False, "appearance": "hamster"}
    conn.close()


def test_sprite_collect_waits_for_selection_then_indexes(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    conn = db.connect()
    db.init_db(conn)

    outside = tmp_path / "桌面"
    outside.mkdir()
    dropped = outside / "便签.md"
    dropped.write_text("桌面收集内容 8848", encoding="utf-8")

    result = sprite.collect(conn, [str(dropped)])
    assert result["collected"] == 1
    inbox_path = result["items"][0]["inbox_path"]
    assert Path(inbox_path).exists()
    assert Path(inbox_path).parent.name == "inbox"

    # 收下后只登记，不解析、不进检索，也不占用正式解析队列。
    recent = sprite.recent(conn)
    assert recent["items"][0]["name"] == "便签.md"
    assert recent["items"][0]["status"] == "pending"
    assert search.search(conn, "8848")["total"] == 0
    assert indexer.pending_count(conn, result["source_id"]) == 0

    # 勾选后才解析入库。
    location_id = result["items"][0]["location_id"]
    store.set_locations_selected(conn, [location_id], True)
    conn.commit()
    indexer.index_pending(conn, result["source_id"], ignore_budget=True)

    assert search.search(conn, "8848")["total"] == 1
    assert sprite.recent(conn)["items"][0]["status"] == "searchable"

    # 重复勾选同一文件不会产生第二条入库记录。
    store.set_locations_selected(conn, [location_id], True)
    conn.commit()
    count = conn.execute(
        "SELECT COUNT(*) FROM asset_locations WHERE source_id = ?",
        (result["source_id"],)).fetchone()[0]
    assert count == 1
    conn.close()
