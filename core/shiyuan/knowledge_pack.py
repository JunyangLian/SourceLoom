"""Knowledge Pack：把检索到的原子知识、原文证据、关联对象组装成统一结构。

约束（v0.6 §16）：

- 不依赖生成式模型，Standalone 模式可用；
- 知识（facts）与原文（evidence/source_statements）分离，二者都可回溯；
- 只返回当前查询相关内容，默认不做项目级全量摘要；
- 缺失证据不编造；没有实现的结构化结果返回空列表而不是伪造数据。
"""

from __future__ import annotations

import json
import sqlite3
import time

from . import (entities, evidence, knowledge_atoms, projects, query_constraints,
               search, store, topics)

DEFAULT_FACTS = 8
DEFAULT_CHARS = 6000


def build(conn: sqlite3.Connection, text: str, *, project_id: str | None = None,
          limit: int = DEFAULT_FACTS, max_chars: int = DEFAULT_CHARS,
          level: int = 1) -> dict:
    text = (text or "").strip()
    limit = max(1, min(int(limit), 20))
    max_chars = max(200, min(int(max_chars), 40_000))
    level = max(1, min(int(level), 3))
    started = time.perf_counter()
    scope = projects.scope_for(conn, project_id, None)
    if not text:
        return {
            "query": text,
            "status": "ambiguous_query",
            "scope": {"project_id": project_id, "used": scope},
            "facts": [], "direct_facts": [], "partial_facts": [],
            "related_context": [], "source_statements": [],
            "structured_results": [], "evidence": [],
            "related_entities": [], "related_topics": [],
            "related_documents": [], "conflicts": [],
            "unresolved_constraints": [],
            "constraints": {"query": text, "extraction_method": "deterministic"},
            "missing_evidence": [],
            "coverage": {"reason": "empty_query"},
            "freshness": {"as_of": store.now_iso()},
            "budget": {"max_facts": limit, "max_chars": max_chars,
                       "used_facts": 0, "used_chars": 0},
            "timings": {"total_ms": round((time.perf_counter() - started) * 1000, 1)},
            "next_cursor": None,
        }
    atom_started = time.perf_counter()
    allowed, excluded = projects.asset_filter(conn, project_id, scope)
    atoms = knowledge_atoms.search(
        conn, text, limit=limit, project_id=project_id,
        allowed_assets=allowed)
    atom_ms = (time.perf_counter() - atom_started) * 1000
    priority = (projects.asset_filter(conn, project_id, "project")[0]
                if project_id else None)
    search_stages: dict = {}
    search_started = time.perf_counter()
    search_result = search.search(
        conn, text, limit=min(evidence.MAX_CANDIDATES, max(limit * 5, 24)),
        allowed_assets=allowed, excluded_assets=excluded,
        priority_assets=priority, drop_stale=True, profile=search_stages)
    search_ms = (time.perf_counter() - search_started) * 1000
    collect_stages: dict = {}
    collect_started = time.perf_counter()
    collected = evidence.collect(
        conn, text, project_id=project_id, allowed_assets=allowed,
        excluded_assets=excluded, priority_assets=priority,
        limit=limit, max_chars=max_chars, search_result=search_result,
        profile=collect_stages)
    collect_ms = (time.perf_counter() - collect_started) * 1000
    facts = atoms["items"]
    primary = collected.get("primary_evidence") or []
    align_started = time.perf_counter()
    constraints = query_constraints.extract(text)
    for fact in facts:
        state, reasons = query_constraints.align_atom(constraints, fact)
        fact["match_status"] = state
        fact["alignment_reasons"] = reasons
    align_ms = (time.perf_counter() - align_started) * 1000

    # 同一 subject/predicate/unit 出现不同 value 时标记冲突，不直接当答案。
    groups: dict[tuple, list[dict]] = {}
    for fact in facts:
        if fact.get("value") is None:
            continue
        if fact.get("match_status") not in {"direct_support", "partial_support"}:
            continue
        key = (fact.get("subject") or "", fact.get("predicate") or "",
               fact.get("unit") or "")
        groups.setdefault(key, []).append(fact)
    conflicts = []
    for (subject, predicate, unit), items in groups.items():
        values = {
            json.dumps(item.get("value"), ensure_ascii=False, sort_keys=True)
            for item in items
        }
        if len(values) <= 1:
            continue
        conflicts.append({
            "subject": subject, "predicate": predicate, "unit": unit,
            "values": sorted(values),
            "atom_ids": [item["atom_id"] for item in items],
        })
        for item in items:
            item["match_status"] = "conflicting_evidence"
            item["alignment_reasons"] = ["conflicting_values"]

    direct_facts = [fact for fact in facts
                    if fact.get("match_status") == "direct_support"]
    partial_facts = [fact for fact in facts
                     if fact.get("match_status") in
                     {"partial_support", "conflicting_evidence"}]
    related_context = [fact for fact in facts
                       if fact.get("match_status") in
                       {"related_context", "constraint_mismatch", "uncertain"}]
    visible_facts = direct_facts + partial_facts
    unresolved = sorted({
        reason for fact in facts for reason in fact.get("alignment_reasons") or []
    })
    if direct_facts:
        status = "supported"
    elif unresolved:
        status = "insufficient_evidence"
    elif partial_facts:
        status = "partially_supported"
    elif related_context:
        status = "related_only"
    elif primary:
        status = "related_only"
    else:
        status = "no_match"
    facts = direct_facts
    source_statements = []
    seen: set[str] = set()
    for fact in visible_facts:
        for item in fact.get("evidence") or []:
            key = item.get("evidence_id") or item.get("quote") or ""
            if not key or key in seen:
                continue
            seen.add(key)
            source_statements.append({
                "atom_id": fact["atom_id"],
                "evidence_id": item.get("evidence_id"),
                "asset_id": item.get("asset_id"),
                "chunk_id": item.get("chunk_id"),
                "page": item.get("page"),
                "sheet": item.get("sheet"),
                "quote": item.get("quote"),
                "locator": item.get("locator") or {},
            })
    pack = {
        "query": text,
        "status": status,
        "scope": {"project_id": project_id, "used": scope},
        "facts": facts,
        "direct_facts": direct_facts,
        "partial_facts": partial_facts,
        "related_context": related_context,
        "source_statements": source_statements,
        "structured_results": [],
        "evidence": primary,
        "related_entities": [],
        "related_topics": [],
        "related_documents": [],
        "conflicts": conflicts,
        "unresolved_constraints": unresolved,
        "constraints": constraints,
        "missing_evidence": [],
        "coverage": {
            "facts": len(facts),
            "direct_facts": len(direct_facts),
            "partial_facts": len(partial_facts),
            "related_context": len(related_context),
            "source_statements": len(source_statements),
            "evidence": len(primary),
            "atoms_scanned": atoms.get("total", 0),
            "candidates": (collected.get("coverage") or {}).get("candidates", 0),
            "stale_filtered": (collected.get("coverage") or {}).get("stale_filtered", 0),
            "statement": "返回与当前查询相关的知识与证据，不代表全库完整知识集。",
        },
        "freshness": {"as_of": store.now_iso()},
        "budget": {
            "max_facts": limit,
            "max_chars": max_chars,
            "used_facts": len(facts),
            "used_chars": (collected.get("budget") or {}).get("used_chars", 0),
            "truncated": (collected.get("budget") or {}).get("truncated", False),
        },
        "timings": {
            "atom_search_ms": round(atom_ms, 1),
            "base_search_ms": round(search_ms, 1),
            "evidence_collect_ms": round(collect_ms, 1),
            "alignment_ms": round(align_ms, 1),
            "search_stages": {key: round(value, 1) for key, value in
                              search_stages.items()},
            "evidence_stages": {key: round(value, 1) for key, value in
                                collect_stages.items()},
        },
        "next_cursor": None,
    }
    if level >= 2:
        try:
            pack["related_entities"] = entities.search(
                conn, text, limit=3, project_id=project_id)["items"]
        except Exception:
            pack["related_entities"] = []
        try:
            pack["related_topics"] = topics.search(
                conn, text, limit=3, project_id=project_id)["items"]
        except Exception:
            pack["related_topics"] = []
        documents = []
        seen_assets: set[str] = set()
        for item in primary:
            asset_id = item.get("asset_id")
            if not asset_id or asset_id in seen_assets:
                continue
            seen_assets.add(asset_id)
            documents.append({
                "asset_id": asset_id,
                "name": item.get("name"),
                "path": item.get("path"),
                "page": item.get("page"),
                "sheet": item.get("sheet"),
            })
        pack["related_documents"] = documents
    pack["timings"]["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return pack


_PAGE_TYPES = [
    ("fact", "已知事实"),
    ("measurement", "关键参数"),
    ("definition", "概念与定义"),
    ("relation", "显式关系"),
]


def compile_page(conn: sqlite3.Connection, *, project_id: str | None = None,
                 max_facts: int = 40) -> dict:
    """模板化知识页：确定性派生视图，不调用模型、不写入独立事实表。

    每个条目都带 atom_id 与证据引用；没有内容的章节返回空列表，
    不生成占位结论。
    """
    scope = projects.scope_for(conn, project_id, None)
    project = projects.get_project(conn, project_id) if project_id else None
    allowed = projects.allowed_assets(conn, project_id, scope)
    rows = conn.execute(
        "SELECT * FROM knowledge_atoms WHERE lifecycle_status = 'active'"
        " ORDER BY updated_at DESC LIMIT 500").fetchall()
    visible = []
    for row in rows:
        evidence_assets = {
            item["asset_id"] for item in conn.execute(
                "SELECT asset_id FROM knowledge_atom_evidence WHERE atom_id = ?",
                (row["atom_id"],))
        }
        if allowed is not None and not evidence_assets & allowed:
            continue
        visible.append((row, evidence_assets))
        if len(visible) >= max_facts * 2:
            break
    sections = []
    for knowledge_type, title in _PAGE_TYPES:
        items = []
        for row, evidence_assets in visible:
            if row["knowledge_type"] != knowledge_type or len(items) >= max_facts:
                continue
            items.append({
                "atom_id": row["atom_id"],
                "statement": row["statement"],
                "value": row["value_json"],
                "unit": row["unit"],
                "verification_level": row["verification_level"],
                "evidence_assets": sorted(evidence_assets),
            })
        sections.append({"id": knowledge_type, "title": title, "items": items})
    sources = [{"source_id": row["source_id"], "label": row["label"],
                "root_uri": row["root_uri"]}
               for row in projects.list_sources(
                   conn, project_id or projects.GLOBAL_PROJECT_ID)]
    if project_id and allowed is not None:
        placeholders = ",".join("?" for _ in allowed) if allowed else None
        if placeholders:
            topic_rows = conn.execute(
                f"SELECT t.topic_id, t.label, t.doc_count FROM document_topics t"
                f" JOIN topic_documents td ON td.topic_id = t.topic_id"
                f" WHERE td.asset_id IN ({placeholders})"
                f" GROUP BY t.topic_id ORDER BY SUM(td.weight) DESC LIMIT 10",
                sorted(allowed)).fetchall()
        else:
            topic_rows = []
    else:
        topic_rows = conn.execute(
            "SELECT topic_id, label, doc_count FROM document_topics"
            " ORDER BY doc_count DESC LIMIT 10").fetchall()
    candidates = {
        row["status"]: row["n"] for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM knowledge_candidates"
            " GROUP BY status")
    }
    return {
        "scope": {"project_id": project_id, "used": scope},
        "project": ({"project_id": project["project_id"], "name": project["name"],
                     "description": project.get("description") or ""}
                    if project else None),
        "sections": [
            {"id": "background", "title": "项目背景",
             "items": ([{"text": project.get("description") or project["name"]}]
                       if project else [])},
            {"id": "sources", "title": "资料来源", "items": sources},
            *sections,
            {"id": "topics", "title": "相关主题",
             "items": [{"topic_id": row["topic_id"], "label": row["label"],
                        "doc_count": row["doc_count"]} for row in topic_rows]},
            {"id": "candidates", "title": "待核验候选",
             "items": [{"status": status, "count": count}
                       for status, count in candidates.items()
                       if status in {"pending", "needs_review"}]},
        ],
        "coverage": knowledge_atoms.coverage(conn),
        "generated_at": store.now_iso(),
        "statement": "知识页是派生视图，结论必须回到 atom_id 与原始证据核对。",
    }
