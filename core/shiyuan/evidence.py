"""证据选择：在检索结果上做层级聚合、家族去重、动态预算与主题覆盖（Task 20）。

输入一个问题与项目范围，输出：
- primary_evidence：主要原文证据（文件、页码/区间、片段、章节上下文）；
- alternatives：同一家族的其它版本，明确标为替代资料，不混入主证据；
- related_resources：主题与实体线索，只作导航，不算原文证据；
- coverage：预算使用、省略计数与主题覆盖情况。

所有条目来自现有检索与索引，不调用模型；预算按字符数控制。
"""

from __future__ import annotations

import sqlite3

from . import entities, families, profiling, projects, search, sections, topics

DEFAULT_LIMIT = 8
DEFAULT_MAX_CHARS = 6000
MAX_PER_DOCUMENT = 2
MAX_CANDIDATES = 40
MAX_ALTERNATIVES = 12


def _scope(conn: sqlite3.Connection, project_id: str | None,
           allowed_assets: set[str] | None):
    if allowed_assets is not None:
        return allowed_assets
    if project_id:
        return projects.asset_filter(conn, project_id, "expanded")[0]
    return None


def _topic_members(conn: sqlite3.Connection, topic_ids: list[str]) -> dict[str, set[str]]:
    members: dict[str, set[str]] = {topic_id: set() for topic_id in topic_ids}
    if not topic_ids:
        return members
    marks = ",".join("?" for _ in topic_ids)
    for row in conn.execute(
            f"SELECT topic_id, asset_id FROM topic_documents"
            f" WHERE topic_id IN ({marks})", topic_ids):
        members[row["topic_id"]].add(row["asset_id"])
    return members


def _unit(item: dict, context: str | None, owner: dict, cost: int) -> dict:
    return {
        "location_id": item.get("location_id"),
        "asset_id": item.get("asset_id"),
        "chunk_id": item.get("chunk_id"),
        "name": item.get("name"),
        "path": item.get("path"),
        "ext": item.get("ext"),
        "page": item.get("page"),
        "sheet": item.get("sheet"),
        "range": item.get("range"),
        "match": item.get("match"),
        "weak": bool(item.get("weak")),
        "stale": bool(item.get("stale")),
        "family_id": item.get("family_id"),
        "version_label": item.get("version_label"),
        "is_latest_version": item.get("is_latest_version"),
        "section_id": owner.get("section_id") or item.get("section_id"),
        "section_title": owner.get("section_title") or item.get("section_title"),
        "snippet": item.get("snippet"),
        "context": context,
        "chars": cost,
    }


