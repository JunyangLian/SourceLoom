"""Personal Agent（Beta 2）只读候选适配器、原文位置锚定与引用状态核验。"""

from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg

from .. import query as query_tools, store, task_context
from ..task_context import TaskRequest
from .models import CandidatesRequest, PaError, RefInput

NORMALIZATION = "ws-v1"
_ACTIVE_CANDIDATE_STATES = ("pending", "confirming", "failed")


@contextmanager
def readonly_snapshot(conn):
    """在共享连接上开启单次短只读 REPEATABLE READ 快照事务；若已在写事务内则复用当前事务。"""
    active_tx = bool(getattr(conn, "_transactions", None))
    raw_conn = getattr(conn, "_conn", conn)
    tx_status = getattr(getattr(raw_conn, "info", None), "transaction_status", None)
    idle_status = psycopg.pq.TransactionStatus.IDLE
    if active_tx or (tx_status is not None and tx_status != idle_status):
        yield conn
        return
    with conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        yield conn


def normalize_ws_v1(text: str) -> str:
    return " ".join((text or "").split())


def compute_quote_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ref_identity(ref: dict[str, Any]) -> tuple[Any, ...]:
    return (
        ref["source_id"],
        ref["location_id"],
        ref["asset_id"],
        ref["version_id"],
        ref["chunk_id"],
        int(ref["start"]),
        int(ref["end"]),
        ref.get("normalization") or NORMALIZATION,
        ref["quote_hash"],
    )


def _find_all_positions(haystack: str, needle: str) -> list[int]:
    if not needle:
        return []
    positions: list[int] = []
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            break
        positions.append(idx)
        start = idx + 1
        if len(positions) > 1:
            break
    return positions


def locate_snippet_detail(chunk_text: str, snippet: str) -> tuple[tuple[int, int, str] | None, str | None]:
    """将预览 snippet 确定性锚定到标准空白折叠文本；多处命中时拒绝猜测首个位置。"""
    norm = normalize_ws_v1(chunk_text)
    raw_probe = normalize_ws_v1(snippet)
    if not norm or not raw_probe:
        return None, "unmatched"

    positions = _find_all_positions(norm, raw_probe)
    probe = raw_probe
    if not positions:
        stripped = raw_probe.strip("…").strip()
        if stripped and stripped != raw_probe:
            positions = _find_all_positions(norm, stripped)
            probe = stripped

    if not positions:
        return None, "unmatched"
    if len(positions) > 1:
        return None, "ambiguous_match"
    start = positions[0]
    end = start + len(probe)
    return (start, end, norm[start:end]), None


def locate_snippet(chunk_text: str, snippet: str) -> tuple[int, int, str] | None:
    anchored, _ = locate_snippet_detail(chunk_text, snippet)
    return anchored


def resolve_scope(conn, source_id: str | None) -> tuple[str, dict[str, Any] | None]:
    """核对范围标识，不放宽或跨库替代。返回 (显示名, scope_issue)。"""
    if source_id is None:
        return "全部知识库", None
    row = store.get_source(conn, source_id)
    if row is None:
        return "原知识库已移除", {
            "code": "source_removed",
            "message": "原知识库已移除，无法在原范围内恢复或新增引用。",
        }
    label = row["label"] or Path(row["root_uri"]).name or source_id
    if row["state"] != "active":
        return label, {
            "code": "source_inactive",
            "message": "原知识库当前已停用，无法在原范围内核对或新增引用。",
        }
    return label, None


def _build_window(text: str, start: int, end: int) -> str:
    w_start = max(0, start - 55)
    w_end = min(len(text), end + 55)
    return ("…" if w_start else "") + text[w_start:w_end] + ("…" if w_end < len(text) else "")


