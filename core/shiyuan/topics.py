"""文档级轻量主题索引（Task 17）。

不依赖模型：
- 文件夹主题：同一目录下 >= 2 份可用文档，按目录层级建立父子关系；
- 主题词：从文件名与章节标题抽取 CJK 词/ASCII 词，文档频次 >= 3 才成为主题；
- 家族主题：复用已有文档家族（>= 2 个版本）。

主题 ID 由「类型 + 规范化键」哈希得到，成员变化不会改变 ID。
主题只用于覆盖查询与代表性资料，不改变检索排序。
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import PurePath

from . import families, projects, store

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,12}")
ASCII = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}")
MIN_FOLDER_DOCS = 2
MIN_TERM_DF = 3
MAX_TERM_TOPICS = 300
MAX_REPRESENTATIVES = 3
_STOP_TERMS = {
    "数据", "结果", "文件", "文档", "报告", "记录", "表格", "图片", "分析", "统计",
    "实验", "论文", "版本", "副本", "备份", "整理", "最终", "最新", "新建", "未命名",
    "result", "results", "data", "file", "files", "report", "table", "final",
    "copy", "backup", "test", "output", "input", "readme", "index", "main",
}


def topic_id(kind: str, key: str) -> str:
    digest = hashlib.sha1(f"{kind}|{key}".encode("utf-8")).hexdigest()[:16]
    return f"top_{digest}"


def terms_of(text: str) -> list[str]:
    """抽取主题词：CJK 连续 2–12 字、ASCII 3 字符以上；去掉版本/日期与通用词。"""
    cleaned = (text or "").lower()
    for word in families._MARKER_WORDS:  # noqa: SLF001 - 复用同一套版本标记
        cleaned = cleaned.replace(word, " ")
    values: list[str] = []
    for run in CJK.findall(cleaned):
        # 没有分词器：把连续中文切成 2–6 字候选，靠文档频次筛出真正的主题词。
        for size in range(2, min(6, len(run)) + 1):
            for start in range(0, len(run) - size + 1):
                value = run[start:start + size]
                if value not in _STOP_TERMS:
                    values.append(value)
    for value in ASCII.findall(cleaned):
        if value.lower() not in _STOP_TERMS:
            values.append(value.lower())
    return values


def _folder_parts(path: str) -> list[str]:
    normalized = (path or "").replace("/", "\\")
    parts = [part for part in normalized.split("\\") if part]
    return parts[:-1]  # 去掉文件名


def _documents(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT l.asset_id, MIN(l.path) AS path, MIN(l.ext) AS ext,"
        " (SELECT COUNT(*) FROM chunks c WHERE c.asset_id = l.asset_id) AS chunks"
        " FROM asset_locations l"
        " JOIN sources s ON s.source_id = l.source_id"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'"
        " GROUP BY l.asset_id"
    ).fetchall()
    return [{"asset_id": row["asset_id"], "path": row["path"],
             "ext": (row["ext"] or "").lower(), "chunks": int(row["chunks"] or 0)}
            for row in rows]


def _section_titles(conn: sqlite3.Connection) -> dict[str, list[str]]:
    rows = conn.execute(
        "SELECT s.asset_id, s.title FROM document_sections s"
        " JOIN content_versions v ON v.version_id = s.version_id AND v.is_current = 1"
    ).fetchall()
    titles: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        titles[row["asset_id"]].append(row["title"] or "")
    return titles


def rebuild(conn: sqlite3.Connection) -> dict:
    """全量重建主题索引。主题 ID 稳定，成员按当前可用文档重算。"""
    docs = _documents(conn)
    titles = _section_titles(conn)
    built_at = store.now_iso()
    topics: dict[str, dict] = {}
    members: dict[str, dict[str, float]] = defaultdict(dict)

    # 1) 文件夹主题：目录 -> 文档；父子按目录深度。
    folders: dict[str, list[dict]] = defaultdict(list)
    for doc in docs:
        parts = _folder_parts(doc["path"])
        if not parts:
            continue
        folders["\\".join(parts).lower()].append(doc)
    folder_topics: dict[str, str] = {}
    for key in sorted(folders):
        if len(folders[key]) < MIN_FOLDER_DOCS:
            continue
        label = PurePath(key).name or key
        tid = topic_id("folder", key)
        folder_topics[key] = tid
        parent = None
        parent_key = "\\".join(key.split("\\")[:-1])
        while parent_key:
            parent = folder_topics.get(parent_key)
            if parent:
                break
            parent_key = "\\".join(parent_key.split("\\")[:-1])
        topics[tid] = {
            "topic_id": tid, "label": label, "kind": "folder",
            "parent_topic_id": parent, "doc_count": len(folders[key]),
            "built_at": built_at,
        }
        for doc in folders[key]:
            members[tid][doc["asset_id"]] = 1.0

    # 2) 主题词：文件名 + 章节标题；文档频次达到阈值的词成为主题。
    doc_terms: dict[str, Counter] = {}
    for doc in docs:
        counter: Counter = Counter()
        name = PurePath((doc["path"] or "").replace("/", "\\")).stem
        counter.update(terms_of(name))
        for title in titles.get(doc["asset_id"], []):
            counter.update(terms_of(title))
        doc_terms[doc["asset_id"]] = counter
    document_frequency: Counter = Counter()
    for counter in doc_terms.values():
        document_frequency.update(counter.keys())
    ranked = sorted(
        ((term, count) for term, count in document_frequency.items()
         if count >= MIN_TERM_DF),
        key=lambda item: (-item[1], item[0]),
    )[:MAX_TERM_TOPICS]
    for term, count in ranked:
        tid = topic_id("term", term)
        topics[tid] = {
            "topic_id": tid, "label": term, "kind": "term",
            "parent_topic_id": None, "doc_count": count, "built_at": built_at,
        }
        for asset_id, counter in doc_terms.items():
            if counter.get(term):
                members[tid][asset_id] = float(counter[term])

    # 3) 家族主题：复用版本家族，成员为家族内资产。
    available_assets = {doc["asset_id"] for doc in docs}
    for row in conn.execute(
            "SELECT family_id, COUNT(*) AS n FROM document_family_members"
            " GROUP BY family_id HAVING COUNT(*) >= 2"):
        title = conn.execute(
            "SELECT MIN(l.path) AS path FROM document_family_members m"
            " JOIN asset_locations l ON l.asset_id = m.asset_id"
            " WHERE m.family_id = ?", (row["family_id"],)).fetchone()
        label = PurePath((title["path"] or "").replace("/", "\\")).stem if title else ""
        tid = topic_id("family", row["family_id"])
        family_assets = [
            member["asset_id"] for member in conn.execute(
                "SELECT asset_id FROM document_family_members WHERE family_id = ?",
                (row["family_id"],))
            if member["asset_id"] in available_assets
        ]
        if len(family_assets) < 2:
            continue
        topics[tid] = {
            "topic_id": tid, "label": label or row["family_id"], "kind": "family",
            "parent_topic_id": None, "doc_count": len(family_assets),
            "built_at": built_at,
        }
        for asset_id in family_assets:
            members[tid][asset_id] = 1.0

    # 代表性资料：主题内权重最高、正文最完整的 3 份文档。
    chunk_counts = {doc["asset_id"]: doc["chunks"] for doc in docs}
    representatives: dict[str, set[str]] = {}
    for tid, weights in members.items():
        ordered = sorted(
            weights,
            key=lambda asset_id: (-weights[asset_id], -chunk_counts.get(asset_id, 0),
                                  asset_id),
        )[:MAX_REPRESENTATIVES]
        representatives[tid] = set(ordered)

    conn.execute("DELETE FROM topic_documents")
    conn.execute("DELETE FROM document_topics")
    conn.executemany(
        "INSERT INTO document_topics (topic_id, label, kind, parent_topic_id,"
        " doc_count, built_at) VALUES (?, ?, ?, ?, ?, ?)",
        [(t["topic_id"], t["label"], t["kind"], t["parent_topic_id"],
          t["doc_count"], t["built_at"]) for t in topics.values()])
    rows = []
    for tid, weights in members.items():
        if not weights:
            continue
        for asset_id, weight in weights.items():
            rows.append((tid, asset_id, weight,
                         1 if asset_id in representatives.get(tid, set()) else 0))
    conn.executemany(
        "INSERT INTO topic_documents (topic_id, asset_id, weight, is_representative)"
        " VALUES (?, ?, ?, ?)", rows)
    conn.commit()
    return {"topics": len(topics), "documents": len(docs), "links": len(rows),
            "by_kind": dict(Counter(t["kind"] for t in topics.values()))}


def _scope_assets(conn: sqlite3.Connection, project_id: str | None) -> set[str] | None:
    if not project_id:
        return None
    return projects.asset_filter(conn, project_id, "expanded")[0]


def search(conn: sqlite3.Connection, query: str, *, limit: int = 10,
           project_id: str | None = None) -> dict:
    """按主题标签做词面匹配；scope 只影响返回的计数与代表资料。"""
    allowed = _scope_assets(conn, project_id)
    terms = terms_of(query)
    rows = conn.execute(
        "SELECT topic_id, label, kind, parent_topic_id, doc_count"
        " FROM document_topics").fetchall()
    scored: list[tuple[float, sqlite3.Row, list[str]]] = []
    for row in rows:
        label = (row["label"] or "").lower()
        matched = [term for term in terms if term in label or label in term]
        if not matched and terms:
            continue
        score = sum(2 + len(term) for term in matched) + math.log2(1 + row["doc_count"])
        scored.append((score, row, matched))
    scored.sort(key=lambda item: (-item[0], item[1]["topic_id"]))
    items = []
    for score, row, matched in scored[: max(1, min(limit, 50))]:
        members = conn.execute(
            "SELECT td.asset_id, td.is_representative, l.path"
            " FROM topic_documents td"
            " JOIN asset_locations l ON l.asset_id = td.asset_id"
            " WHERE td.topic_id = ? ORDER BY td.weight DESC, l.path",
            (row["topic_id"],)).fetchall()
        visible = [member for member in members
                   if allowed is None or member["asset_id"] in allowed]
        representatives = [
            {"asset_id": member["asset_id"], "path": member["path"]}
            for member in visible if member["is_representative"]][:MAX_REPRESENTATIVES]
        items.append({
            "topic_id": row["topic_id"],
            "label": row["label"],
            "kind": row["kind"],
            "parent_topic_id": row["parent_topic_id"],
            "doc_count": row["doc_count"],
            "in_scope_count": len(visible),
            "matched_terms": matched,
            "representatives": representatives,
            "score": round(score, 3),
        })
    return {
        "query": query,
        "terms": terms,
        "total": len(scored),
        "returned": len(items),
        "scope": {"project_id": project_id, "used": "expanded" if project_id else "global"},
        "coverage": "topic_labels_only",
        "items": items,
    }


def get_topic(conn: sqlite3.Connection, topic_id_value: str, *,
              project_id: str | None = None, limit: int = 50) -> dict:
    row = conn.execute(
        "SELECT * FROM document_topics WHERE topic_id = ?",
        (topic_id_value,)).fetchone()
    if row is None:
        raise KeyError(topic_id_value)
    allowed = _scope_assets(conn, project_id)
    members = conn.execute(
        "SELECT td.asset_id, td.weight, td.is_representative, l.path, l.ext"
        " FROM topic_documents td"
        " JOIN asset_locations l ON l.asset_id = td.asset_id"
        " WHERE td.topic_id = ? ORDER BY td.is_representative DESC, td.weight DESC,"
        " l.path LIMIT ?", (topic_id_value, max(1, min(limit, 200)))).fetchall()
    visible = [member for member in members
               if allowed is None or member["asset_id"] in allowed]
    return {
        "topic": {
            "topic_id": row["topic_id"], "label": row["label"], "kind": row["kind"],
            "parent_topic_id": row["parent_topic_id"], "doc_count": row["doc_count"],
            "built_at": row["built_at"],
        },
        "in_scope_count": len(visible),
        "scope": {"project_id": project_id, "used": "expanded" if project_id else "global"},
        "documents": [
            {"asset_id": member["asset_id"], "path": member["path"],
             "ext": member["ext"], "weight": round(member["weight"], 3),
             "representative": bool(member["is_representative"])}
            for member in visible
        ],
    }


def coverage(conn: sqlite3.Connection) -> dict:
    docs = conn.execute(
        "SELECT COUNT(DISTINCT l.asset_id) FROM asset_locations l"
        " JOIN sources s ON s.source_id = l.source_id"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'").fetchone()[0]
    covered = conn.execute(
        "SELECT COUNT(DISTINCT td.asset_id) FROM topic_documents td").fetchone()[0]
    by_kind = {
        row["kind"]: int(row["n"])
        for row in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM document_topics GROUP BY kind")
    }
    return {
        "documents": int(docs),
        "documents_with_topic": int(covered),
        "coverage": round(covered / docs, 4) if docs else 0.0,
        "topics": sum(by_kind.values()),
        "by_kind": by_kind,
        "scope": "current_available_versions",
    }
