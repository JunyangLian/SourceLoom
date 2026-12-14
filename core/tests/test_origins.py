"""来源文件跟踪：记录原始路径、检测更新、只读差异与三种处理动作。"""

from __future__ import annotations

from pathlib import Path

from shiyuan import db, indexer, libraries, origins, scanner, sprite, versioning


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(scanner, "scan_in_background", lambda *a, **k: True)
    conn = db.connect(tmp_path / "origins.db")
    db.init_db(conn)
    return conn


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _prepare(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    library = libraries.create_library(conn, "研究甲")
    source = _write(tmp_path / "src", "报告.md", "# 报告\n样本量 42，质控后保留 40 例。\n" * 8)
    result = libraries.add_files(conn, library["library_id"], [str(source)])
    indexer.index_pending(conn, library["library_id"], ignore_budget=True)
    return conn, library, source, Path(result["items"][0]["path"])


def _change_candidate(conn, library_id):
    row = conn.execute(
        "SELECT * FROM version_candidates WHERE source_id = ? AND kind = 'origin_update'"
        " AND state = 'pending' ORDER BY updated_at DESC LIMIT 1", (library_id,),
    ).fetchone()
    assert row is not None
    return row


def test_add_files_records_origin_and_remove_clears_it(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    origin = conn.execute("SELECT * FROM source_origins").fetchone()
    assert origin is not None
    assert Path(origin["origin_path"]) == source.resolve()
    assert origin["library_id"] == library["library_id"]
    assert origin["size"] == source.stat().st_size

    libraries.remove_files(conn, library["library_id"], [
        conn.execute("SELECT location_id FROM asset_locations WHERE path = ?",
                     (str(copied),)).fetchone()["location_id"]])
    assert conn.execute("SELECT COUNT(*) FROM source_origins").fetchone()[0] == 0
    conn.close()


def test_inbox_import_rebinds_origin_to_library(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    library = libraries.create_library(conn, "研究乙")
    source = _write(tmp_path / "拖入", "笔记.md", "样本量 48。\n" * 10)
    collected = sprite.collect(conn, [str(source)])
    location_id = collected["items"][0]["location_id"]
    origin = conn.execute("SELECT * FROM source_origins WHERE location_id = ?",
                          (location_id,)).fetchone()
    assert origin is not None and origin["library_id"] == collected["source_id"]

    libraries.import_locations(conn, library["library_id"], [location_id])
    rebound = conn.execute("SELECT * FROM source_origins WHERE location_id = ?",
                           (location_id,)).fetchone()
    assert rebound["library_id"] == library["library_id"]
    assert Path(rebound["origin_path"]) == source.resolve()
    conn.close()


def test_poll_creates_origin_pending_without_touching_old_content(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    before = copied.read_bytes()
    source.write_text("# 报告\n样本量 56，质控后保留 52 例。\n" * 8, encoding="utf-8")

    counters = origins.poll_once(conn, library_id=library["library_id"])
    assert counters["changed"] == 1
    candidate = _change_candidate(conn, library["library_id"])
    right = conn.execute("SELECT state FROM content_versions WHERE version_id = ?",
                         (candidate["right_version_id"],)).fetchone()
    assert right["state"] == "origin_pending"

    # 后台解析队列不能碰占位版本，库内副本在用户确认前保持不变。
    indexer.index_pending(conn, library["library_id"], ignore_budget=True)
    artifacts = conn.execute("SELECT COUNT(*) FROM parse_artifacts WHERE version_id = ?",
                             (candidate["right_version_id"],)).fetchone()[0]
    assert artifacts == 0
    assert copied.read_bytes() == before
    conn.close()


def test_diff_reads_origin_without_writing(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    source.write_text("# 报告\n新增结论：样本量 56。\n" * 8, encoding="utf-8")
    origins.poll_once(conn, library_id=library["library_id"])
    candidate = _change_candidate(conn, library["library_id"])
    artifacts_before = conn.execute("SELECT COUNT(*) FROM parse_artifacts").fetchone()[0]
    chunks_before = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    copy_before = copied.read_bytes()

    diff = origins.diff_origin(conn, candidate["candidate_id"])
    assert diff["available"] is True
    assert diff["summary"]["right_chunks"] > 0
    assert conn.execute("SELECT COUNT(*) FROM parse_artifacts").fetchone()[0] == artifacts_before
    assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == chunks_before
    assert copied.read_bytes() == copy_before
    conn.close()


def test_adopt_switches_current_version_and_keeps_history(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    old_version = conn.execute(
        "SELECT version_id FROM content_versions WHERE is_current = 1").fetchone()["version_id"]
    new_text = "# 报告\n样本量 56，质控后保留 52 例。\n" * 8
    source.write_text(new_text, encoding="utf-8")
    origins.poll_once(conn, library_id=library["library_id"])
    candidate = _change_candidate(conn, library["library_id"])

    result = origins.adopt(conn, library["library_id"], candidate["candidate_id"])
    assert result["state"] == "resolved"
    current = conn.execute(
        "SELECT version_id FROM content_versions WHERE asset_id = ? AND is_current = 1",
        (candidate["asset_id"],)).fetchone()["version_id"]
    assert current == candidate["right_version_id"]
    assert "样本量 56" in copied.read_text(encoding="utf-8")
    history = versioning.history(conn, candidate["asset_id"])["versions"]
    assert old_version in {item["version_id"] for item in history}
    assert "样本量 56" in versioning.version_text(conn, current)

    # 基线已推进：再次检查不应重复提醒。
    assert origins.poll_once(conn, library_id=library["library_id"])["changed"] == 0
    conn.close()


def test_keep_both_creates_independent_copy(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    source.write_text("# 报告\n样本量 56，质控后保留 52 例。\n" * 8, encoding="utf-8")
    origins.poll_once(conn, library_id=library["library_id"])
    candidate = _change_candidate(conn, library["library_id"])

    result = origins.keep_both(conn, library["library_id"], candidate["candidate_id"])
    assert result["state"] == "resolved"
    added = Path(result["path"])
    assert added.exists() and "更新版" in added.name
    assert copied.exists()
    assert "样本量 56" in added.read_text(encoding="utf-8")
    assert "样本量 42" in copied.read_text(encoding="utf-8")

    origin = conn.execute("SELECT * FROM source_origins").fetchone()
    new_location = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE path = ?", (str(added),)).fetchone()
    assert origin["asset_id"] == new_location["asset_id"]
    assert origins.poll_once(conn, library_id=library["library_id"])["changed"] == 0
    conn.close()


def test_dismiss_keeps_old_content_and_advances_baseline(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    before = copied.read_bytes()
    source.write_text("# 报告\n样本量 56。\n" * 8, encoding="utf-8")
    origins.poll_once(conn, library_id=library["library_id"])
    candidate = _change_candidate(conn, library["library_id"])

    result = origins.dismiss(conn, library["library_id"], candidate["candidate_id"])
    assert result["state"] == "resolved"
    assert copied.read_bytes() == before
    assert conn.execute("SELECT COUNT(*) FROM version_candidates WHERE kind = 'origin_update'"
                        " AND state = 'pending'").fetchone()[0] == 0
    assert origins.poll_once(conn, library_id=library["library_id"])["changed"] == 0
    conn.close()


def test_rename_in_same_folder_is_recovered_by_file_id(tmp_path, monkeypatch):
    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    renamed = source.with_name("报告-改名.md")
    source.replace(renamed)

    counters = origins.poll_once(conn, library_id=library["library_id"])
    assert counters["renamed"] == 1
    origin = conn.execute("SELECT * FROM source_origins").fetchone()
    assert Path(origin["origin_path"]) == renamed.resolve()
    assert origin["state"] == "renamed"
    assert counters["changed"] == 0
    conn.close()


def test_library_update_api_lists_diff_and_handles_action(tmp_path, monkeypatch):
    import time

    from fastapi.testclient import TestClient
    from shiyuan.api import app

    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "apphome"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_ORIGIN_POLL_SECONDS", "0")
    source = _write(tmp_path / "src", "报告.md", "# 报告\n样本量 42。\n" * 12)

    with TestClient(app) as client:
        library = client.post("/api/libraries", json={"name": "API库"}).json()
        library_id = library["library_id"]
        added = client.post(f"/api/libraries/{library_id}/files",
                            json={"paths": [str(source)]})
        assert added.status_code == 200

        deadline = time.time() + 15
        while time.time() < deadline:
            files = client.get("/api/inventory/files",
                               params={"source_id": library_id}).json()["items"]
            if files and files[0]["status"] == "ingested":
                break
            time.sleep(0.05)
        assert files and files[0]["status"] == "ingested"

        source.write_text("# 报告\n样本量 56，新增结论。\n" * 12, encoding="utf-8")
        checked = client.post(f"/api/libraries/{library_id}/updates/check").json()
        assert checked["changed"] == 1

        listing = client.get(f"/api/libraries/{library_id}/updates").json()
        assert listing["count"] == 1
        item = listing["items"][0]
        assert Path(item["origin"]["path"]) == source.resolve()

        detail = client.get(
            f"/api/libraries/{library_id}/updates/{item['candidate_id']}",
            params={"diff": 1}).json()
        assert detail["diff"]["available"] is True

        dismissed = client.post(
            f"/api/libraries/{library_id}/updates/{item['candidate_id']}/action",
            json={"action": "dismiss"})
        assert dismissed.status_code == 200
        assert dismissed.json()["state"] == "resolved"
        assert client.get(f"/api/libraries/{library_id}/updates").json()["count"] == 0

def test_reviewed_snapshot_must_match_even_after_new_poll(tmp_path, monkeypatch):
    import pytest

    conn, library, source, copied = _prepare(tmp_path, monkeypatch)
    library_id = library["library_id"]
    original = copied.read_bytes()
    source.write_text("样本量 132。", encoding="utf-8")
    origins.poll_once(conn, library_id=library_id)
    cid = _change_candidate(conn, library_id)["candidate_id"]
    first = origins.diff_origin(conn, cid)
    source.write_text("样本量 999。", encoding="utf-8")
    origins.poll_once(conn, library_id=library_id)
    for action in (origins.adopt, origins.keep_both, origins.dismiss):
        with pytest.raises(origins.SourceChanged):
            action(conn, library_id, cid, fingerprint=first["fingerprint"])
        assert copied.read_bytes() == original
        assert _change_candidate(conn, library_id)["candidate_id"] == cid
    latest = origins.diff_origin(conn, cid)
    assert latest["fingerprint"] != first["fingerprint"]
    origins.adopt(conn, library_id, cid, fingerprint=latest["fingerprint"])
    assert copied.read_bytes() == source.read_bytes()
    conn.close()