def _focus_asset_candidates(
    conn,
    *,
    asset_id: str,
    task_source_id: str | None,
    queries: list[str],
    hard_constraints: list[str],
) -> list[dict[str, Any]]:
    """当用户显式针对某已变更资产查找新版出处时，仅在原范围内检索该资产的当前可用片段。"""
    params: list[Any] = [asset_id]
    scope_clause = ""
    if task_source_id is not None:
        scope_clause = " AND l.source_id = ?"
        params.append(task_source_id)

    rows = conn.execute(
        "SELECT l.location_id, l.asset_id, l.source_id, l.path, l.ext,"
        " v.version_id, c.chunk_id, c.ordinal, c.page, c.sheet, c.char_start, c.char_end, c.text,"
        " EXISTS (SELECT 1 FROM version_candidates u WHERE u.asset_id = l.asset_id"
        "  AND u.source_id = l.source_id AND u.state IN ('pending', 'confirming', 'failed')) AS pending"
        " FROM asset_locations l"
        " JOIN sources s ON s.source_id = l.source_id"
        " JOIN assets a ON a.asset_id = l.asset_id"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
        " JOIN chunks c ON c.version_id = v.version_id AND c.asset_id = l.asset_id"
        f" WHERE l.asset_id = ?{scope_clause} AND s.state = 'active'"
        " AND l.selected = 1 AND l.availability = 'AVAILABLE'"
        " AND a.lifecycle = 'active' AND a.superseded_by IS NULL"
        " ORDER BY c.ordinal ASC LIMIT 40",
        params,
    ).fetchall()
    if not rows:
        return []

    term_sets: list[tuple[str, list[str], bool]] = []
    for q in queries:
        literal = q in hard_constraints
        if literal:
            term_sets.append((q, [normalize_ws_v1(q)], True))
        else:
            analysis = query_tools.analyze(q)
            variants = [v for v in analysis.get("variants", []) if len(v) >= 2]
            if not variants:
                variants = [normalize_ws_v1(q)]
            term_sets.append((q, variants, False))

    units: list[dict[str, Any]] = []
    for r in rows:
        norm = normalize_ws_v1(r["text"] or "")
        if not norm:
            continue
        matched_topics: list[str] = []
        first_span: tuple[int, int] | None = None
        for topic, terms, literal in term_sets:
            hit_span: tuple[int, int] | None = None
            for term in terms:
                if not term:
                    continue
                if literal:
                    m = re.search(re.escape(term), norm, re.IGNORECASE)
                    if m:
                        hit_span = (m.start(), m.end())
                        break
                else:
                    idx = norm.casefold().find(term.casefold())
                    if idx >= 0:
                        hit_span = (idx, idx + len(term))
                        break
            if hit_span is not None:
                matched_topics.append(topic)
                if first_span is None:
                    first_span = hit_span

        if not matched_topics:
            snippet = norm[:160] + ("…" if len(norm) > 160 else "")
            matched_topics = [queries[0]] if queries else []
        else:
            assert first_span is not None
            snippet = _build_window(norm, first_span[0], first_span[1])

        name = Path(r["path"]).name if r["path"] else r["asset_id"]
        units.append({
            "location_id": r["location_id"],
            "asset_id": r["asset_id"],
            "source_id": r["source_id"],
            "name": name,
            "ext": (r["ext"] or "").lower(),
            "chunk_id": r["chunk_id"],
            "page": r["page"],
            "sheet": r["sheet"],
            "range": {
                "page": r["page"],
                "char_start": r["char_start"],
                "char_end": r["char_end"],
            },
            "snippet": snippet,
            "version_id": r["version_id"],
            "pending_update": bool(r["pending"]),
            "path": r["path"],
            "topics": matched_topics,
            "focus_match": True,
            "_chunk_text": r["text"] or "",
        })
    units.sort(key=lambda u: (-len(u["topics"]), u.get("page") or 0))
    return units[:6]


