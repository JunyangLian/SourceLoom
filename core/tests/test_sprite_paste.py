"""小精灵右键粘贴：文本、图片与文件都先进入收件箱。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from shiyuan import db, sprite


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    conn = db.connect(tmp_path / "paste.db")
    db.init_db(conn)
    return conn


def test_paste_text_creates_markdown_in_inbox(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    monkeypatch.setattr(
        sprite, "_read_clipboard",
        lambda: {"kind": "text", "text": "这是一段从剪贴板粘贴的文字。"},
    )
    result = sprite.paste(conn)
    assert result["kind"] == "text"
    assert result["collected"] == 1
    item = result["items"][0]
    path = Path(item["path"] if "path" in item else item["inbox_path"])
    assert path.suffix == ".md"
    assert path.exists()
    assert "剪贴板粘贴" in path.read_text(encoding="utf-8")
    assert item["location_id"]
    recent = sprite.recent(conn)
    assert recent["items"][0]["status"] == "pending"
    conn.close()


def test_paste_files_copy_into_inbox(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    source = tmp_path / "资料" / "样本.txt"
    source.parent.mkdir(parents=True)
    source.write_text("样本量 42", encoding="utf-8")
    monkeypatch.setattr(
        sprite, "_read_clipboard",
        lambda: {"kind": "files", "paths": [str(source)]},
    )
    result = sprite.paste(conn)
    assert result["kind"] == "files"
    assert result["collected"] == 1
    copied = Path(result["items"][0]["inbox_path"])
    assert copied.exists()
    assert copied.read_text(encoding="utf-8") == "样本量 42"
    assert copied.parent == sprite.inbox_root()
    conn.close()


def test_paste_image_creates_png_in_inbox(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    payload = b"\x89PNG\r\n\x1a\nfake-image-bytes"
    monkeypatch.setattr(
        sprite, "_read_clipboard",
        lambda: {"kind": "image", "data": payload},
    )
    result = sprite.paste(conn)
    assert result["kind"] == "image"
    path = Path(result["items"][0]["inbox_path"])
    assert path.suffix == ".png"
    assert path.read_bytes() == payload
    conn.close()


def test_recent_only_lists_files_from_last_three_days(tmp_path, monkeypatch):
    conn = _open(tmp_path, monkeypatch)
    source_dir = tmp_path / "资料"
    source_dir.mkdir(parents=True)
    old_file = source_dir / "旧文件.txt"
    old_file.write_text("旧内容", encoding="utf-8")
    new_file = source_dir / "新文件.txt"
    new_file.write_text("新内容", encoding="utf-8")
    sprite.collect(conn, [str(old_file), str(new_file)])
    old_stamp = (datetime.now().astimezone() - timedelta(days=5)).isoformat(
        timespec="seconds")
    conn.execute(
        "UPDATE asset_locations SET first_seen_at = ? WHERE path LIKE ?",
        (old_stamp, "%旧文件%"),
    )
    conn.commit()
    names = [item["name"] for item in sprite.recent(conn, 20)["items"]]
    assert "新文件.txt" in names
    assert "旧文件.txt" not in names
    conn.close()
