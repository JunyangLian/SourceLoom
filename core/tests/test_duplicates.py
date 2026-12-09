"""近似重复文件审核：分组、全部保留与只保留一份。"""

from __future__ import annotations

from pathlib import Path

from shiyuan import db, duplicates, indexer, libraries, scanner, sprite, store


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    conn = db.connect(tmp_path / "duplicates.db")
    db.init_db(conn)
    return conn


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _collect_and_index(conn, paths):
    result = sprite.collect(conn, [str(item) for item in paths])
    source_id = result["source_id"]
    ids = [item["location_id"] for item in result["items"] if item.get("location_id")]
    store.set_locations_selected(conn, ids, True)
    conn.commit()
    indexer.index_pending(conn, source_id, ignore_budget=True)
    return source_id, ids


def test_identical_files_offer_keep_one_and_delete_copy(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    root = tmp_path / "src"
    first = _write(root, "报告.md", "# 实验报告\n\n样本量 42，质控后保留 40 例。" * 8)
    second = _write(root, "报告-副本.md", first.read_text(encoding="utf-8"))
    source_id, _ = _collect_and_index(conn, [first, second])

    listing = duplicates.list_groups(conn)
    assert listing["count"] == 1
    group = listing["items"][0]
    assert group["reason"] == "identical"
    assert len(group["items"]) == 2

    keep = group["items"][0]
    other = group["items"][1]
    result = duplicates.decide(conn, group["signature"], "keep_one", keep["asset_id"])
    assert result["removed"] == 1
    assert result["deleted_files"] == 1
    assert not Path(other["path"]).exists()
    assert Path(keep["path"]).exists()

    # 被取代的文件退出检索；这组也不再出现。
    assert duplicates.list_groups(conn)["count"] == 0
    superseded = conn.execute(
        "SELECT superseded_by FROM assets WHERE asset_id = ?", (other["asset_id"],)
    ).fetchone()
    assert superseded["superseded_by"] == keep["asset_id"]
    assert conn.execute(
        "SELECT selected FROM asset_locations WHERE location_id = ?",
        (other["location_id"],),
    ).fetchone()["selected"] == 0
    conn.close()


def test_duplicate_groups_are_paginated(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    root = tmp_path / "src"
    bodies = [
        "样本量 42，质控后保留 40 例。" * 12,
        "测序深度 30，Q30 比例 95%。" * 12,
    ]
    paths = []
    for index, body in enumerate(bodies):
        first = _write(root, f"报告{index}.md", body)
        second = _write(root, f"报告{index}-副本.md", body)
        paths.extend([first, second])
    _collect_and_index(conn, paths)

    full = duplicates.list_groups(conn)
    assert full["count"] == 2
    assert len(full["items"]) == 2

    first_page = duplicates.list_groups(conn, limit=1, offset=0)
    assert first_page["count"] == 2
    assert len(first_page["items"]) == 1
    second_page = duplicates.list_groups(conn, limit=1, offset=1)
    assert len(second_page["items"]) == 1
    assert second_page["items"][0]["signature"] != first_page["items"][0]["signature"]
    conn.close()


def test_similar_files_keep_all_is_remembered(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    root = tmp_path / "src"
    base = "\n".join(
        f"第 {index} 次采样记录：温度 {20 + index % 5} 摄氏度，湿度 {45 + index % 10}%，"
        f"样本编号 S{index:03d}，观察员记录了当时的天气与设备状态。"
        for index in range(1, 61)
    )
    revised = base.replace(
        "观察员记录了当时的天气与设备状态。",
        "观察员记录了当时的天气、设备与操作状态。",
        3,
    )
    first = _write(root, "材料方法.md", base)
    second = _write(root, "材料方法-修订.md", revised)
    source_id, _ = _collect_and_index(conn, [first, second])

    listing = duplicates.list_groups(conn)
    assert listing["count"] == 1
    group = listing["items"][0]
    assert group["reason"] == "similar"
    assert group["similarity"] >= duplicates.SIMILAR_THRESHOLD

    duplicates.decide(conn, group["signature"], "keep_all")
    assert duplicates.list_groups(conn)["count"] == 0
    assert Path(first).exists() and Path(second).exists()
    conn.close()


def test_duplicate_groups_can_be_scoped_to_one_library(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(scanner, "scan_in_background", lambda *a, **k: True)
    first_library = libraries.create_library(conn, "甲库")
    second_library = libraries.create_library(conn, "乙库")

    body = "# 实验报告\n\n样本量 42，质控后保留 40 例。\n" * 12
    a1 = _write(tmp_path / "a", "报告.md", body)
    a2 = _write(tmp_path / "a", "报告-副本.md", body)
    b1 = _write(tmp_path / "b", "报告.md", body)
    libraries.add_files(conn, first_library["library_id"], [str(a1), str(a2)])
    libraries.add_files(conn, second_library["library_id"], [str(b1)])
    for library_id in (first_library["library_id"], second_library["library_id"]):
        indexer.index_pending(conn, library_id, ignore_budget=True)

    scoped = duplicates.list_groups(conn, source_id=first_library["library_id"])
    assert scoped["count"] == 1
    group = scoped["items"][0]
    assert len(group["items"]) == 2
    assert {item["source_label"] for item in group["items"]} == {"甲库"}

    # 全局分组包含两个库的文件，但按库过滤后互不影响。
    assert duplicates.list_groups(conn)["items"][0]["items"]
    keep = group["items"][0]
    result = duplicates.decide(conn, group["signature"], "keep_one",
                               keep["asset_id"], first_library["library_id"])
    assert result["removed"] == 1
    assert result["deleted_files"] == 1
    assert duplicates.list_groups(conn, source_id=first_library["library_id"])["count"] == 0
    conn.close()