def _enrich_unit_with_ref(
    unit: dict[str, Any],
    *,
    source_id: str | None,
    chunk_text: str | None,
) -> dict[str, Any]:
    item = dict(unit)
    item.pop("_chunk_text", None)
    if not source_id or chunk_text is None:
        item["source_id"] = source_id
        item["ref"] = None
        item["anchor_issue"] = "unmatched"
        return item

    anchored, issue = locate_snippet_detail(chunk_text, item.get("snippet") or "")
    if anchored is None:
        item["source_id"] = source_id
        item["ref"] = None
        item["anchor_issue"] = issue or "unmatched"
        return item

    start, end, excerpt = anchored
    item["source_id"] = source_id
    item["excerpt"] = excerpt
    item["anchor_issue"] = None
    item["ref"] = {
        "source_id": source_id,
        "location_id": item["location_id"],
        "asset_id": item["asset_id"],
        "version_id": item["version_id"],
        "chunk_id": item["chunk_id"],
        "start": start,
        "end": end,
        "normalization": NORMALIZATION,
        "quote_hash": compute_quote_hash(excerpt),
    }
    return item


def collect_candidates(conn, req: CandidatesRequest) -> dict[str, Any]:
    """基于 task_context 只读收集候选，附加可验证引用 ref；零 LLM 调用。"""
    source_id = req.source_id
    if req.task_id:
        row = conn.execute(
            "SELECT task_id, source_id FROM pa_tasks WHERE task_id = ?",
            (req.task_id,),
        ).fetchone()
        if row is None:
            raise PaError(404, "task_not_found", "任务不存在或已删除")
        if source_id is not None and source_id != row["source_id"]:
            raise PaError(400, "invalid_input", "已保存任务不能在查询时更改知识库范围")
        source_id = row["source_id"]

    source_label, scope_issue = resolve_scope(conn, source_id)
    if scope_issue is not None:
        raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

    task_req = TaskRequest(
        goal=req.goal,
        hard_constraints=req.hard_constraints,
        source_id=source_id,
        max_chars=req.max_chars,
    )
    packet = task_context.build(conn, task_req, external=False)
    base_evidence = list(packet.get("evidence") or [])

    loc_ids = list({e["location_id"] for e in base_evidence})
    chunk_ids = list({e["chunk_id"] for e in base_evidence})
    loc_sources: dict[str, str] = {}
    if loc_ids:
        for r in conn.execute(
            "SELECT location_id, source_id FROM asset_locations WHERE location_id = ANY(?)",
            (loc_ids,),
        ).fetchall():
            loc_sources[r["location_id"]] = r["source_id"]

    chunk_texts: dict[str, str] = {}
    if chunk_ids:
        for r in conn.execute(
            "SELECT chunk_id, text FROM chunks WHERE chunk_id = ANY(?)",
            (chunk_ids,),
        ).fetchall():
            chunk_texts[r["chunk_id"]] = r["text"]

    enriched: list[dict[str, Any]] = []
    seen_identities: set[tuple[Any, ...]] = set()

    if req.focus_asset_id:
        queries = list(dict.fromkeys([req.goal, *req.hard_constraints]))
        focused = _focus_asset_candidates(
            conn,
            asset_id=req.focus_asset_id,
            task_source_id=source_id,
            queries=queries,
            hard_constraints=req.hard_constraints,
        )
        for unit in focused:
            chunk_raw = unit.get("_chunk_text")
            item = _enrich_unit_with_ref(unit, source_id=unit["source_id"], chunk_text=chunk_raw)
            if item.get("ref"):
                ident = ref_identity(item["ref"])
                if ident in seen_identities:
                    continue
                seen_identities.add(ident)
            enriched.append(item)

    for unit in base_evidence:
        sid = loc_sources.get(unit["location_id"])
        item = _enrich_unit_with_ref(unit, source_id=sid, chunk_text=chunk_texts.get(unit["chunk_id"]))
        if item.get("ref"):
            ident = ref_identity(item["ref"])
            if ident in seen_identities:
                continue
            seen_identities.add(ident)
        item.setdefault("focus_match", False)
        enriched.append(item)

    for idx, item in enumerate(enriched, start=1):
        item["n"] = idx

    return {
        **packet,
        "scope": {"source_id": source_id, "source_label": source_label, "project_id": None},
        "evidence": enriched,
        "checked_at": store.now_iso_us(),
    }


