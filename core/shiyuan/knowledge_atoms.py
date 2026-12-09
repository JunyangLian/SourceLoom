"""确定性知识引擎与候选知识治理（Phase 4A：Task 27–29）。

设计约束（对应 v0.6 文档）：

- 只物化可逐字核对、可定位原文的高价值知识；
- 不把每个 chunk / 实体提及 / 单元格都变成 KnowledgeAtom；
- 所有来源（规则、模型、Agent、用户）统一进入候选池，校验通过才晋升；
- 全部逻辑不依赖生成式模型，无 Key / 无网络时同样可用。

本模块只负责“产生、校验、存续”原子知识；检索输出由 knowledge_pack 组装。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid

from . import embedded, knowledge_governance, projects, query, store, structured

EXTRACTOR_VERSION = "1.1"
ATOM_SOURCE = "deterministic_rule"
TABLE_EXTS = {"csv", "tsv", "xlsx", "xls", "xlsm"}
MAX_CHUNKS_PER_ASSET = 4000
MAX_ATOMS_PER_ASSET = 120
MAX_TABLE_FIELDS = 40

KNOWLEDGE_TYPES = {
    "source_statement", "fact", "definition", "method", "parameter",
    "measurement", "conclusion", "event", "decision", "constraint",
    "task", "relation",
}

# 只有确定性来源允许自动晋升；模型/Agent 输出最多进入 needs_review。
_AUTO_PROMOTE_SOURCES = {
    "deterministic_rule", "native_parser", "table_extraction", "user_confirmed",
}

# 抽取器能力声明：明确可处理类型、晋升条件与已知失败，避免“所有类型都靠一条正则”。
EXTRACTORS = {
    "native_metadata_extractor": {
        "knowledge_types": {"fact"},
        "predicates": {"document_metadata"},
        "auto_promote": True,
        "precondition": "当前内容版本存在 chunk",
        "known_failure": "标题缺失时退回文件名",
    },
    "numeric_statement_extractor": {
        "knowledge_types": {"measurement"},
        "predicates": {"value"},
        "auto_promote": True,
        "precondition": "主体 + 明确系动词 + 数值 + 单位；非否定、非推测、非引用他人研究",
        "known_failure": "表格单元格、邻接数值、跨句指代不抽取",
    },
    "definition_extractor": {
        "knowledge_types": {"definition"},
        "predicates": {"defined_as"},
        "auto_promote": True,
        "precondition": "主体 + 是指/定义为；非否定、非推测",
        "known_failure": "长定义截断；嵌套定义只取第一层",
    },
    "identifier_extractor": {
        "knowledge_types": {"relation"},
        "predicates": {"mentions_doi"},
        "auto_promote": True,
        "precondition": "正文出现 DOI 标识符",
        "known_failure": "只记录提及关系，不判断 DOI 内容真伪",
    },
    "table_record_extractor": {
        "knowledge_types": {"fact"},
        "predicates": {"table_field"},
        "auto_promote": True,
        "precondition": "仅表头字段；不逐单元格物化",
        "known_failure": "单元格值、合并表头、公式缓存值不进入原子知识",
    },
}

_PREDICATE_RULES = {
    "measurement": {"value"},
    "definition": {"defined_as"},
    "fact": {"document_metadata", "table_field"},
    "relation": {"mentions_doi"},
}

# 否定、推测与他人研究：保留原文，但不生成确定性结构化事实。
_NEGATION = re.compile(
    r"(?:未|并未|尚未|从未|没有|不曾)(?:使用|采用|检测|发现|纳入|采集|保留|达到|是|为)"
    r"|(?:并非|不是|不属于|不支持|不能|不会)")
_UNCERTAIN = re.compile(
    r"(?:可能|或许|也许|推测|估计|预计|疑似|有待|尚不|不确定|大约|约)")
_EXTERNAL_REFERENCE = re.compile(
    r"(?:研究表明|研究显示|据报道|文献显示|已有研究|前人研究|引自|参考了)")


_UNITS = (
    "个", "例", "份", "条", "对", "次", "人", "只", "株", "尾", "张", "台",
    "套", "天", "小时", "分钟", "秒", "年", "月", "日", "%", "‰",
    "Gb", "Mb", "kb", "bp", "kg", "mg", "cm", "mm", "m", "g", "L", "mL",
)
_UNIT_PATTERN = "|".join(
    re.escape(unit) for unit in sorted(_UNITS, key=len, reverse=True))

_MEASUREMENT = re.compile(
    r"(?P<subject>[^，。；：\s]{2,24}?)"
    r"(?:共|总计|合计|一共)?"
    r"(?:为|是|达到|达|有|包含|保留|采集|检测到|产生|使用|用了)\s*"
    r"(?P<value>\d[\d,]*(?:\.\d+)?)\s*"
    rf"(?P<unit>{_UNIT_PATTERN})"
)
_DEFINITION = re.compile(
    r"(?P<subject>[^，。；：\s]{2,24}?)"
    r"(?:是指|指的是|定义为|被定义为)"
    r"(?P<definition>[^。；\n]{2,80})"
)
_DOI = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
_GENERIC_SUBJECTS = {"它", "这些", "那些", "其中", "该值", "该数", "结果", "数据"}


def _now() -> str:
    return store.now_iso()


def _hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _evidence_id(atom_id: str, evidence: dict) -> str:
    key = "|".join(str(evidence.get(name) or "") for name in
                   ("asset_id", "chunk_id", "quote"))
    return "ev_" + hashlib.sha1(f"{atom_id}|{key}".encode("utf-8")).hexdigest()[:16]


def _asset_available(conn: sqlite3.Connection, asset_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM asset_locations WHERE asset_id = ?"
        " AND availability = 'AVAILABLE' LIMIT 1", (asset_id,)).fetchone()
    return row is not None


def _quote_in_text(quote: str, text: str) -> bool:
    if not quote:
        return False
    return re.sub(r"\s+", "", quote) in re.sub(r"\s+", "", text or "")


def _validate(conn: sqlite3.Connection, payload: dict,
              evidence: list[dict], source: str = "") -> list[str]:
    """结构 + 证据校验；返回错误列表，空列表表示可以晋升。"""
    errors: list[str] = []
    if payload.get("knowledge_type") not in KNOWLEDGE_TYPES:
        errors.append("unsupported_knowledge_type")
    if source in _AUTO_PROMOTE_SOURCES:
        allowed = _PREDICATE_RULES.get(payload.get("knowledge_type"))
        if allowed and payload.get("predicate") not in allowed:
            errors.append("unsupported_predicate")
    statement = (payload.get("statement") or "").strip()
    if not statement:
        errors.append("empty_statement")
    elif len(statement) > 500:
        errors.append("statement_too_long")
    if not evidence:
        errors.append("missing_evidence")
    quotes: list[str] = []
    for item in evidence:
        asset_id = str(item.get("asset_id") or "")
        if not asset_id or not _asset_available(conn, asset_id):
            errors.append("asset_unavailable")
            continue
        chunk_id = item.get("chunk_id")
        if chunk_id:
            row = conn.execute(
                "SELECT text, asset_id FROM chunks WHERE chunk_id = ?",
                (chunk_id,)).fetchone()
            if row is None:
                errors.append("chunk_missing")
            elif row["asset_id"] != asset_id:
                errors.append("chunk_asset_mismatch")
            elif not _quote_in_text(str(item.get("quote") or ""), row["text"]):
                errors.append("quote_not_found")
        elif not item.get("locator"):
            errors.append("missing_locator")
        quote = re.sub(r"\s+", "", str(item.get("quote") or ""))
        quotes.append(quote)
        if payload.get("value_type") == "number":
            value = payload.get("value")
            candidates = {str(value), str(int(value))} if isinstance(value, (int, float)) else {str(value)}
            if not any(candidate.replace(",", "") in quote.replace(",", "")
                       for candidate in candidates):
                errors.append("value_not_in_quote")
            unit = str(payload.get("unit") or "")
            if unit and unit not in quote:
                errors.append("unit_not_in_quote")
    if (source in _AUTO_PROMOTE_SOURCES
            and payload.get("knowledge_type") in {"measurement", "definition"}):
        subject = re.sub(r"\s+", "", str(payload.get("subject") or ""))
        if subject and not any(subject in quote for quote in quotes):
            errors.append("subject_not_in_quote")
    return sorted(set(errors))


def _merge_evidence(conn: sqlite3.Connection, atom_id: str,
                    evidence: list[dict]) -> int:
    added = 0
    now = _now()
    for item in evidence:
        evidence_id = _evidence_id(atom_id, item)
        cursor = conn.execute(
            "INSERT INTO knowledge_atom_evidence"
            " (evidence_id, atom_id, asset_id, version_id, chunk_id, page, sheet,"
            "  char_start, char_end, quote, locator_json, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (evidence_id) DO NOTHING",
            (evidence_id, atom_id, item.get("asset_id"), item.get("version_id"),
             item.get("chunk_id"), item.get("page"), item.get("sheet"),
             item.get("char_start"), item.get("char_end"),
             item.get("quote") or "", json.dumps(item.get("locator") or {},
                                                 ensure_ascii=False), now))
        added += cursor.rowcount
    return added


def submit(conn: sqlite3.Connection, payload: dict, *,
           source: str = ATOM_SOURCE, evidence: list[dict] | None = None,
           agent_identifier: str | None = None,
           request_id: str | None = None) -> dict:
    """统一候选入口：先入候选池，再校验、去重、晋升。"""
    evidence = evidence or []
    now = _now()
    payload = {
        "knowledge_type": payload.get("knowledge_type") or "fact",
        "subject": payload.get("subject") or "",
        "predicate": payload.get("predicate") or "",
        "value": payload.get("value"),
        "value_type": payload.get("value_type") or "",
        "unit": payload.get("unit") or "",
        "qualifiers": payload.get("qualifiers") or {},
        "statement": (payload.get("statement") or "").strip(),
    }
    content_hash = _hash(payload)
    candidate_id = "kc_" + uuid.uuid4().hex[:16]
    assessment = knowledge_governance.assess(
        payload, evidence, source, deterministic_sources=_AUTO_PROMOTE_SOURCES)
    conn.execute(
        "INSERT INTO knowledge_candidates"
        " (candidate_id, knowledge_type, statement, payload_json, source,"
        "  agent_identifier, request_id, status, tier, verification_level,"
        "  priority, evidence_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)",
        (candidate_id, payload["knowledge_type"], payload["statement"],
         json.dumps(payload, ensure_ascii=False), source, agent_identifier,
         request_id, assessment["tier"], assessment["verification_level"],
         assessment["priority"],
         json.dumps(evidence, ensure_ascii=False), now, now))

    errors = _validate(conn, payload, evidence, source=source)
    if errors:
        conn.execute(
            "UPDATE knowledge_candidates SET status = 'rejected', reason = ?,"
            " updated_at = ? WHERE candidate_id = ?",
            (",".join(errors), now, candidate_id))
        knowledge_governance.event(conn, candidate_id, "assess",
                                   reason=",".join(errors))
        return {"candidate_id": candidate_id, "status": "rejected",
                "reason": errors, "atom_id": None}

    existing = conn.execute(
        "SELECT atom_id FROM knowledge_atoms WHERE content_hash = ?",
        (content_hash,)).fetchone()
    if existing is not None:
        atom_id = existing["atom_id"]
        _merge_evidence(conn, atom_id, evidence)
        conn.execute(
            "UPDATE knowledge_candidates SET status = 'merged', atom_id = ?,"
            " updated_at = ? WHERE candidate_id = ?", (atom_id, now, candidate_id))
        knowledge_governance.event(conn, candidate_id, "merge",
                                   reason="duplicate_content_hash")
        return {"candidate_id": candidate_id, "status": "merged",
                "reason": [], "atom_id": atom_id}

    semantic_blocked = False
    if source in _AUTO_PROMOTE_SOURCES or assessment["eligible_auto"]:
        quotes = "".join(re.sub(r"\s+", "", str(item.get("quote") or ""))
                         for item in evidence if item.get("quote"))
        if quotes and payload["statement"]:
            outcome = embedded.verify(quotes[:2000], payload["statement"])
            if outcome.get("status") == "ok" and not outcome.get("supported"):
                semantic_blocked = True

    promote = ((source in _AUTO_PROMOTE_SOURCES
                or assessment["eligible_auto"])
               and not semantic_blocked)
    atom_id = "kn_" + content_hash[:16]
    has_quote = any(item.get("chunk_id") for item in evidence)
    verification = (assessment["verification_level"] if promote
                    else "reference_validated")
    if promote and verification == "reference_validated":
        verification = "source_supported" if has_quote else "structure_validated"
    conn.execute(
        "INSERT INTO knowledge_atoms"
        " (atom_id, knowledge_type, subject, predicate, value_json, value_type,"
        "  unit, qualifiers_json, statement, origin_method, origin_provider,"
        "  origin_model, extractor_version, lifecycle_status, verification_level,"
        "  content_hash, recorded_at, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'none', NULL, ?, ?, ?, ?, ?, ?, ?)",
        (atom_id, payload["knowledge_type"], payload["subject"],
         payload["predicate"],
         json.dumps(payload["value"], ensure_ascii=False)
         if payload["value"] is not None else None,
         payload["value_type"], payload["unit"],
         json.dumps(payload["qualifiers"], ensure_ascii=False),
         payload["statement"], source, EXTRACTOR_VERSION,
         "active" if promote else "pending_review", verification,
         content_hash, now, now, now))
    _merge_evidence(conn, atom_id, evidence)
    status = "promoted" if promote else knowledge_governance.REVIEW_STATUS
    reason_text = ",".join(assessment["reasons"]) or "auto_verified"
    if semantic_blocked:
        reason_text += ",semantic_not_supported"
    conn.execute(
        "UPDATE knowledge_candidates SET status = ?, atom_id = ?, reason = ?,"
        " updated_at = ? WHERE candidate_id = ?",
        (status, atom_id, reason_text, now, candidate_id))
    knowledge_governance.event(
        conn, candidate_id, "promote_auto" if promote else "assess",
        reason=reason_text)
    reasons = list(assessment["reasons"])
    if semantic_blocked:
        reasons.append("semantic_not_supported")
    return {"candidate_id": candidate_id, "status": status,
            "reason": reasons, "atom_id": atom_id}


def purge_asset(conn: sqlite3.Connection, asset_id: str) -> None:
    """文件内容变化：撤回该资产贡献的证据；无其他来源的知识随之失效。"""
    conn.execute(
        "DELETE FROM knowledge_atom_evidence WHERE asset_id = ?", (asset_id,))
    conn.execute(
        "DELETE FROM knowledge_atoms WHERE NOT EXISTS"
        " (SELECT 1 FROM knowledge_atom_evidence e"
        "  WHERE e.atom_id = knowledge_atoms.atom_id)")
    conn.execute(
        "DELETE FROM knowledge_atom_assets WHERE asset_id = ?", (asset_id,))


def _sentences(text: str) -> list[str]:
    parts = re.split(r"[。！？；\n]", text or "")
    return [part.strip() for part in parts if 8 <= len(part.strip()) <= 200]


def _subject_ok(subject: str) -> bool:
    cleaned = subject.strip(" ，,、：:")
    return len(cleaned) >= 2 and cleaned not in _GENERIC_SUBJECTS


def _chunk_evidence(chunk: sqlite3.Row, quote: str,
                    locator: dict | None = None) -> dict:
    return {
        "asset_id": chunk["asset_id"],
        "version_id": chunk["version_id"],
        "chunk_id": chunk["chunk_id"],
        "page": chunk["page"],
        "sheet": chunk["sheet"],
        "char_start": chunk["char_start"],
        "char_end": chunk["char_end"],
        "quote": quote,
        "locator": locator or {},
    }


def _extract_chunk(conn: sqlite3.Connection, asset_name: str,
                   chunk: sqlite3.Row, budget: int) -> int:
    """从一个 chunk 抽取数值陈述、定义与 DOI 关系；返回新增候选数。"""
    text = chunk["text"] or ""
    added = 0
    for sentence in _sentences(text):
        if added >= budget:
            break
        # 否定、推测、引用他人研究：保留原文，不生成确定性结构化事实。
        unsafe = bool(_NEGATION.search(sentence)
                      or _UNCERTAIN.search(sentence)
                      or _EXTERNAL_REFERENCE.search(sentence))
        match = _MEASUREMENT.search(sentence) if not unsafe else None
        if match and _subject_ok(match.group("subject")):
            raw = match.group("value").replace(",", "")
            try:
                value = float(raw) if "." in raw else int(raw)
            except ValueError:
                continue
            subject = match.group("subject").strip(" ，,、：:")
            result = submit(conn, {
                "knowledge_type": "measurement",
                "subject": subject,
                "predicate": "value",
                "value": value,
                "value_type": "number",
                "unit": match.group("unit"),
                "qualifiers": {},
                "statement": sentence,
            }, evidence=[_chunk_evidence(chunk, sentence)])
            added += 1 if result["status"] != "rejected" else 0
            continue
        match = _DEFINITION.search(sentence) if not unsafe else None
        if match and _subject_ok(match.group("subject")):
            subject = match.group("subject").strip(" ，,、：:")
            definition = match.group("definition").strip()
            result = submit(conn, {
                "knowledge_type": "definition",
                "subject": subject,
                "predicate": "defined_as",
                "value": definition,
                "value_type": "string",
                "qualifiers": {},
                "statement": sentence,
            }, evidence=[_chunk_evidence(chunk, sentence)])
            added += 1 if result["status"] != "rejected" else 0
            continue
        for doi in _DOI.findall(sentence):
            result = submit(conn, {
                "knowledge_type": "relation",
                "subject": asset_name,
                "predicate": "mentions_doi",
                "value": doi.rstrip(".,;)"),
                "value_type": "string",
                "qualifiers": {},
                "statement": sentence,
            }, evidence=[_chunk_evidence(chunk, sentence)])
            added += 1 if result["status"] != "rejected" else 0
            break
    return added


def _extract_table_fields(conn: sqlite3.Connection, location_id: str,
                          chunks: list[sqlite3.Row], budget: int) -> int:
    """只物化表头字段与结构，不逐单元格生成知识。"""
    if budget <= 0 or not chunks:
        return 0
    try:
        info, rows, _truncated = structured.load_table(
            conn, location_id=location_id)
    except structured.StructuredError:
        return 0
    if not rows:
        return 0
    header = [str(value).strip() for value in rows[0]][:MAX_TABLE_FIELDS]
    added = 0
    for index, field in enumerate(header):
        if added >= budget:
            break
        if not field or len(field) > 60:
            continue
        holder = next((chunk for chunk in chunks if field in (chunk["text"] or "")), None)
        if holder is None:
            continue
        result = submit(conn, {
            "knowledge_type": "fact",
            "subject": info["name"],
            "predicate": "table_field",
            "value": {"field": field, "column": index,
                      "sheet": info.get("sheet") or "", "rows": max(0, len(rows) - 1)},
            "value_type": "object",
            "qualifiers": {"sheet": info.get("sheet") or ""},
            "statement": f"{info['name']} 的表格字段包含 {field}。",
        }, source="table_extraction",
            evidence=[_chunk_evidence(
                holder, field,
                {"sheet": info.get("sheet") or "", "column": index})])
        added += 1 if result["status"] != "rejected" else 0
    return added


def extract_asset(conn: sqlite3.Connection, asset_id: str) -> dict:
    """抽取单个资产当前版本的知识；重复调用幂等。"""
    location = conn.execute(
        "SELECT l.location_id, l.path, l.ext, v.version_id"
        " FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE v.asset_id = ? AND v.is_current = 1"
        "   AND l.availability = 'AVAILABLE'"
        " ORDER BY l.last_seen_at DESC LIMIT 1", (asset_id,)).fetchone()
    if location is None:
        return {"asset_id": asset_id, "atoms": 0, "skipped": "no_current_version"}
    purge_asset(conn, asset_id)
    chunks = conn.execute(
        "SELECT chunk_id, asset_id, version_id, text, page, sheet,"
        " char_start, char_end FROM chunks WHERE version_id = ?"
        " ORDER BY ordinal LIMIT ?", (location["version_id"],
                                     MAX_CHUNKS_PER_ASSET)).fetchall()
    name = (location["path"] or "").rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    before = conn.execute("SELECT COUNT(*) FROM knowledge_atoms").fetchone()[0]
    if chunks:
        title = conn.execute(
            "SELECT title FROM document_sections WHERE version_id = ?"
            " ORDER BY level, ordinal LIMIT 1",
            (location["version_id"],)).fetchone()
        title = (title["title"] if title else "") or name.rsplit(".", 1)[0]
        submit(conn, {
            "knowledge_type": "fact",
            "subject": name,
            "predicate": "document_metadata",
            "value": {"title": title, "ext": location["ext"],
                      "chunks": len(chunks)},
            "value_type": "object",
            "qualifiers": {},
            "statement": f"{name} 的文档标题为 {title}。",
        }, source="native_parser", evidence=[_chunk_evidence(
            chunks[0], title if title in (chunks[0]["text"] or "")
            else (chunks[0]["text"] or "")[:80])])
    budget = MAX_ATOMS_PER_ASSET
    for chunk in chunks:
        if budget <= 0:
            break
        budget -= _extract_chunk(conn, name, chunk, budget)
    if (location["ext"] or "").lower() in TABLE_EXTS and budget > 0:
        _extract_table_fields(conn, location["location_id"], chunks, budget)
    after = conn.execute("SELECT COUNT(*) FROM knowledge_atoms").fetchone()[0]
    count = conn.execute(
        "SELECT COUNT(*) FROM knowledge_atom_evidence WHERE asset_id = ?",
        (asset_id,)).fetchone()[0]
    conn.execute(
        "INSERT INTO knowledge_atom_assets (asset_id, version_id, state,"
        " atom_count, updated_at) VALUES (?, ?, 'done', ?, ?)"
        " ON CONFLICT(asset_id) DO UPDATE SET version_id = excluded.version_id,"
        " state = 'done', atom_count = excluded.atom_count,"
        " updated_at = excluded.updated_at",
        (asset_id, location["version_id"], count, _now()))
    return {"asset_id": asset_id, "atoms": max(0, after - before),
            "evidence": count, "skipped": None}


def pending_assets(conn: sqlite3.Connection, limit: int = 2000) -> list[sqlite3.Row]:
    """当前版本尚未抽取知识的资产。"""
    return conn.execute(
        "SELECT v.asset_id, v.version_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE v.is_current = 1 AND l.availability = 'AVAILABLE'"
        "   AND NOT EXISTS (SELECT 1 FROM knowledge_atom_assets k"
        "     WHERE k.asset_id = v.asset_id AND k.version_id = v.version_id)"
        " GROUP BY v.asset_id, v.version_id"
        " ORDER BY MAX(l.last_seen_at) DESC LIMIT ?", (limit,)).fetchall()


def pending_count(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM (SELECT v.asset_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE v.is_current = 1 AND l.availability = 'AVAILABLE'"
        "   AND NOT EXISTS (SELECT 1 FROM knowledge_atom_assets k"
        "     WHERE k.asset_id = v.asset_id AND k.version_id = v.version_id)"
        " GROUP BY v.asset_id, v.version_id)").fetchone()[0]


def backfill(conn: sqlite3.Connection, limit: int = 2000) -> dict:
    """按资产补齐知识抽取；每轮有上限，避免一次维护长时间占库。"""
    rows = pending_assets(conn, limit)
    result = {"assets": 0, "atoms": 0, "processed": len(rows),
              "remaining": pending_count(conn)}
    for row in rows:
        try:
            outcome = extract_asset(conn, row["asset_id"])
        except Exception:
            conn.execute(
                "INSERT INTO knowledge_atom_assets (asset_id, version_id, state,"
                " atom_count, updated_at) VALUES (?, ?, 'failed', 0, ?)"
                " ON CONFLICT(asset_id) DO UPDATE SET version_id = excluded.version_id,"
                " state = 'failed', updated_at = excluded.updated_at",
                (row["asset_id"], row["version_id"], _now()))
            continue
        result["assets"] += 1
        result["atoms"] += outcome.get("atoms", 0)
        if outcome.get("skipped"):
            result["assets"] -= 1
    conn.commit()
    result["remaining"] = pending_count(conn)
    return result


def _atom_dict(row: sqlite3.Row) -> dict:
    return {
        "atom_id": row["atom_id"],
        "knowledge_type": row["knowledge_type"],
        "subject": row["subject"],
        "predicate": row["predicate"],
        "value": json.loads(row["value_json"]) if row["value_json"] else None,
        "value_type": row["value_type"],
        "unit": row["unit"],
        "qualifiers": json.loads(row["qualifiers_json"] or "{}"),
        "statement": row["statement"],
        "origin": {"method": row["origin_method"],
                   "provider": row["origin_provider"],
                   "model": row["origin_model"],
                   "extractor_version": row["extractor_version"]},
        "lifecycle_status": row["lifecycle_status"],
        "verification_level": row["verification_level"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "recorded_at": row["recorded_at"],
    }


def search(conn: sqlite3.Connection, text: str, *, limit: int = 10,
           project_id: str | None = None,
           allowed_assets: set[str] | None = None) -> dict:
    """在正式知识里做词面匹配；只返回 active 且证据可见的知识。"""
    text = (text or "").strip()
    limit = max(1, min(limit, 50))
    if not text:
        return {"query": text, "total": 0, "items": [], "scope": "global"}
    terms = [term for term in query.analyze(text)["variants"] if len(term) >= 2][:8]
    if not terms:
        return {"query": text, "total": 0, "items": [], "scope": "global"}
    if allowed_assets is not None:
        scope = "provided"
        allowed = allowed_assets
    else:
        scope = projects.scope_for(conn, project_id, None)
        allowed = projects.allowed_assets(conn, project_id, scope)
    clauses = []
    params: list[str] = []
    for term in terms:
        clauses.append("(statement LIKE ? OR subject LIKE ? OR predicate LIKE ?)")
        like = f"%{term}%"
        params.extend([like, like, like])
    rows = conn.execute(
        "SELECT * FROM knowledge_atoms WHERE lifecycle_status = 'active'"
        f" AND ({' OR '.join(clauses)}) LIMIT 500", params).fetchall()

    # 批量取证据资产，避免项目范围内逐原子 N+1 查询。
    visible_assets: dict[str, set[str]] = {}
    if allowed is not None and rows:
        atom_ids = [row["atom_id"] for row in rows]
        marks = ",".join("?" for _ in atom_ids)
        for evidence in conn.execute(
                "SELECT atom_id, asset_id FROM knowledge_atom_evidence"
                f" WHERE atom_id IN ({marks})", atom_ids):
            visible_assets.setdefault(evidence["atom_id"], set()).add(
                evidence["asset_id"])

    scored: list[tuple[int, sqlite3.Row]] = []
    lowered = text.lower()
    for row in rows:
        haystack = f"{row['subject']} {row['predicate']} {row['statement']}".lower()
        hits = sum(1 for term in terms if term.lower() in haystack)
        if not hits:
            continue
        if allowed is not None:
            visible = visible_assets.get(row["atom_id"], set())
            if not visible & allowed:
                continue
        score = hits * 10 + (5 if lowered in haystack else 0)
        scored.append((score, row))
    scored.sort(key=lambda item: (-item[0], item[1]["atom_id"]))
    selected = scored[:limit]
    evidence_map: dict[str, list[dict]] = {}
    if selected:
        selected_ids = [row["atom_id"] for _, row in selected]
        marks = ",".join("?" for _ in selected_ids)
        for evidence in conn.execute(
                "SELECT * FROM knowledge_atom_evidence"
                f" WHERE atom_id IN ({marks}) ORDER BY created_at", selected_ids):
            evidence_map.setdefault(evidence["atom_id"], []).append({
                "evidence_id": evidence["evidence_id"],
                "asset_id": evidence["asset_id"],
                "chunk_id": evidence["chunk_id"],
                "page": evidence["page"],
                "sheet": evidence["sheet"],
                "quote": evidence["quote"],
                "locator": json.loads(evidence["locator_json"] or "{}"),
            })
    items = []
    for score, row in selected:
        item = _atom_dict(row)
        item["score"] = score
        item["evidence"] = evidence_map.get(row["atom_id"], [])[:3]
        items.append(item)
    return {"query": text, "total": len(items), "items": items,
            "scope": scope}


def coverage(conn: sqlite3.Connection) -> dict:
    total = conn.execute(
        "SELECT COUNT(*) FROM content_versions WHERE is_current = 1").fetchone()[0]
    done = conn.execute(
        "SELECT COUNT(*) FROM knowledge_atom_assets k JOIN content_versions v"
        " ON v.asset_id = k.asset_id AND v.version_id = k.version_id"
        " WHERE v.is_current = 1").fetchone()[0]
    return {"documents": total, "extracted": done,
            "pending": pending_count(conn)}


def stats(conn: sqlite3.Connection) -> dict:
    by_status = {
        row["lifecycle_status"]: row["n"] for row in conn.execute(
            "SELECT lifecycle_status, COUNT(*) AS n FROM knowledge_atoms"
            " GROUP BY lifecycle_status")
    }
    by_type = {
        row["knowledge_type"]: row["n"] for row in conn.execute(
            "SELECT knowledge_type, COUNT(*) AS n FROM knowledge_atoms"
            " WHERE lifecycle_status = 'active' GROUP BY knowledge_type")
    }
    candidates = {
        row["status"]: row["n"] for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM knowledge_candidates"
            " GROUP BY status")
    }
    return {
        "atoms": sum(by_status.values()),
        "by_status": by_status,
        "by_type": by_type,
        "evidence": conn.execute(
            "SELECT COUNT(*) FROM knowledge_atom_evidence").fetchone()[0],
        "candidates": candidates,
        "coverage": coverage(conn),
    }
