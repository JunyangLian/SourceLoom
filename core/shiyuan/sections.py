"""文档层级：从已解析 chunk 恢复 Document–Section–Chunk 结构（Task 16）。

不重新解析原文：按当前版本的 chunk 顺序扫描标题行，把连续 chunk 归入同一
Section；表格类文件按工作表分组，PPTX 按页分组。所有定位信息（页码、工作表、
字符区间）来自现有 chunk 字段。

标题识别保持保守：只认 Markdown ATX、中文「第X章/节」、中文序号「一、」
和短编号标题；表格行、长句、结果性数字行不作为标题，避免把数据表切成
几百个假章节。
"""

from __future__ import annotations

import hashlib
import re
import sqlite3

from . import store

MAX_TITLE = 80
SHEET_EXTS = {"xlsx", "xls", "xlsm", "ods", "csv", "tsv"}
PAGE_EXTS = {"pptx", "pptm", "odp"}

_ATX = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_CHAPTER = re.compile(r"^第[一二三四五六七八九十百零〇\d]{1,6}[章节篇部]\s*[、.．:：]?\s*(.{0,60})$")
_CN_ENUM = re.compile(r"^[一二三四五六七八九十]{1,3}[、.．]\s*(.{1,60})$")
_NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})[、.．\s]\s*([^\d\s|].{0,60})$")
_SENTENCE_END = ("。", "；", "，", ",", ";", "！", "？", "!", "?")


def _clean_title(value: str) -> str:
    return " ".join((value or "").split())[:MAX_TITLE]