def _unavailable_item(ref: dict[str, Any], *, reason: str) -> dict[str, Any]:
    return {
        "ref": dict(ref),
        "name": ref.get("name") or ref["location_id"],
        "current_name": None,
        "ext": None,
        "path": None,
        "state": "unavailable",
        "reason": reason,
        "saved_version_id": ref["version_id"],
        "current_version_id": None,
        "page": ref.get("page"),
        "sheet": ref.get("sheet"),
        "snippet": None,
        "saved_excerpt_available": False,
        "saved_snippet": None,
        "current_preview": None,
    }


def verify_references(
    conn,
    refs: list[dict[str, Any]],
    task_source_id: str | None,
) -> dict[str, Any]:
    """按 §6.2 优先级在同一库快照中只读核验已保存或待保存引用，绝不跨库回填。"""
    with readonly_snapshot(conn):
        return _verify_references_in_tx(conn, refs, task_source_id)


def _verify_references_in_tx(
    conn,
    refs: list[dict[str, Any]],
    task_source_id: str | None,
) -> dict[str, Any]:
    checked_at = store.now_iso_us()
    source_label, scope_issue = resolve_scope(conn, task_source_id)

    if not refs:
        return {
            "checked_at": checked_at,
            "source_label": source_label,
            "scope_issue": scope_issue,
            "items": [],
        }

    if scope_issue is not None:
        return {
            "checked_at": checked_at,
            "source_label": source_label,
            "scope_issue": scope_issue,
            "items": [_unavailable_item(r, reason=scope_issue["code"]) for r in refs],
        }

    source_ids = list({r["source_id"] for r in refs})
    location_ids = list({r["location_id"] for r in refs})
    asset_ids = list({r["asset_id"] for r in refs})
    chunk_ids = list({r["chunk_id"] for r in refs})

    sources_map = {
        r["source_id"]: dict(r)
        for r in conn.execute(
            "SELECT source_id, label, state FROM sources WHERE source_id = ANY(?)",
            (source_ids,),
        ).fetchall()
    }
    loc_map = {
        r["location_id"]: dict(r)
        for r in conn.execute(
            "SELECT location_id, asset_id, source_id, path, ext, mtime_ns, selected, availability"
            " FROM asset_locations WHERE location_id = ANY(?)",
            (location_ids,),
        ).fetchall()
    }
    asset_map = {
        r["asset_id"]: dict(r)
        for r in conn.execute(
            "SELECT asset_id, lifecycle, superseded_by FROM assets WHERE asset_id = ANY(?)",
            (asset_ids,),
        ).fetchall()
    }
    current_ver_map = {
        r["asset_id"]: dict(r)
        for r in conn.execute(
            "SELECT asset_id, version_id, mtime_ns FROM content_versions"
            " WHERE asset_id = ANY(?) AND is_current = 1",
            (asset_ids,),
        ).fetchall()
    }
    chunk_map = {
        r["chunk_id"]: dict(r)
        for r in conn.execute(
            "SELECT chunk_id, version_id, asset_id, text, page, sheet"
            " FROM chunks WHERE chunk_id = ANY(?)",
            (chunk_ids,),
        ).fetchall()
    }
    pending_pairs = {
        (r["source_id"], r["asset_id"])
        for r in conn.execute(
            "SELECT DISTINCT source_id, asset_id FROM version_candidates"
            " WHERE asset_id = ANY(?) AND state IN ('pending', 'confirming', 'failed')",
            (asset_ids,),
        ).fetchall()
    }

    items: list[dict[str, Any]] = []
    for ref in refs:
        # 优先级 1：范围与可用性检查（不得泄露失效位置路径或他库内容）
        if task_source_id is not None and ref["source_id"] != task_source_id:
            items.append(_unavailable_item(ref, reason="scope_mismatch"))
            continue

        src = sources_map.get(ref["source_id"])
        if src is None or src["state"] != "active":
            items.append(_unavailable_item(ref, reason="source_removed" if src is None else "source_inactive"))
            continue

        loc = loc_map.get(ref["location_id"])
        if loc is None:
            items.append(_unavailable_item(ref, reason="location_missing"))
            continue
        if loc["source_id"] != ref["source_id"]:
            items.append(_unavailable_item(ref, reason="scope_mismatch"))
            continue
        if loc["asset_id"] != ref["asset_id"]:
            items.append(_unavailable_item(ref, reason="asset_replaced"))
            continue
        if int(loc["selected"]) != 1:
            items.append(_unavailable_item(ref, reason="unselected"))
            continue
        if loc["availability"] != "AVAILABLE":
            items.append(_unavailable_item(ref, reason="location_unavailable"))
            continue

        asset = asset_map.get(ref["asset_id"])
        if asset is None or asset["lifecycle"] != "active" or asset["superseded_by"] is not None:
            reason = "asset_superseded" if (asset and asset["superseded_by"]) else "asset_unavailable"
            items.append(_unavailable_item(ref, reason=reason))
            continue

        # 优先级 2：版本、mtime 与摘录完整性检查
        current_name = Path(loc["path"]).name if loc.get("path") else (ref.get("name") or loc["location_id"])
        cur_ver = current_ver_map.get(ref["asset_id"])
        start = int(ref["start"])
        end = int(ref["end"])
        change_reason: str | None = None
        cur_excerpt: str | None = None
        cur_chunk = chunk_map.get(ref["chunk_id"])

        if cur_ver is None:
            change_reason = "no_current_version"
        elif cur_ver["version_id"] != ref["version_id"]:
            change_reason = "version_changed"
        elif int(loc["mtime_ns"]) > int(cur_ver["mtime_ns"]):
            change_reason = "file_modified_unindexed"
        elif cur_chunk is None or cur_chunk["version_id"] != cur_ver["version_id"] or cur_chunk["asset_id"] != ref["asset_id"]:
            change_reason = "chunk_missing"
        else:
            norm = normalize_ws_v1(cur_chunk["text"])
            if start < 0 or end <= start or end > len(norm):
                change_reason = "excerpt_changed"
            else:
                slice_text = norm[start:end]
                if compute_quote_hash(slice_text) != ref["quote_hash"]:
                    change_reason = "excerpt_changed"
                else:
                    cur_excerpt = slice_text

        if change_reason is not None:
            old_available = False
            old_snippet: str | None = None
            if (
                cur_chunk is not None
                and cur_chunk["version_id"] == ref["version_id"]
                and cur_chunk["asset_id"] == ref["asset_id"]
            ):
                old_norm = normalize_ws_v1(cur_chunk["text"])
                if 0 <= start < end <= len(old_norm):
                    candidate_old = old_norm[start:end]
                    if compute_quote_hash(candidate_old) == ref["quote_hash"]:
                        old_available = True
                        old_snippet = candidate_old

            items.append({
                "ref": dict(ref),
                "name": ref.get("name") or current_name,
                "current_name": current_name,
                "ext": (loc["ext"] or "").lower(),
                "path": None,
                "state": "changed",
                "reason": change_reason,
                "saved_version_id": ref["version_id"],
                "current_version_id": cur_ver["version_id"] if cur_ver else None,
                "page": ref.get("page"),
                "sheet": ref.get("sheet"),
                "snippet": None,
                "saved_excerpt_available": old_available,
                "saved_snippet": old_snippet,
                "current_preview": {
                    "location_id": loc["location_id"],
                    "name": current_name,
                    "ext": (loc["ext"] or "").lower(),
                    "path": loc["path"],
                    "page": None,
                    "sheet": None,
                },
            })
            continue

        # 优先级 3 & 4：当前版本仍有效，区分是否有待确认更新
        assert cur_ver is not None and cur_chunk is not None and cur_excerpt is not None
        is_pending = (ref["source_id"], ref["asset_id"]) in pending_pairs
        items.append({
            "ref": dict(ref),
            "name": ref.get("name") or current_name,
            "current_name": current_name,
            "ext": (loc["ext"] or "").lower(),
            "path": loc["path"],
            "state": "pending" if is_pending else "current",
            "reason": "pending_update" if is_pending else None,
            "saved_version_id": ref["version_id"],
            "current_version_id": cur_ver["version_id"],
            "page": cur_chunk["page"],
            "sheet": cur_chunk["sheet"],
            "snippet": cur_excerpt,
            "saved_excerpt_available": True,
            "saved_snippet": cur_excerpt,
            "current_preview": None,
        })

    return {
        "checked_at": checked_at,
        "source_label": source_label,
        "scope_issue": None,
        "items": items,
    }


