"""Knowledge Pack：把检索到的原子知识、原文证据、关联对象组装成统一结构。

约束（v0.6 §16）：

- 不依赖生成式模型，Standalone 模式可用；
- 知识（facts）与原文（evidence/source_statements）分离，二者都可回溯；
- 只返回当前查询相关内容，默认不做项目级全量摘要；
- 缺失证据不编造；没有实现的结构化结果返回空列表而不是伪造数据。
"""

from __future__ import annotations

import sqlite3

from . import (entities, evidence, knowledge_atoms, projects, store, topics)

DEFAULT_FACTS = 8
DEFAULT_CHARS = 6000


def build(conn: sqlite3.Connection, text: str, *, project_id: str | None = None,
          limit: int = DEFAULT_FACTS, max_chars: int = DEFAULT_CHARS,
          level: int = 1) -> dict:
    text = (text or "").strip()
    limit = max(1, min(int(limit), 20))
    max_chars = max(200, min(int(max_chars), 40_000))
    level = max(1, min(int(level), 3))
    scope = projects.scope_for(conn, project_id, None)
    if not text:
        return {
            "query": text,
            "scope": {"project_id": project_id, "used": scope},
            "facts": [], "source_statements": [], "structured_results": [],
            "evidence": [], "related_entities": [], "related_topics": [],
            "related_documents": [], "conflicts": [], "missing_evidence": [],
            "coverage": {"reason": "empty_query"},
            "freshness": {"as_of": store.now_iso()},
            "budget": {"max_facts": limit, "max_chars": max_chars,
                       "used_facts": 0, "used_chars": 0},
            "next_cursor": None,
        }
    atoms = knowledge_atoms.search(conn, text, limit=limit, project_id=project_id)
    collected = evidence.collect(conn, text, project_id=project_id,
                                 limit=limit, max_chars=max_chars)
    facts = atoms["items"]
    primary = collected.get("primary_evidence") or []
    source_statements = []
    seen: set[str] = set()
    for fact in facts:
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
        "scope": {"project_id": project_id, "used": scope},
        "facts": facts,
        "source_statements": source_statements,
        "structured_results": [],
        "evidence": primary,
        "related_entities": [],
        "related_topics": [],
        "related_documents": [],
        "conflicts": [],
        "missing_evidence": [],
        "coverage": {
            "facts": len(facts),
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
    return pack