def collect(conn: sqlite3.Connection, query: str, *,
            project_id: str | None = None,
            allowed_assets: set[str] | None = None,
            excluded_assets: set[str] | None = None,
            priority_assets: set[str] | None = None,
            limit: int = DEFAULT_LIMIT,
            max_chars: int = DEFAULT_MAX_CHARS,
            include_related: bool = True,
            search_result: dict | None = None,
            profile: dict | None = None) -> dict:
    text = (query or "").strip()
    limit = max(1, min(int(limit), 20))
    max_chars = max(200, min(int(max_chars), 40_000))
    if not text:
        return {"query": text, "primary_evidence": [], "alternatives": [],
                "related_resources": {}, "coverage": {"reason": "empty_query"}}
    scope = _scope(conn, project_id, allowed_assets)
    if scope is not None:
        allowed_assets = scope
    if search_result is None:
        result = search.search(
            conn, text, limit=min(MAX_CANDIDATES, max(limit * 5, 24)),
            allowed_assets=allowed_assets, excluded_assets=excluded_assets,
            priority_assets=priority_assets, drop_stale=True)
    else:
        # 上层已经为同一查询做过一次检索（如 Knowledge Pack），复用它，
        # 避免对昂贵查询重复执行短词兜底/向量召回。
        result = search_result
    candidates = result.get("items") or []

    suggested_topics: list[dict] = []
    topic_members: dict[str, set[str]] = {}
    if include_related:
        topic_started = profiling.now()
        try:
            topic_result = topics.search(conn, text, limit=5, project_id=project_id)
            suggested_topics = topic_result.get("items") or []
            topic_members = _topic_members(
                conn, [entry["topic_id"] for entry in suggested_topics])
        except sqlite3.Error:
            suggested_topics = []
        finally:
            profiling.add_ms(profile, "topic_lookup_ms", topic_started)

    selected: list[dict] = []
    selected_ids: set[str] = set()
    family_used: set[str] = set()
    section_used: set[str] = set()
    per_asset: dict[str, int] = {}
    used_chars = 0
    covered_topics: set[str] = set()
    omitted = {"weak": 0, "family_duplicate": 0, "section_duplicate": 0,
               "over_budget": 0, "document_limit": 0}
    weak_selected = 0

    def pick(item: dict, *, topic_pass: bool) -> bool:
        nonlocal used_chars, weak_selected
        location_id = item.get("location_id")
        if not location_id or location_id in selected_ids:
            return False
        if item.get("weak"):
            # 弱证据仍可能排在最前（例如唯一命中），保留并标记，而不是直接丢弃。
            weak_selected += 1
        asset_id = item.get("asset_id") or ""
        family_id = item.get("family_id")
        if family_id and family_id in family_used:
            omitted["family_duplicate"] += 1
            return False
        section_id = item.get("section_id")
        if section_id and section_id in section_used:
            omitted["section_duplicate"] += 1
            return False
        if per_asset.get(asset_id, 0) >= MAX_PER_DOCUMENT:
            omitted["document_limit"] += 1
            return False
        snippet = item.get("snippet") or ""
        cost = max(1, len(snippet))
        if used_chars + cost > max_chars:
            omitted["over_budget"] += 1
            return False
        if topic_pass:
            matched = [topic_id for topic_id, assets in topic_members.items()
                       if asset_id in assets and topic_id not in covered_topics]
            if not matched:
                return False
            covered_topics.update(matched)
        selected.append(item)
        selected_ids.add(location_id)
        if family_id:
            family_used.add(family_id)
        if section_id:
            section_used.add(section_id)
        per_asset[asset_id] = per_asset.get(asset_id, 0) + 1
        used_chars += cost
        return True

    # 第一轮在全部候选中优先覆盖建议主题；第二轮按原排名填满预算。
    # 弱证据不丢弃，只在结果中标记 weak=true，供回答时降级引用。
    for item in candidates:
        if len(selected) >= limit:
            break
        pick(item, topic_pass=True)
    for item in candidates:
        if len(selected) >= limit or used_chars >= max_chars:
            break
        pick(item, topic_pass=False)

    # 只对选中的少量 chunk 取章节上下文，避免为全部候选构造成本。
    chunk_ids = [item["chunk_id"] for item in selected if item.get("chunk_id")]
    sections_started = profiling.now()
    owners = sections.sections_for_chunks(conn, chunk_ids) if chunk_ids else {}
    contexts = sections.contexts_for(conn, chunk_ids) if chunk_ids else {}
    profiling.add_ms(profile, "sections_ms", sections_started)
    # 预算：片段本身先占额度（选择阶段已保证总和不超过 max_chars），
    # 剩余额度才分配给邻近章节上下文，保证 total ≤ max_chars。
    leftover = max_chars - sum(
        max(1, len(item.get("snippet") or "")) for item in selected)
    primary: list[dict] = []
    for item in selected:
        chunk_id = item.get("chunk_id")
        owner = owners.get(chunk_id) or {}
        context = contexts.get(chunk_id)
        snippet_cost = max(1, len(item.get("snippet") or ""))
        if context and leftover > 0:
            context = context[:leftover]
            leftover -= len(context)
        else:
            context = None
        cost = snippet_cost + (len(context) if context else 0)
        primary.append(_unit(item, context, owner, cost))

    alternatives: list[dict] = []
    seen_alternatives: set[str] = set()
    alternatives_started = profiling.now()
    if primary:
        family_ids = [unit.get("family_id") for unit in selected
                      if unit.get("family_id")]
        for family_id in dict.fromkeys(family_ids):
            for member in families.family_members(conn, family_id):
                asset_id = member.get("asset_id")
                if not asset_id or asset_id in seen_alternatives:
                    continue
                if any(unit["asset_id"] == asset_id for unit in primary):
                    continue
                seen_alternatives.add(asset_id)
                alternatives.append({
                    "asset_id": asset_id,
                    "name": member.get("name"),
                    "path": member.get("path"),
                    "version_label": member.get("version_label"),
                    "is_latest": member.get("is_latest"),
                    "family_id": family_id,
                    "reason": "family_version",
                })
                if len(alternatives) >= MAX_ALTERNATIVES:
                    break
            if len(alternatives) >= MAX_ALTERNATIVES:
                break
    profiling.add_ms(profile, "alternatives_ms", alternatives_started)

    related: dict = {}
    if include_related:
        related["topics"] = [
            {"topic_id": entry["topic_id"], "label": entry["label"],
             "kind": entry["kind"], "doc_count": entry["doc_count"],
             "representatives": entry.get("representatives", [])}
            for entry in suggested_topics
        ]
        entity_started = profiling.now()
        try:
            entity_result = entities.search(conn, text, limit=3,
                                            project_id=project_id)
            related["entities"] = [
                {"entity_id": entry["entity_id"], "display": entry["display"],
                 "kind": entry["kind"], "doc_count": entry["doc_count"],
                 "mentions": entry.get("mentions", [])}
                for entry in entity_result.get("items", [])
            ]
        except sqlite3.Error:
            related["entities"] = []
        finally:
            profiling.add_ms(profile, "entity_lookup_ms", entity_started)

    topic_coverage = {
        "suggested": [entry["label"] for entry in suggested_topics],
        "covered": [
            entry["label"] for entry in suggested_topics
            if entry["topic_id"] in covered_topics
        ],
    }
    return {
        "query": text,
        "scope": {"project_id": project_id,
                  "used": "expanded" if project_id else "global"},
        "primary_evidence": primary,
        "alternatives": alternatives,
        "related_resources": related,
        "budget": {
            "max_items": limit,
            "max_chars": max_chars,
            "used_items": len(primary),
            "used_chars": sum(unit["chars"] for unit in primary),
            "truncated": len(candidates) > len(selected) or omitted["over_budget"] > 0,
        },
        "coverage": {
            "candidates": result.get("total", 0),
            "candidate_window": len(candidates),
            "stale_filtered": result.get("stale_filtered", 0),
            "search_truncated": result.get("truncated", False),
            "topics": topic_coverage,
            "weak_leads": weak_selected,
            "omitted": omitted,
            "statement": "主证据按排名与预算选取，不代表全库完整证据集。",
        },
    }