def collect_allowed_new_keys(
    conn,
    *,
    task_source_id: str | None,
    goal: str,
    hard_constraints: list[str],
    max_chars: int,
    focus_asset_ids: list[str] | None = None,
) -> set[tuple[Any, ...]]:
    """在写锁外收集本轮允许新选入或替换的候选引用身份集合。"""
    _, scope_issue = resolve_scope(conn, task_source_id)
    if scope_issue is not None:
        return set()

    packet = collect_candidates(
        conn,
        CandidatesRequest(
            goal=goal,
            hard_constraints=hard_constraints,
            source_id=task_source_id,
            max_chars=max_chars,
        ),
    )
    allowed = {
        ref_identity(item["ref"])
        for item in packet.get("evidence") or []
        if item.get("ref") is not None
    }
    for asset_id in dict.fromkeys(focus_asset_ids or []):
        queries = list(dict.fromkeys([goal, *hard_constraints]))
        for unit in _focus_asset_candidates(
            conn,
            asset_id=asset_id,
            task_source_id=task_source_id,
            queries=queries,
            hard_constraints=hard_constraints,
        ):
            enriched = _enrich_unit_with_ref(
                unit, source_id=unit["source_id"], chunk_text=unit.get("_chunk_text")
            )
            if enriched.get("ref") is not None:
                allowed.add(ref_identity(enriched["ref"]))
    return allowed


