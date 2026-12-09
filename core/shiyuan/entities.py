"""确定性实体与共现关系索引（Task 18）。

不调用模型：
- 编号：PRJNA / SAMN / SRR / ERR / DRR / CRA / GCA_ / GCF_；
- 版本号、染色体编号；
- 拉丁学名（正文中的 Genus species）；
- 文件名与章节标题中的 ASCII 编号（JL1/AQ01/fus2）与中文主题词。

每个实体保存规范化键、别名与原文提及（chunk、页码、章节、字符偏移）；
同一章节内共同出现的实体建立无向共现关系（带权重与样例证据）。
遍历深度与邻居数都有上限，所有查询都支持项目范围过滤。
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from collections import defaultdict
from pathlib import PurePath

from . import projects, store

ACCESSION = re.compile(
    r"(?<![A-Za-z0-9_])((?:PRJ[A-Z]{2}|SAM[A-Z]|SRR|ERR|DRR|CRA)\d{4,}"
    r"|GC[AF]_\d+(?:\.\d+)?)(?![A-Za-z0-9_])", re.IGNORECASE)
VERSION = re.compile(r"(?<![A-Za-z0-9_])v(\d+\.\d+(?:\.\d+)?)(?![0-9])", re.IGNORECASE)
CHROM = re.compile(r"(?<![A-Za-z0-9_])chr(\d{1,2})(?![0-9])", re.IGNORECASE)
LATIN = re.compile(r"\b([A-Z][a-z]{2,})\s+([a-z]{2,})\b")
CODE_BODY = re.compile(r"(?<![A-Za-z0-9_])([A-Z]{2,4}\d{1,4})(?![A-Za-z0-9_])")
CODE_NAME = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,4}[-_]?\d{1,4}[a-z]?)(?![A-Za-z0-9])")
CJK_TERM = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,10}")

KIND_ORDER = {"identifier": 0, "latin": 1, "code": 2, "chrom": 3,
              "version": 4, "term": 5}
KIND_LABEL = {"identifier": "编号", "latin": "学名", "code": "代码",
              "chrom": "染色体", "version": "版本", "term": "主题词"}
MAX_ENTITIES_PER_CHUNK = 20
MAX_RELATION_ENTITIES = 8
MAX_MENTIONS = 200
MAX_TRAVERSAL_NODES = 40

_LATIN_STOP = {
    "the", "this", "that", "these", "those", "figure", "fig", "table", "chapter",
    "section", "method", "methods", "result", "results", "sample", "samples",
    "data", "dataset", "analysis", "genome", "gene", "genes", "protein", "species",
    "supplementary", "note", "notes", "appendix", "abstract", "introduction",
    "improved", "complete", "rapid", "high", "quality", "draft", "novel", "new",
    "based", "using", "comparative", "genomic", "whole", "first", "two", "three",
    "chromosome", "chromosomes", "assembly", "assemblies", "annotation",
    "development", "characterization", "identification", "sequence", "sequences",
    "structure", "structures", "molecular", "genetic", "diversity", "population",
    "review", "overview", "current", "future", "recent", "different", "multiple",
    "single", "large", "small", "major", "minor", "additional", "further",
}
_TERM_STOP = {
    "数据", "结果", "文件", "文档", "报告", "记录", "表格", "图片", "分析", "统计",
    "实验", "论文", "版本", "副本", "备份", "整理", "最终", "最新", "新建", "未命名",
    "图表", "材料", "方法", "讨论", "附录", "正文", "封面", "目录", "摘要",
}


def entity_id(kind: str, canonical: str) -> str:
    digest = hashlib.sha1(f"{kind}|{canonical}".encode("utf-8")).hexdigest()[:16]
    return f"ent_{digest}"


def _normalize_accession(value: str) -> str:
    return value.upper().replace(" ", "")


def _normalize_code(value: str) -> str:
    return re.sub(r"[\s\-_]+", "", value).upper()


def _normalize_latin(genus: str, species: str) -> str:
    return f"{genus.lower()} {species.lower()}"


def extract_entities(text: str, *, include_terms: bool = False,
                     include_latin: bool = True,
                     latin_allow: set[str] | None = None
                     ) -> list[tuple[str, str, str, int]]:
    """返回 (kind, canonical, display, offset) 列表；同种同键只保留首次出现。"""
    found: dict[tuple[str, str], tuple[str, str, str, int]] = {}
    if not text:
        return []
    for match in ACCESSION.finditer(text):
        value = _normalize_accession(match.group(1))
        found.setdefault(("identifier", value),
                         ("identifier", value, match.group(1), match.start()))
    for match in VERSION.finditer(text):
        value = f"v{match.group(1).lower()}"
        found.setdefault(("version", value),
                         ("version", value, match.group(0), match.start()))
    for match in CHROM.finditer(text):
        number = int(match.group(1))
        value = f"chr{number:02d}"
        found.setdefault(("chrom", value),
                         ("chrom", value, match.group(0), match.start()))
    for match in CODE_BODY.finditer(text):
        value = _normalize_code(match.group(1))
        if re.fullmatch(r"(19|20)\d{2}", value):
            continue
        found.setdefault(("code", value),
                         ("code", value, match.group(1), match.start()))
    if include_latin:
        for match in LATIN.finditer(text):
            genus, species = match.group(1), match.group(2)
            if genus.lower() in _LATIN_STOP or species.lower() in _LATIN_STOP:
                continue
            value = _normalize_latin(genus, species)
            if latin_allow is not None and value not in latin_allow:
                continue
            found.setdefault(("latin", value),
                             ("latin", value, match.group(0), match.start()))
    if include_terms:
        for match in CJK_TERM.finditer(text):
            value = match.group(0)
            if value in _TERM_STOP:
                continue
            found.setdefault(("term", value),
                             ("term", value, value, match.start()))
    return list(found.values())


def extract_from_name(name: str) -> list[tuple[str, str, str, int]]:
    """文件名：编号/版本/染色体/学名，以及 ASCII 编号与中文主题词。"""
    stem = PurePath((name or "").replace("/", "\\")).stem
    # 文件名常用下划线连接学名（Siganus_fuscescens），先还原成空格再匹配。
    spaced = re.sub(r"[_\-]+", " ", stem)
    found = extract_entities(spaced, include_terms=True)
    seen = {(kind, canonical) for kind, canonical, _, _ in found}
    for match in CODE_NAME.finditer(stem):
        raw = match.group(1)
        value = _normalize_code(raw)
        if re.fullmatch(r"(19|20)\d{2}", value) or value.startswith("V") and "." in raw:
            continue
        key = ("code", value)
        if key in seen:
            continue
        seen.add(key)
        found.append(("code", value, raw, match.start()))
    return found


def _aliases(kind: str, canonical: str) -> list[str]:
    values = {canonical, canonical.lower()}
    if kind == "latin":
        values.add(canonical.replace(" ", "_"))
    elif kind in {"identifier", "code"}:
        values.add(canonical.replace("_", "").replace("-", ""))
    elif kind == "chrom":
        values.add(canonical.replace("chr0", "chr"))
    return sorted(values)


def _scope_assets(conn: sqlite3.Connection, project_id: str | None) -> set[str] | None:
    if not project_id:
        return None
    return projects.asset_filter(conn, project_id, "expanded")[0]


def _asset_paths(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        row["asset_id"]: row["path"]
        for row in conn.execute(
            "SELECT l.asset_id, MIN(l.path) AS path FROM asset_locations l"
            " JOIN sources s ON s.source_id = l.source_id"
            " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'"
            " GROUP BY l.asset_id")
    }


def rebuild(conn: sqlite3.Connection, *, progress=None) -> dict:
    """全量重建实体、别名、提及与章节级共现关系。"""
    paths = _asset_paths(conn)
    total_assets = conn.execute(
        "SELECT COUNT(DISTINCT c.asset_id) FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = c.asset_id"
        " JOIN sources s ON s.source_id = l.source_id"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'").fetchone()[0]
    built_at = store.now_iso()
    # 学名可信集：文件名里的学名 + 正文中至少出现在 5 份文档的拉丁二元组。
    # 正文里的英文大写短语（Improved chromosome）很常见，不能全部当实体。
    trusted_latin: set[str] = set()
    for path in paths.values():
        for kind, canonical, _display, _offset in extract_from_name(
                PurePath((path or "").replace("/", "\\")).name):
            if kind == "latin":
                trusted_latin.add(canonical)
    latin_docs: dict[str, set[str]] = defaultdict(set)
    current = None
    pairs: set[str] = set()
    for row in conn.execute(
            "SELECT c.asset_id, c.text FROM chunks c"
            " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
            " JOIN asset_locations l ON l.asset_id = c.asset_id"
            " JOIN sources s ON s.source_id = l.source_id"
            " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'"
            " ORDER BY c.asset_id"):
        if current is not None and row["asset_id"] != current:
            for pair in pairs:
                latin_docs[pair].add(current)
            pairs = set()
        current = row["asset_id"]
        for match in LATIN.finditer(row["text"] or ""):
            genus, species = match.group(1), match.group(2)
            if genus.lower() in _LATIN_STOP or species.lower() in _LATIN_STOP:
                continue
            pairs.add(_normalize_latin(genus, species))
    if current is not None:
        for pair in pairs:
            latin_docs[pair].add(current)
    latin_allow = trusted_latin | {
        pair for pair, documents in latin_docs.items() if len(documents) >= 5
    }
    stats: dict[str, dict] = {}
    doc_seen: dict[str, set[str]] = defaultdict(set)
    relations: dict[tuple[str, str], dict] = {}
    current_asset = None
    chunk_rows: list[sqlite3.Row] = []
    assets_done = 0

    def register(kind: str, canonical: str, display: str) -> str:
        eid = entity_id(kind, canonical)
        item = stats.get(eid)
        if item is None:
            item = stats[eid] = {"kind": kind, "canonical": canonical,
                                 "display": display, "mentions": 0, "docs": 0}
        elif len(display) > len(item["display"]):
            item["display"] = display
        return eid

    def process_asset(rows: list[sqlite3.Row]) -> None:
        nonlocal assets_done
        asset_id = rows[0]["asset_id"]
        mentions: dict[tuple[str, str], dict] = {}
        section_entities: dict[str, dict[str, str]] = defaultdict(dict)
        asset_entities: set[str] = set()
        name_entities = extract_from_name(PurePath(
            (paths.get(asset_id) or "").replace("/", "\\")).name)
        for kind, canonical, display, _offset in name_entities:
            eid = register(kind, canonical, display)
            asset_entities.add(eid)
        for row in rows:
            extracted = extract_entities(row["text"] or "",
                                         include_terms=False, include_latin=True,
                                         latin_allow=latin_allow)
            picked: list[tuple[str, str, str, int, str]] = []
            for kind, canonical, display, offset in extracted:
                eid = register(kind, canonical, display)
                picked.append((kind, canonical, display, offset, eid))
            picked.sort(key=lambda item: KIND_ORDER.get(item[0], 9))
            for kind, canonical, display, offset, eid in picked[:MAX_ENTITIES_PER_CHUNK]:
                mentions.setdefault((eid, row["chunk_id"]), {
                    "entity_id": eid, "asset_id": asset_id,
                    "chunk_id": row["chunk_id"], "page": row["page"],
                    "section_id": row["section_id"], "char_offset": offset,
                })
                asset_entities.add(eid)
                section_key = row["section_id"] or f"chunk:{row['chunk_id']}"
                section_entities[section_key].setdefault(eid, kind)
        for entity_key, values in mentions.items():
            stats[entity_key[0]]["mentions"] += 1
        for eid in asset_entities:
            stats[eid]["docs"] += 1
        conn.executemany(
            "INSERT INTO doc_entity_mentions (entity_id, asset_id, chunk_id,"
            " page, section_id, char_offset) VALUES (?, ?, ?, ?, ?, ?)",
            [(value["entity_id"], value["asset_id"], value["chunk_id"],
              value["page"], value["section_id"], value["char_offset"])
             for value in mentions.values()])
        # 章节内共现：优先编号/学名/代码，最多 8 个实体，避免主题词两两爆炸。
        for section_key, entities in section_entities.items():
            ordered = sorted(
                entities.items(),
                key=lambda item: (KIND_ORDER.get(item[1], 9), item[0]))
            selected = [eid for eid, _kind in ordered[:MAX_RELATION_ENTITIES]]
            selected.sort()
            for index, left in enumerate(selected):
                for right in selected[index + 1:]:
                    key = (left, right)
                    record = relations.get(key)
                    if record is None:
                        record = relations[key] = {
                            "weight": 0, "docs": 0,
                            "sample_chunk_id": rows[0]["chunk_id"],
                        }
                    record["weight"] += 1
        # 每份文档的关系 doc_count 只加一次，避免章节多的文档重复计数。
        pair_seen: set[tuple[str, str]] = set()
        for entities in section_entities.values():
            ordered = sorted(entities.items(),
                             key=lambda item: (KIND_ORDER.get(item[1], 9), item[0]))
            selected = sorted(eid for eid, _kind in ordered[:MAX_RELATION_ENTITIES])
            for index, left in enumerate(selected):
                for right in selected[index + 1:]:
                    pair_seen.add((left, right))
        for pair in pair_seen:
            relations[pair]["docs"] += 1
        assets_done += 1
        if progress is not None and assets_done % 500 == 0:
            progress(assets_done, int(total_assets))

    conn.execute("DELETE FROM doc_entity_relations")
    conn.execute("DELETE FROM doc_entity_mentions")
    conn.execute("DELETE FROM doc_entity_aliases")
    conn.execute("DELETE FROM doc_entities")
    cursor = conn.execute(
        "SELECT c.chunk_id, c.asset_id, c.text, c.page, c.ordinal,"
        " cs.section_id FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = c.asset_id"
        " JOIN sources s ON s.source_id = l.source_id"
        " LEFT JOIN chunk_sections cs ON cs.chunk_id = c.chunk_id"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'"
        " ORDER BY c.asset_id, COALESCE(c.page, 0), COALESCE(c.sheet, ''), c.ordinal")
    for row in cursor:
        if current_asset is not None and row["asset_id"] != current_asset:
            process_asset(chunk_rows)
            chunk_rows = []
        current_asset = row["asset_id"]
        chunk_rows.append(row)
    if chunk_rows:
        process_asset(chunk_rows)

    conn.executemany(
        "INSERT INTO doc_entities (entity_id, kind, canonical, display,"
        " mention_count, doc_count, built_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(eid, item["kind"], item["canonical"], item["display"],
          item["mentions"], item["docs"], built_at)
         for eid, item in stats.items()])
    aliases = [
        (alias, eid)
        for eid, item in stats.items()
        for alias in _aliases(item["kind"], item["canonical"])
    ]
    conn.executemany(
        "INSERT INTO doc_entity_aliases (alias, entity_id) VALUES (?, ?)"
        " ON CONFLICT (alias, entity_id) DO NOTHING",
        aliases)
    conn.executemany(
        "INSERT INTO doc_entity_relations (src_entity_id, dst_entity_id,"
        " weight, doc_count, sample_chunk_id) VALUES (?, ?, ?, ?, ?)",
        [(src, dst, record["weight"], record["docs"], record["sample_chunk_id"])
         for (src, dst), record in relations.items()])
    conn.commit()
    kinds: dict[str, int] = defaultdict(int)
    for item in stats.values():
        kinds[item["kind"]] += 1
    return {"entities": len(stats), "aliases": len(aliases),
            "mentions": sum(item["mentions"] for item in stats.values()),
            "relations": len(relations), "by_kind": dict(kinds),
            "documents": assets_done}


def search(conn: sqlite3.Connection, query: str, *, limit: int = 10,
           project_id: str | None = None) -> dict:
    """按别名/规范化键匹配实体；返回原文提及与文档覆盖。"""
    allowed = _scope_assets(conn, project_id)
    text = (query or "").strip()
    if not text:
        return {"query": text, "total": 0, "items": [],
                "scope": {"project_id": project_id,
                          "used": "expanded" if project_id else "global"}}
    wanted = extract_entities(text, include_terms=True)
    keys = [canonical for _kind, canonical, _display, _offset in wanted]
    keys.extend([text, text.lower(), text.upper()])
    keys = [key for key in dict.fromkeys(keys) if key]
    placeholders = ",".join("?" for _ in keys)
    rows = conn.execute(
        f"SELECT DISTINCT e.entity_id, e.kind, e.canonical, e.display,"
        f" e.mention_count, e.doc_count"
        f" FROM doc_entities e"
        f" JOIN doc_entity_aliases a ON a.entity_id = e.entity_id"
        f" WHERE a.alias IN ({placeholders})"
        f" OR e.canonical LIKE ? ORDER BY e.doc_count DESC LIMIT 200",
        [*keys, f"%{text.lower()}%"]).fetchall()
    scored: list[tuple[float, sqlite3.Row]] = []
    lowered = text.lower()
    for row in rows:
        canonical = (row["canonical"] or "").lower()
        if canonical == lowered or row["canonical"] in keys:
            score = 100.0
        elif lowered in canonical or canonical in lowered:
            score = 60.0
        else:
            score = 20.0
        score += math.log2(1 + row["doc_count"]) * 2
        score += KIND_ORDER.get(row["kind"], 9) * -1
        scored.append((score, row))
    scored.sort(key=lambda item: (-item[0], item[1]["entity_id"]))
    items = []
    for score, row in scored[: max(1, min(limit, 50))]:
        mention_rows = conn.execute(
            "SELECT m.asset_id, m.chunk_id, m.page, l.path, c.text, c.ordinal"
            " FROM doc_entity_mentions m"
            " JOIN asset_locations l ON l.asset_id = m.asset_id"
            " JOIN chunks c ON c.chunk_id = m.chunk_id"
            " WHERE m.entity_id = ?"
            " ORDER BY m.page, c.ordinal LIMIT ?",
            (row["entity_id"], MAX_MENTIONS)).fetchall()
        visible = [mention for mention in mention_rows
                   if allowed is None or mention["asset_id"] in allowed]
        items.append({
            "entity_id": row["entity_id"],
            "kind": row["kind"],
            "kind_label": KIND_LABEL.get(row["kind"], row["kind"]),
            "display": row["display"],
            "canonical": row["canonical"],
            "doc_count": row["doc_count"],
            "mention_count": row["mention_count"],
            "in_scope_docs": len({mention["asset_id"] for mention in visible}),
            "score": round(score, 3),
            "mentions": [_mention(mention) for mention in visible[:3]],
        })
    return {
        "query": text,
        "terms": keys[:5],
        "total": len(scored),
        "returned": len(items),
        "scope": {"project_id": project_id,
                  "used": "expanded" if project_id else "global"},
        "coverage": "entity_aliases_and_canonical",
        "items": items,
    }


def _mention(row) -> dict:
    text = " ".join((row["text"] or "").split())
    return {
        "asset_id": row["asset_id"],
        "chunk_id": row["chunk_id"],
        "path": row["path"],
        "page": row["page"],
        "snippet": text[:120] + ("…" if len(text) > 120 else ""),
    }


def get_entity(conn: sqlite3.Connection, entity_id_value: str, *,
               project_id: str | None = None, depth: int = 1,
               limit: int = 20) -> dict:
    row = conn.execute(
        "SELECT * FROM doc_entities WHERE entity_id = ?",
        (entity_id_value,)).fetchone()
    if row is None:
        raise KeyError(entity_id_value)
    allowed = _scope_assets(conn, project_id)
    mentions = conn.execute(
        "SELECT m.asset_id, m.chunk_id, m.page, l.path, c.text, c.ordinal"
        " FROM doc_entity_mentions m"
        " JOIN asset_locations l ON l.asset_id = m.asset_id"
        " JOIN chunks c ON c.chunk_id = m.chunk_id"
        " WHERE m.entity_id = ? ORDER BY m.page, c.ordinal LIMIT ?",
        (entity_id_value, max(1, min(limit, 100)))).fetchall()
    visible = [mention for mention in mentions
               if allowed is None or mention["asset_id"] in allowed]
    aliases = [alias["alias"] for alias in conn.execute(
        "SELECT alias FROM doc_entity_aliases WHERE entity_id = ?"
        " ORDER BY alias", (entity_id_value,))]

    nodes = {entity_id_value: 0}
    edges: list[dict] = []
    frontier = [entity_id_value]
    max_depth = max(0, min(depth, 2))
    for level in range(1, max_depth + 1):
        next_frontier: list[str] = []
        for current in frontier:
            neighbors = conn.execute(
                "SELECT r.src_entity_id, r.dst_entity_id, r.weight, r.doc_count,"
                " r.sample_chunk_id FROM doc_entity_relations r"
                " WHERE r.src_entity_id = ? OR r.dst_entity_id = ?"
                " ORDER BY r.weight DESC LIMIT ?",
                (current, current, max(1, min(limit, 30)))).fetchall()
            for neighbor in neighbors:
                other = (neighbor["dst_entity_id"]
                         if neighbor["src_entity_id"] == current
                         else neighbor["src_entity_id"])
                if other in nodes or len(nodes) >= MAX_TRAVERSAL_NODES:
                    continue
                nodes[other] = level
                next_frontier.append(other)
                entity = conn.execute(
                    "SELECT entity_id, kind, display, canonical, doc_count"
                    " FROM doc_entities WHERE entity_id = ?", (other,)).fetchone()
                evidence = None
                if neighbor["sample_chunk_id"]:
                    evidence = conn.execute(
                        "SELECT m.asset_id, m.chunk_id, m.page, l.path, c.text"
                        " FROM chunks c"
                        " JOIN asset_locations l ON l.asset_id = c.asset_id"
                        " LEFT JOIN doc_entity_mentions m ON m.chunk_id = c.chunk_id"
                        " WHERE c.chunk_id = ? LIMIT 1",
                        (neighbor["sample_chunk_id"],)).fetchone()
                if evidence is not None and allowed is not None \
                        and evidence["asset_id"] not in allowed:
                    evidence = None
                edges.append({
                    "from": current,
                    "to": other,
                    "depth": level,
                    "weight": neighbor["weight"],
                    "doc_count": neighbor["doc_count"],
                    "entity": {
                        "entity_id": entity["entity_id"],
                        "kind": entity["kind"],
                        "display": entity["display"],
                        "canonical": entity["canonical"],
                        "doc_count": entity["doc_count"],
                    } if entity else None,
                    "evidence": _mention(evidence) if evidence else None,
                })
        frontier = next_frontier
        if not frontier:
            break

    return {
        "entity": {
            "entity_id": row["entity_id"], "kind": row["kind"],
            "kind_label": KIND_LABEL.get(row["kind"], row["kind"]),
            "display": row["display"], "canonical": row["canonical"],
            "doc_count": row["doc_count"], "mention_count": row["mention_count"],
            "built_at": row["built_at"],
        },
        "aliases": aliases,
        "scope": {"project_id": project_id,
                  "used": "expanded" if project_id else "global"},
        "mentions": [_mention(mention) for mention in visible],
        "neighbors": edges,
        "truncated": len(visible) < len(mentions),
        "traversal": {"depth": max_depth, "nodes": len(nodes)},
    }


def coverage(conn: sqlite3.Connection) -> dict:
    documents = conn.execute(
        "SELECT COUNT(DISTINCT l.asset_id) FROM asset_locations l"
        " JOIN sources s ON s.source_id = l.source_id"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'").fetchone()[0]
    covered = conn.execute(
        "SELECT COUNT(DISTINCT asset_id) FROM doc_entity_mentions").fetchone()[0]
    with_text = conn.execute(
        "SELECT COUNT(DISTINCT l.asset_id) FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations l ON l.asset_id = c.asset_id"
        " JOIN sources s ON s.source_id = l.source_id"
        " WHERE l.availability = 'AVAILABLE' AND s.state = 'active'").fetchone()[0]
    by_kind = {
        row["kind"]: int(row["n"])
        for row in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM doc_entities GROUP BY kind")
    }
    return {
        "documents": int(documents),
        "documents_with_text": int(with_text),
        "documents_with_entity": int(covered),
        "coverage": round(covered / documents, 4) if documents else 0.0,
        "coverage_of_parsed": (round(covered / with_text, 4) if with_text else 0.0),
        "entities": sum(by_kind.values()),
        "relations": conn.execute(
            "SELECT COUNT(*) FROM doc_entity_relations").fetchone()[0],
        "by_kind": by_kind,
        "scope": "current_available_versions",
    }