def detect_heading(text: str) -> tuple[int, str] | None:
    """返回 (level, title)；不是标题返回 None。只看前 5 个非空行。"""
    lines = [line.strip() for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    for line in lines[:5]:
        if len(line) > MAX_TITLE or "|" in line:
            continue
        match = _ATX.match(line)
        if match:
            return len(match.group(1)), _clean_title(match.group(2))
        match = _CHAPTER.match(line)
        if match and not line.endswith(_SENTENCE_END):
            return 1, _clean_title(match.group(1) or line)
        match = _CN_ENUM.match(line)
        if match and not line.endswith(_SENTENCE_END):
            return 1, _clean_title(match.group(1) or line)
        match = _NUMBERED.match(line)
        if match:
            body = match.group(2).strip()
            number = match.group(1)
            # 纯数字/小数点密集的行更像数据，而不是标题。
            if len(body) < 2 or not re.search(r"[A-Za-z\u4e00-\u9fff]", body):
                continue
            if number.count(".") > 2:
                continue
            if body.endswith(_SENTENCE_END):
                continue
            return min(6, number.count(".") + 1), _clean_title(body)
    return None


def _section_id(version_id: str, ordinal: int, title: str) -> str:
    """稳定 ID：版本 + 序号 + 标题；同一内容重建不会改变。"""
    digest = hashlib.sha1(
        f"{version_id}|{ordinal}|{title}".encode("utf-8")).hexdigest()[:16]
    return f"sec_{digest}"


def _current_ext(conn: sqlite3.Connection, version_id: str) -> str:
    row = conn.execute(
        "SELECT l.ext FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE v.version_id = ?", (version_id,)).fetchone()
    return (row["ext"] or "").lower() if row else ""


def rebuild_version(conn: sqlite3.Connection, version_id: str,
                    force: bool = False) -> dict:
    """为单个内容版本建立 Section 与 chunk 映射。

    默认已存在则跳过；解析产物变化（L1 完成、OCR 追加）时传 force=True 重建。
    """
    existing = conn.execute(
        "SELECT COUNT(*) FROM document_sections WHERE version_id = ?",
        (version_id,)).fetchone()[0]
    if existing and not force:
        return {"skipped": True, "sections": int(existing)}
    if existing:
        purge_version(conn, version_id)
    rows = conn.execute(
        "SELECT chunk_id, text, page, sheet, ordinal FROM chunks"
        " WHERE version_id = ?"
        " ORDER BY COALESCE(page, 0), COALESCE(sheet, ''), ordinal",
        (version_id,)).fetchall()
    if not rows:
        return {"skipped": True, "sections": 0}

    ext = _current_ext(conn, version_id)
    # 表格按工作表、PPT 按页；其余文档按标题行。这样不会把一张数据表切成
    # 上百个「伪章节」，同时保留页码/工作表定位。
    group_by_sheet = ext in SHEET_EXTS or any(row["sheet"] for row in rows)
    group_by_page = ext in PAGE_EXTS
    sections: list[dict] = []
    mapping: list[tuple[str, str, int]] = []
    stack: list[tuple[int, str]] = []
    current: dict | None = None

    def start_section(level: int, title: str, row) -> dict:
        nonlocal current
        ordinal = len(sections)
        section = {
            "section_id": _section_id(version_id, ordinal, title),
            "version_id": version_id,
            "asset_id": "",
            "parent_section_id": None,
            "title": title,
            "level": max(0, min(level, 6)),
            "ordinal": ordinal,
            "page_start": row["page"],
            "page_end": row["page"],
            "sheet": row["sheet"],
            "chunk_count": 0,
        }
        while stack and stack[-1][0] >= section["level"]:
            stack.pop()
        section["parent_section_id"] = stack[-1][1] if stack else None
        stack.append((section["level"], section["section_id"]))
        sections.append(section)
        current = section
        return section

    for row in rows:
        if group_by_sheet:
            key = row["sheet"] or "正文"
            if current is None or current.get("group_key") != key:
                current = None
                start_section(1, str(key), row)
                current["group_key"] = key
        elif group_by_page:
            key = row["page"]
            if current is None or current.get("group_key") != key:
                current = None
                start_section(1, f"第 {key} 页" if key else "正文", row)
                current["group_key"] = key
        else:
            heading = detect_heading(row["text"])
            if heading is not None:
                current = None
                start_section(heading[0], heading[1], row)
            elif current is None:
                start_section(0, "正文", row)
        section = current
        section["chunk_count"] += 1
        if row["page"] is not None:
            section["page_start"] = (min(section["page_start"], row["page"])
                                     if section["page_start"] is not None else row["page"])
            section["page_end"] = (max(section["page_end"], row["page"])
                                   if section["page_end"] is not None else row["page"])
        mapping.append((row["chunk_id"], section["section_id"], section["ordinal"]))

    asset_id = conn.execute(
        "SELECT asset_id FROM content_versions WHERE version_id = ?",
        (version_id,)).fetchone()
    asset_value = asset_id["asset_id"] if asset_id else ""
    built_at = store.now_iso()
    conn.executemany(
        "INSERT INTO document_sections (section_id, version_id, asset_id,"
        " parent_section_id, title, level, ordinal, page_start, page_end, sheet,"
        " chunk_count, built_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (section_id) DO UPDATE SET"
        " version_id = EXCLUDED.version_id, asset_id = EXCLUDED.asset_id,"
        " parent_section_id = EXCLUDED.parent_section_id, title = EXCLUDED.title,"
        " level = EXCLUDED.level, ordinal = EXCLUDED.ordinal,"
        " page_start = EXCLUDED.page_start, page_end = EXCLUDED.page_end,"
        " sheet = EXCLUDED.sheet, chunk_count = EXCLUDED.chunk_count,"
        " built_at = EXCLUDED.built_at",
        [(section["section_id"], section["version_id"], asset_value,
          section["parent_section_id"], section["title"], section["level"],
          section["ordinal"], section["page_start"], section["page_end"],
          section["sheet"], section["chunk_count"], built_at)
         for section in sections])
    conn.executemany(
        "INSERT INTO chunk_sections (chunk_id, section_id, section_ordinal)"
        " VALUES (?, ?, ?)"
        " ON CONFLICT (chunk_id) DO UPDATE SET"
        " section_id = EXCLUDED.section_id,"
        " section_ordinal = EXCLUDED.section_ordinal", mapping)
    return {"skipped": False, "sections": len(sections), "chunks": len(mapping)}


def purge_version(conn: sqlite3.Connection, version_id: str) -> None:
    conn.execute(
        "DELETE FROM chunk_sections WHERE section_id IN"
        " (SELECT section_id FROM document_sections WHERE version_id = ?)",
        (version_id,))
    conn.execute("DELETE FROM document_sections WHERE version_id = ?", (version_id,))


def rebuild_missing(conn: sqlite3.Connection, *, limit: int = 0,
                    progress=None) -> dict:
    """为升级前已有 chunk 但尚无层级的版本补建 Section。"""
    versions = [row["version_id"] for row in conn.execute(
        "SELECT v.version_id FROM content_versions v"
        " WHERE EXISTS (SELECT 1 FROM chunks c WHERE c.version_id = v.version_id)"
        " AND NOT EXISTS (SELECT 1 FROM document_sections s"
        "  WHERE s.version_id = v.version_id)"
        " ORDER BY v.observed_at")]
    if limit:
        versions = versions[:limit]
    totals = {"versions": 0, "sections": 0, "chunks": 0}
    for index, version_id in enumerate(versions, start=1):
        result = rebuild_version(conn, version_id, force=False)
        conn.commit()
        totals["versions"] += 1
        totals["sections"] += result.get("sections", 0)
        totals["chunks"] += result.get("chunks", 0)
        if progress is not None and (index % 200 == 0 or index == len(versions)):
            progress(index, len(versions), totals)
    return totals


def sections_for_chunks(conn: sqlite3.Connection,
                        chunk_ids: list[str]) -> dict[str, dict]:
    """批量取 chunk 所属章节。"""
    result: dict[str, dict] = {}
    for start in range(0, len(chunk_ids), 500):
        batch = chunk_ids[start:start + 500]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        for row in conn.execute(
                "SELECT cs.chunk_id, s.section_id, s.title, s.level,"
                " s.parent_section_id, s.ordinal AS section_ordinal,"
                " c.version_id, c.ordinal AS chunk_ordinal"
                " FROM chunk_sections cs"
                " JOIN document_sections s ON s.section_id = cs.section_id"
                " JOIN chunks c ON c.chunk_id = cs.chunk_id"
                f" WHERE cs.chunk_id IN ({marks})", batch):
            result[row["chunk_id"]] = {
                "section_id": row["section_id"],
                "section_title": row["title"],
                "section_level": int(row["level"]),
                "parent_section_id": row["parent_section_id"],
                "section_ordinal": int(row["section_ordinal"]),
                "version_id": row["version_id"],
                "chunk_ordinal": int(row["chunk_ordinal"]),
            }
    return result


def contexts_for(conn: sqlite3.Connection, chunk_ids: list[str],
                 radius: int = 1) -> dict[str, str]:
    """返回每个 chunk 在其章节内的邻近上下文（前后各 radius 个 chunk）。"""
    owners = sections_for_chunks(conn, chunk_ids)
    if not owners:
        return {}
    # 只读目标 chunk 前后各 radius 条，而不是把整章正文都取出来：
    # 大表格/长报告可能整篇只有一章，旧写法每次要拉取数万条 chunk。
    # chunk 在同一版本内按 ordinal 连续，章节是连续区间，因此窗口查询
    # 只需 (version_id, ordinal) 范围 + 章节归属校验。
    contexts: dict[str, str] = {}
    for chunk_id, info in owners.items():
        ordinal = int(info["chunk_ordinal"])
        rows = conn.execute(
            "SELECT c.chunk_id, c.text FROM chunks c"
            " WHERE c.version_id = ? AND c.ordinal BETWEEN ? AND ?"
            " AND EXISTS (SELECT 1 FROM chunk_sections cs"
            "             WHERE cs.chunk_id = c.chunk_id AND cs.section_id = ?)"
            " ORDER BY c.ordinal",
            (info["version_id"], max(0, ordinal - radius), ordinal + radius,
             info["section_id"])).fetchall()
        texts = [row["text"] or "" for row in rows]
        if not texts:
            continue
        contexts[chunk_id] = " ".join("\n".join(texts).split())[:1200]
    return contexts