def validate_refs_for_save(
    conn,
    *,
    task_source_id: str | None,
    incoming_refs: list[RefInput],
    prev_refs: list[dict[str, Any]],
    allowed_new_keys: set[tuple[Any, ...]],
) -> list[dict[str, Any]]:
    """在写事务内验证并补全要持久化的引用列表（保留原有顺序并按完整身份去重）。"""
    prev_by_key = {ref_identity(item): dict(item) for item in prev_refs}
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    new_items: list[dict[str, Any]] = []

    for raw in incoming_refs:
        dumped = raw.model_dump()
        ident = ref_identity(dumped)
        if ident in seen:
            continue
        seen.add(ident)
        if ident in prev_by_key:
            # 已保存旧引用保留历史元信息（允许在失效/变更后只改笔记）
            saved_item = dict(prev_by_key[ident])
            saved_item["normalization"] = NORMALIZATION
            deduped.append(saved_item)
        else:
            new_items.append(dumped)
            deduped.append({"_pending_new": dumped})

    if not new_items:
        return deduped

    _, scope_issue = resolve_scope(conn, task_source_id)
    if scope_issue is not None:
        raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

    for dumped in new_items:
        if task_source_id is not None and dumped["source_id"] != task_source_id:
            raise PaError(409, "reference_changed", "所选引用不属于当前任务的知识库范围")
        if ref_identity(dumped) not in allowed_new_keys:
            raise PaError(409, "reference_changed", "所选摘录未来自当前合法检索候选或已过期，请重新查找核对")

    verified = verify_references(conn, new_items, task_source_id)
    hydrated_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in verified["items"]:
        if item["state"] not in ("current", "pending"):
            raise PaError(409, "reference_changed", "所选引用状态已变化或不可用，请重新查找核对")
        ref_dict = dict(item["ref"])
        ref_dict["name"] = item.get("current_name") or item["name"]
        ref_dict["page"] = item.get("page")
        ref_dict["sheet"] = item.get("sheet")
        hydrated_by_key[ref_identity(ref_dict)] = ref_dict

    final_refs: list[dict[str, Any]] = []
    for entry in deduped:
        if "_pending_new" in entry:
            ident = ref_identity(entry["_pending_new"])
            final_refs.append(hydrated_by_key[ident])
        else:
            final_refs.append(entry)
    return final_refs
