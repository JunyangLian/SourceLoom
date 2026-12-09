"""桌面小精灵：拖入文件 → 复制到本地收件箱 → 用户勾选后才解析/OCR。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import time
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

from . import config, db, origins, scanner, store

INBOX_LABEL = "拾源收件箱"
MAX_COLLECT = 20
RECENT_DAYS = 3
WINDOW_KEY = "sprite.window"
# 小精灵形象：仓鼠（默认）/ 小猫 / 小狗。
APPEARANCES = ("hamster", "cat", "dog")


def inbox_root() -> Path:
    root = config.app_home() / "inbox"
    root.mkdir(parents=True, exist_ok=True)
    return root


def ensure_inbox(conn) -> dict:
    root = inbox_root()
    row = conn.execute(
        "SELECT * FROM sources WHERE kind = 'inbox' ORDER BY created_at LIMIT 1"
    ).fetchone()
    if row is not None:
        if not row["selection_mode"]:
            # 升级旧收件箱：新拖入的文件先进入待选，勾选后才解析。
            conn.execute(
                "UPDATE sources SET selection_mode = 1 WHERE source_id = ?",
                (row["source_id"],))
            conn.commit()
            row = conn.execute("SELECT * FROM sources WHERE source_id = ?",
                               (row["source_id"],)).fetchone()
        return dict(row)
    existing = conn.execute(
        "SELECT * FROM sources WHERE lower(root_uri) = lower(?)", (str(root),)
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE sources SET kind = 'inbox', selection_mode = 1 WHERE source_id = ?",
            (existing["source_id"],))
        conn.commit()
        return dict(conn.execute("SELECT * FROM sources WHERE source_id = ?",
                                 (existing["source_id"],)).fetchone())
    # 收件箱位于应用数据目录内部，不能走普通“授权目录”校验；它是内部数据源。
    source_id = store.new_id("src")
    conn.execute(
        "INSERT INTO sources (source_id, root_uri, label, policy, excludes, state,"
        " health, selection_mode, kind, created_at)"
        " VALUES (?, ?, ?, 'readonly', '[]', 'active', 'unknown', 1, 'inbox', ?)",
        (source_id, str(root), INBOX_LABEL, store.now_iso()),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM sources WHERE source_id = ?",
                             (source_id,)).fetchone())


def _unique_target(root: Path, name: str) -> Path:
    target = root / name
    if not target.exists():
        return target
    stem = Path(name).stem
    suffix = Path(name).suffix
    for index in range(1, 1000):
        candidate = root / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError("收件箱同名文件过多")


def _digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    return "sha256:" + hasher.hexdigest()


def _schedule_immediate_parse(source_id: str) -> None:
    """拖入收件箱后立即在后台提取正文 / OCR。

    勾选仍是“进入检索”的门槛；这里只是把正文早点解析出来（供预览、摘要）。
    """
    try:
        scanner.scan_in_background(source_id, force_parse=True)
    except Exception:  # noqa: BLE001 - 触发失败不影响收集本身
        pass


def collect(conn, paths: list[str]) -> dict:
    if not paths:
        raise ValueError("没有收到文件")
    if len(paths) > MAX_COLLECT:
        raise ValueError(f"一次最多收集 {MAX_COLLECT} 个文件")
    source = ensure_inbox(conn)
    root = inbox_root()
    items = []
    for raw in paths:
        source_path = Path(raw)
        item = {"source_path": str(source_path), "name": source_path.name}
        if not source_path.exists() or not source_path.is_file():
            item.update(status="failed", message="文件不存在或不是普通文件")
            items.append(item)
            continue
        try:
            target = _unique_target(root, source_path.name)
            shutil.copy2(source_path, target)
            item.update(inbox_path=str(target), name=target.name,
                        status="collected", message="已收下，可在收件箱查看")
        except OSError as exc:
            item.update(status="failed", message=f"复制失败：{exc}")
            items.append(item)
            continue
        try:
            scanner.sync_paths(conn, source["source_id"], [str(target)])
        except Exception as exc:  # noqa: BLE001
            item.update(status="failed", message=f"登记失败：{exc}")
            items.append(item)
            continue
        location = conn.execute(
            "SELECT location_id FROM asset_locations WHERE source_id = ? AND path = ?",
            (source["source_id"], str(target)),
        ).fetchone()
        item["location_id"] = location["location_id"] if location else None
        if location is not None:
            # 记录用户磁盘上的原始路径：之后源文件被修改时才能提醒更新。
            origins.record_for_location(
                conn, source["source_id"], location["location_id"], str(source_path))
        item["source_id"] = source["source_id"]
        items.append(item)
    conn.commit()
    if any(item["status"] == "collected" for item in items):
        # 收件箱扫描不限勾选：拖入即解析正文，检索仍要求「加入知识库」。
        _schedule_immediate_parse(source["source_id"])
    return {
        "source_id": source["source_id"],
        "inbox": str(root),
        "items": items,
        "collected": sum(1 for item in items if item["status"] == "collected"),
    }


def window_state(conn) -> dict:
    """小精灵窗口的共享状态：位置（物理像素）、是否显示与形象。"""
    state = {"x": None, "y": None, "visible": True, "appearance": "hamster"}
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (WINDOW_KEY,)).fetchone()
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except (TypeError, ValueError):
            stored = {}
        if isinstance(stored, dict):
            if isinstance(stored.get("x"), int):
                state["x"] = stored["x"]
            if isinstance(stored.get("y"), int):
                state["y"] = stored["y"]
            if isinstance(stored.get("visible"), bool):
                state["visible"] = stored["visible"]
            if stored.get("appearance") in APPEARANCES:
                state["appearance"] = stored["appearance"]
    return state


def save_window_state(conn, *, x: int | None = None, y: int | None = None,
                      visible: bool | None = None,
                      appearance: str | None = None) -> dict:
    state = window_state(conn)
    if x is not None:
        state["x"] = int(x)
    if y is not None:
        state["y"] = int(y)
    if visible is not None:
        state["visible"] = bool(visible)
    if appearance is not None and appearance in APPEARANCES:
        state["appearance"] = appearance
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (WINDOW_KEY, json.dumps(state)),
    )
    conn.commit()
    return state


def recent(conn, limit: int = 20) -> dict:
    limit = max(1, min(int(limit), 100))
    cutoff = (datetime.now().astimezone() - timedelta(days=RECENT_DAYS)).isoformat(
        timespec="seconds")
    rows = conn.execute(
        "SELECT l.location_id, l.asset_id, l.path, l.ext, l.size, l.first_seen_at,"
        " l.selected, v.version_id, v.state AS version_state, v.is_current,"
        " a.state AS parse_state, a.message, a.char_count,"
        " j.status AS job_status, j.error AS job_error"
        " FROM asset_locations l"
        " JOIN sources s ON s.source_id = l.source_id AND s.kind = 'inbox'"
        " LEFT JOIN content_versions v ON v.version_id = ("
        "   SELECT version_id FROM content_versions WHERE asset_id = l.asset_id"
        "   ORDER BY is_current DESC, observed_at DESC LIMIT 1)"
        " LEFT JOIN parse_artifacts a ON a.artifact_id = ("
        "   SELECT artifact_id FROM parse_artifacts WHERE version_id = v.version_id"
        "   ORDER BY CASE state WHEN 'ok' THEN 0 ELSE 1 END, created_at DESC LIMIT 1)"
        " LEFT JOIN index_jobs j ON j.job_id = ("
        "   SELECT job_id FROM index_jobs WHERE version_id = v.version_id"
        "   AND status = 'failed' ORDER BY updated_at DESC LIMIT 1)"
        " WHERE l.availability = 'AVAILABLE' AND l.first_seen_at >= ?"
        " ORDER BY l.first_seen_at DESC LIMIT ?",
        (cutoff, limit),
    ).fetchall()
    items = []
    for row in rows:
        if not row["selected"]:
            # 勾选仍是进入检索的门槛；正文已提前解析时给用户一个明确提示。
            status = "pending"
            message = "已解析 · 待入库" if row["parse_state"] == "ok" else "待入库"
        elif row["parse_state"] == "ok":
            status, message = "searchable", None
        elif row["parse_state"] in {"failed", "empty"} or row["job_status"] == "failed":
            status = "failed"
            message = row["message"] or row["job_error"] or "未能识别出文字"
        else:
            status, message = "processing", "处理中"
        snippet = ""
        if row["version_id"]:
            chunk = conn.execute(
                "SELECT text FROM chunks WHERE version_id = ? ORDER BY ordinal LIMIT 1",
                (row["version_id"],),
            ).fetchone()
            if chunk is not None:
                snippet = " ".join((chunk["text"] or "").split())[:120]
        items.append({
            "location_id": row["location_id"],
            "asset_id": row["asset_id"],
            "name": Path(row["path"]).name,
            "path": row["path"],
            "ext": row["ext"],
            "size": int(row["size"] or 0),
            "status": status,
            "message": message,
            "selected": bool(row["selected"]),
            "chars": int(row["char_count"] or 0),
            "snippet": snippet,
            "collected_at": row["first_seen_at"],
            "version_id": row["version_id"],
        })
    return {"items": items, "inbox": str(inbox_root())}


def _open_clipboard() -> bool:
    if os.name != "nt":
        raise ValueError("当前系统不支持读取剪贴板")
    import ctypes

    user32 = ctypes.windll.user32
    for _ in range(12):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.04)
    return False


def _trim_png(data: bytes) -> bytes:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data
    end = data.find(b"IEND")
    if end == -1:
        return data
    return data[:end + 8]


def _dib_to_png(data: bytes) -> bytes | None:
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    if len(data) < 40:
        return None
    header_size, width, height, planes, bit_count, compression = struct.unpack_from(
        "<IiiHHI", data, 0)
    if bit_count not in (24, 32) or compression not in (0, 3) or width <= 0:
        return None
    masks = 12 if compression == 3 else 0
    offset = 14 + header_size + masks
    header = struct.pack("<2sIHHI", b"BM", 14 + len(data), 0, 0, offset)
    try:
        image = Image.open(BytesIO(header + data))
        image.load()
        if image.mode == "RGBA" and image.getchannel("A").getextrema() == (0, 0):
            image = image.convert("RGB")
        out = BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return None


def _read_clipboard() -> dict | None:
    """读取 Windows 剪贴板：文件优先，其次图片，最后文本。"""
    if not _open_clipboard():
        raise ValueError("剪贴板正被其他程序占用，请稍后再试")
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32
        # 64 位下必须声明返回类型，否则句柄会被截断成 32 位。
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterClipboardFormatW.restype = wintypes.UINT
        kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalSize.argtypes = [wintypes.HANDLE]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        shell32.DragQueryFileW.argtypes = [
            wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT,
        ]
        shell32.DragQueryFileW.restype = wintypes.UINT

        def handle_of(fmt: int):
            return user32.GetClipboardData(fmt)

        def read_bytes(fmt: int) -> bytes | None:
            handle = handle_of(fmt)
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                size = kernel32.GlobalSize(handle)
                return ctypes.string_at(pointer, size) if size else None
            finally:
                kernel32.GlobalUnlock(handle)

        drop = handle_of(15)  # CF_HDROP
        if drop:
            count = shell32.DragQueryFileW(drop, 0xFFFFFFFF, None, 0)
            paths: list[str] = []
            buffer = ctypes.create_unicode_buffer(32768)
            for index in range(count):
                if shell32.DragQueryFileW(drop, index, buffer, 32768):
                    paths.append(buffer.value)
            if paths:
                return {"kind": "files", "paths": paths}

        png_format = user32.RegisterClipboardFormatW("PNG")
        if png_format:
            raw = read_bytes(png_format)
            if raw:
                data = _trim_png(raw)
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    return {"kind": "image", "data": data}
        dib = read_bytes(8)  # CF_DIB
        if dib:
            png = _dib_to_png(dib)
            if png:
                return {"kind": "image", "data": png}

        text_handle = handle_of(13)  # CF_UNICODETEXT
        if text_handle:
            pointer = kernel32.GlobalLock(text_handle)
            if pointer:
                try:
                    text = ctypes.wstring_at(pointer)
                finally:
                    kernel32.GlobalUnlock(text_handle)
                if text and text.strip():
                    return {"kind": "text", "text": text}
        return None
    finally:
        ctypes.windll.user32.CloseClipboard()


def _register_pasted(conn, source_id: str, target: Path) -> dict:
    scanner.sync_paths(conn, source_id, [str(target)])
    location = conn.execute(
        "SELECT location_id FROM asset_locations WHERE source_id = ? AND path = ?",
        (source_id, str(target)),
    ).fetchone()
    conn.commit()
    return {
        "name": target.name,
        "source_path": str(target),
        "inbox_path": str(target),
        "status": "collected",
        "message": "已从剪贴板收下",
        "location_id": location["location_id"] if location else None,
    }


def paste(conn) -> dict:
    """把剪贴板里的文本、图片或文件收进收件箱（仍由用户勾选后入库）。"""
    payload = _read_clipboard()
    if payload is None:
        raise ValueError("剪贴板里没有可粘贴的文本、图片或文件")
    if payload["kind"] == "files":
        result = collect(conn, payload["paths"])
        result["kind"] = "files"
        return result

    source = ensure_inbox(conn)
    root = inbox_root()
    # 毫秒级时间戳：同一秒内连续粘贴也不会撞名（不再依赖 -1/-2 后缀）。
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    if payload["kind"] == "text":
        target = _unique_target(root, f"粘贴内容-{stamp}.md")
        target.write_text(payload["text"], encoding="utf-8")
        kind = "text"
    else:
        target = _unique_target(root, f"粘贴图片-{stamp}.png")
        target.write_bytes(payload["data"])
        kind = "image"
    item = _register_pasted(conn, source["source_id"], target)
    _schedule_immediate_parse(source["source_id"])
    return {
        "kind": kind,
        "source_id": source["source_id"],
        "inbox": str(root),
        "collected": 1,
        "items": [item],
    }
