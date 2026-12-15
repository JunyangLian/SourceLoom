"""Local cross-condition retrieval. Persist queries and filters only, never result bodies."""
from __future__ import annotations

import re
import time
from collections import Counter
from pathlib import Path

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import query, search, smart_intent, smart_model, store

MAX_DOCS = 160
MAX_CHUNKS = 160
MAX_TURNS = 60
_PAPER = re.compile(r"论文|学位论文|学术期刊|摘\s*要\s*[:：]|关键词\s*[:：]|\babstract\b|\bdoi\s*:|10\.\d{4,9}/", re.I)
_PUB = re.compile(r"(?:发表(?:时间|日期|年份|于)?|出版(?:时间|日期|年份|于)?|刊发(?:日期|于)?|"
                  r"published(?:\s+online)?(?:\s+on)?|publication date)\s*[:：]?\s*"
                  r"(?:[a-z0-9 ,./-]{0,18}?)((?:19|20)\d\d)(?!\d)|"
                  r"((?:19|20)\d\d)年(?:\d{1,2}月)?(?:\d{1,2}日)?(?:发表|出版|刊发)", re.I)
_NEG = re.compile(
    r"(?:并未|没有|不曾|不|未|无需|并非|未曾|"
    r"did\s+not|does\s+not|do\s+not|without(?:\s+(?:using|applying|employing|adopting))?|"
    r"not\s+(?:using|applying|employing|adopting)|never(?:\s+(?:use[sd]?|appl(?:y|ied)|employ(?:ed)?|adopt(?:ed)?))?)\s*"
    r"(?:(?:采用|使用|应用|基于|利用|运用|用|use|apply|employ|adopt)\s*)?[^，。；\n.!?;]{0,9}$",
    re.I,
)
_TERM_NEG = re.compile(
    r"(?:并未|没有|不含|不包含|不涉及|未含|未包含|未提供|缺乏|缺少|尚不是?|并非|不是|without|lack(?:s|ing)?|no)\s*[^，。；\n.!?;]{0,4}$",
    re.I,
)
_USE = re.compile(r"(?:采用|使用|运用|应用|利用|选用|基于|通过|借助|方法[:：]|"
                  r"\b(?:use[sd]?|using|apply|applied|adopt(?:ed)?|based on|employ(?:ed|s)?|with)\b)"
                  r"[^。；，\n.!?;]{0,36}$", re.I)

_FORMAL_TERM = re.compile(
    r"^(?:正式(?:版(?:本)?|定稿|发布版|生效版|签署版|.{0,12}(?:合同|协议书?|合约|批复|方案|报告|通知|纪要|公告|规范|制度|文件|文书|文本|标准|计划|预算|确认单))"
    r"|.*(?:定稿|终版))$",
    re.I,
)
_NON_FORMAL_REQUEST = re.compile(
    r"草稿|草案|初稿|征求意见稿|讨论稿|审阅稿|修订稿|试行稿|模板|模版|范本|样本|draft|template",
    re.I,
)
_NON_FORMAL_MARKERS = re.compile(
    r"征求意见稿|讨论稿|审阅稿|修订稿|试行稿|草稿|草案|初稿|模板|模版|范本|样本|"
    r"未定稿|尚未生效|未生效|尚未签署|未签署|禁止用于正式签署|前置阶段|(?<![a-z])(?:draft|template)(?![a-z])",
    re.I,
)
_STEM_NON_FORMAL = re.compile(
    r"(?<!非)(?:征求意见稿|讨论稿|审阅稿|修订稿|试行稿|草稿|草案|初稿|模板|模版|范本|(?<![a-z0-9])(?:draft|template|sample)(?![a-z0-9]))",
    re.I,
)
_SUPERSEDED_DRAFT = re.compile(
    r"(?:此前|原|旧|历史|前期|上版|先前|之前).{0,10}(?:征求意见稿|讨论稿|草稿|草案|初稿|模板|模版).{0,16}(?:已废止|作废|废止|已替代|替代|已取代|取代|停用|失效|不再适用)"
    r"|(?:已废止|废止|作废|已替代|替代|已取代|取代)(?:(?:旧|原|此前|上述)?(?:征求意见稿|讨论稿|草稿|草案|初稿|模板|模版)(?:[、,和与及])*)+"
    r"|(?:非|不是|并非)(?:草稿|草案|模板|模版)",
    re.I,
)
_INLINE_NON_FORMAL_SUFFIX = re.compile(
    r"^\s*(?:[（(\[【]\s*)?(?:征求意见稿|讨论稿|审阅稿|修订稿|试行稿|草稿|草案|初稿|模板|模版|范本)",
    re.I,
)
_STATUS_BAR_LINE = re.compile(
    r"^(?:文件|文档)?(?:状态|版本|性质|用途|类型|效力|阶段|说明|status|version|document\s+type)\s*[:：]\s*(.+)$",
    re.I,
)
_DOC_FAMILIES = (
    ("contract", re.compile(r"(?:采购|服务|外包|劳务|技术|框架)?(?:合同|协议书?|合约)")),
    ("approval", re.compile(r"(?:立项)?批复")),
    ("plan", re.compile(r"(?:技术|实施|建设|采购)?方案")),
    ("minutes", re.compile(r"(?:评审|专题|项目)?会议纪要|纪要")),
    ("report", re.compile(r"(?:财务|审计|评估|研究|年度|信用评级|调研|测试|验收)?报告")),
    ("notice", re.compile(r"通知|公告")),
    ("memo", re.compile(r"备忘录")),
    ("application", re.compile(r"(?:立项)?(?:申请|请示)")),
)
_EXPLICIT_SELF_DOC = re.compile(
    r"本(?:文件|文档|文|材料|报告|合同|协议|方案|纪要|公告)?(?:为|系|属于).{0,20}?"
    r"((?:评估|调研|研究|审计|测试|验收)?报告|(?:评审|专题)?会议纪要|备忘录|公告|通知|(?:立项)?(?:申请|请示))"
)


def _doc_family(text: str) -> str | None:
    clean = re.sub(r"[（(\[【][^）)\]】]{1,24}[）)\]】]\s*$", "", text.strip())
    best: tuple[int, str] | None = None
    for fam, pat in _DOC_FAMILIES:
        for m in pat.finditer(clean):
            if m.end() >= len(clean) - 2 and (best is None or m.end() > best[0]):
                best = (m.end(), fam)
    return best[1] if best else None


def _strip_superseded(text: str) -> str:
    return _SUPERSEDED_DRAFT.sub(" ", text)


def _make_conflict_ev(i: int, row: dict | None, text: str, start: int, end: int, reason: str) -> dict:
    if row is None:
        return {"index": i, "chunk_id": "", "page": None, "sheet": None, "offset": 0,
                "snippet": text[:148], "match": text[start:end], "conflict": True, "conflict_reason": reason}
    body = row["text"]
    a, b = max(0, start - 32), min(len(body), end + 80)
    if a < 18:
        a = 0
    return {"index": i, "chunk_id": row["chunk_id"], "page": row["page"], "sheet": row["sheet"],
            "offset": row["char_start"] + start, "snippet": body[a:b],
            "match": body[start:end] or text[start:end], "conflict": True, "conflict_reason": reason}


def _detect_formal_conflict(name: str, chunks: list[dict], cond: dict, i: int) -> dict | None:
    """区分文件身份/状态栏与正文提及：用户明确要求正式文档时，识别草稿/模板/征求意见稿或异类文书冲突。"""
    terms = cond.get("terms") or []
    formal_term = next((t for t in terms if _FORMAL_TERM.search(t)), None)
    if not formal_term or any(_NON_FORMAL_REQUEST.search(t) for t in terms):
        return None
    req_fam = _doc_family(formal_term)
    first_chunk = chunks[0] if chunks else None
    head_text = (first_chunk["text"] if first_chunk else "")[:600]
    non_empty = [ln.strip() for ln in head_text.splitlines() if ln.strip()]

    if non_empty:
        raw_title = non_empty[0]
        clean_title = raw_title.lstrip("# \t")
        title_start = head_text.find(raw_title)
        m_title = _NON_FORMAL_MARKERS.search(_strip_superseded(clean_title))
        if m_title:
            pos = head_text.find(m_title[0], max(0, title_start))
            pos = max(0, pos if pos >= 0 else title_start)
            reason = f"标题标明为“{m_title[0]}”，非正式版本"
            return {"reason": reason, "evidence": _make_conflict_ev(
                i, first_chunk, head_text, pos, pos + len(m_title[0]), reason,
            )}
        if req_fam:
            title_fam = _doc_family(clean_title)
            if title_fam and title_fam != req_fam:
                pos = max(0, title_start)
                reason = f"文档标题属于另一文书类型，非{formal_term}"
                return {"reason": reason, "evidence": _make_conflict_ev(
                    i, first_chunk, head_text, pos, pos + min(len(raw_title), 40), reason,
                )}

    for raw_line in non_empty[1:5]:
        line_pos = head_text.find(raw_line)
        if line_pos > 450:
            break
        m_bar = _STATUS_BAR_LINE.match(raw_line)
        if not m_bar:
            continue
        bar_val = m_bar[1]
        for sub in re.split(r"[，,；;。]+", bar_val):
            m_stat = _NON_FORMAL_MARKERS.search(_strip_superseded(sub))
            if m_stat:
                pos = head_text.find(m_stat[0], max(0, line_pos))
                pos = max(0, pos if pos >= 0 else line_pos)
                reason = f"状态说明标明为“{m_stat[0]}”，非正式版本"
                return {"reason": reason, "evidence": _make_conflict_ev(
                    i, first_chunk, head_text, pos, pos + len(m_stat[0]), reason,
                )}
        if req_fam:
            m_self = _EXPLICIT_SELF_DOC.search(bar_val)
            if m_self:
                self_fam = _doc_family(m_self[1])
                if self_fam and self_fam != req_fam:
                    pos = head_text.find(m_self[1], max(0, line_pos))
                    pos = max(0, pos if pos >= 0 else line_pos)
                    reason = f"说明栏标明本文为“{m_self[1]}”，与{formal_term}冲突"
                    return {"reason": reason, "evidence": _make_conflict_ev(
                        i, first_chunk, head_text, pos, pos + len(m_self[1]), reason,
                    )}

    stem = Path(name).stem
    m_stem = _STEM_NON_FORMAL.search(stem)
    if m_stem:
        reason = f"文件名标明为“{m_stem[0]}”，非正式版本"
        ev_text = non_empty[0] if non_empty else name
        return {"reason": reason, "evidence": _make_conflict_ev(
            i, first_chunk, head_text or name, 0, min(len(ev_text), 40), reason,
        )}
    return None


class Conflict(ValueError):
    pass


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(default="", max_length=400)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    remove: int | None = Field(default=None, ge=0, lt=10)

    @model_validator(mode="after")
    def valid_action(self):
        if bool(self.session_id) != (self.revision is not None):
            raise ValueError("继续检索需要会话编号与修订号")
        if self.remove is not None and (not self.session_id or self.text):
            raise ValueError("请单独提交移除条件操作")
        if not self.text and self.remove is None:
            raise ValueError("请输入检索内容")
        return self


def _pattern(terms):
    patterns = []
    for term in sorted(terms, key=len, reverse=True):
        word = re.escape(term).replace(r"\ ", r"\s+")
        if term[0].isascii() and term[0].isalnum():
            word = r"(?<![a-z0-9])" + word
        if term[-1].isascii() and term[-1].isalnum():
            word += r"(?![a-z0-9])"
        patterns.append(word)
    return re.compile("|".join(patterns), re.I)


def _pool(conn, clauses, expanded, source_id):
    params = []
    filters = ["s.state='active'", "l.availability='AVAILABLE'", "l.selected=1",
               "COALESCE(a.superseded_by,'')=''", "l.mtime_ns<=v.mtime_ns"]
    if source_id:
        filters.append("l.source_id=?")
        params.append(source_id)
    for c in clauses:
        if c["kind"] in ("format", "exclude_format"):
            filters.append("lower(l.ext)=ANY(?)" if c["kind"] == "format" else "NOT (lower(l.ext)=ANY(?))")
            params.append(c["terms"])
    sql = ("SELECT l.location_id,l.asset_id,l.path,l.ext,v.version_id"
           " FROM asset_locations l JOIN assets a ON a.asset_id=l.asset_id"
           " JOIN sources s ON s.source_id=l.source_id"
           " JOIN content_versions v ON v.asset_id=l.asset_id AND v.is_current=1"
           " WHERE " + " AND ".join(filters))
    rows = conn.execute(sql + " ORDER BY l.location_id LIMIT ?", [*params, MAX_DOCS + 1]).fetchall()
    # Small libraries can be verified exhaustively. For large libraries, merge
    # independently ranked lists before checking all conditions in each file.
    if len(rows) <= MAX_DOCS:
        return rows, False
    scores = Counter()
    anchors = [(words, cond.get("hints", [])) for cond, words in zip(clauses, expanded) if cond["kind"] in ("term", "method")]
    if not anchors:
        return rows[:MAX_DOCS], True
    for words, hints in anchors:
        best = {}
        for word in dict.fromkeys(words[:6] + hints):
            result = search.search(conn, word, limit=60, source_id=source_id, use_family=False,
                                   use_vector=False, drop_stale=True)
            for rank, hit in enumerate(result["items"]):
                lid = hit["location_id"]
                best[lid] = max(best.get(lid, 0), (1 if word in words else 0.25) / (30 + rank))
        scores.update(best)
    if not scores:
        return [], True
    ids = [lid for lid, _ in scores.most_common(MAX_DOCS)]
    return conn.execute(sql + " AND l.location_id=ANY(?)", [*params, ids]).fetchall(), True


def _evidence(i, row, match):
    body = row["text"]
    a, b = max(0, match.start() - 60), min(len(body), match.end() + 88)
    if a < 18:
        a = 0
    return {"index": i, "chunk_id": row["chunk_id"], "page": row["page"],
            "sheet": row["sheet"], "offset": row["char_start"] + match.start(),
            "snippet": body[a:b], "match": match[0]}


def _verify(doc, chunks, clauses, patterns, hints):
    name = Path(doc["path"]).name
    clipped = len(chunks) > MAX_CHUNKS
    evidence, matched, mentioned = {}, set(), set()
    status_conflicts: list[dict] = []
    explicit_non_formal = any(
        c["kind"] == "term" and any(_NON_FORMAL_REQUEST.search(t) for t in (c.get("terms") or []))
        for c in clauses
    )
    topical = {i for i, c in enumerate(clauses) if c["kind"] in ("term", "method")}
    for i, cond in enumerate(clauses):
        kind = cond["kind"]
        pattern = patterns[i]
        if kind == "term" and not explicit_non_formal:
            conflict = _detect_formal_conflict(name, chunks, cond, i)
            if conflict:
                ev = conflict["evidence"]
                evidence[i] = ev
                mentioned.add(i)
                status_conflicts.append({
                    "index": i, "reason": conflict["reason"],
                    "match": ev.get("match", ""), "snippet": ev.get("snippet", ""),
                })
                continue
        if kind == "prefer" and cond.get("mode") == "format":
            if doc["ext"].lower() in cond["terms"]:
                matched.add(i)
            continue
        if kind in ("format", "exclude_format"):
            matched.add(i)
            continue
        if kind == "exclude" and pattern.search(name):
            return None
        if kind in ("term", "method") and pattern.search(name):
            mentioned.add(i)
        if kind == "paper" and "论文" in name:
            matched.add(i)
        if kind == "language" or (kind == "prefer" and cond.get("mode") == "language") or kind == "exclude_language":
            sample = "".join(ch["text"] for ch in chunks[:4])[:4000]
            en = len(re.findall("[a-zA-Z]", sample))
            zh = len(re.findall("[一-鿿]", sample))
            if en + zh >= 20:
                is_lang = (en > zh * 2) == (cond["terms"][0] == "英文")
                if kind == "exclude_language":
                    if is_lang:
                        return None
                    matched.add(i)
                elif is_lang:
                    matched.add(i)
            continue
        for row in chunks[:MAX_CHUNKS]:
            body = row["text"]
            if kind == "year":
                m = _PUB.search(body)
                if m:
                    year = int(m[1] or m[2])
                    if not (cond["start"] or 0) <= year <= (cond["end"] or 9999):
                        return None
                    matched.add(i)
                    evidence[i] = _evidence(i, row, m)
                    break
                continue
            if kind == "paper":
                m = _PAPER.search(body)
                if m:
                    matched.add(i)
                    evidence[i] = _evidence(i, row, m)
                    break
                continue
            for m in pattern.finditer(body):
                if m[0] == "did" and re.match(
                        r"\s+(?:not|the|they|we|you|this|a|an|it)\b", body[m.end():], re.I):
                    continue
                if kind == "exclude":
                    return None
                before = body[max(0, m.start()-64):m.start()]
                after = body[m.end():m.end()+35]
                negative = bool(_NEG.search(before) or re.match(
                    r"\s*(?:(?:is|was|were)\s+not\s+(?:used|applied)|未被(?:使用|采用))", after, re.I))
                if kind in ("method", "avoid_method") or cond.get("mode") == "method":
                    used = bool(_USE.search(before) or
                                re.match(r"\s*(?:was|is|were)\s+(?:used|adopted|applied)\b", after, re.I))
                    if re.search(r"参考文献|references\s*[:：]?|相关研究表明|已有研究", before, re.I):
                        used = False
                    if kind == "avoid_method":
                        if used and not negative:
                            return None
                        if negative:
                            matched.add(i)
                            evidence[i] = _evidence(i, row, m)
                        continue
                    if kind == "prefer" and (not used or negative):
                        continue
                    if not used or negative:
                        mentioned.add(i)
                        evidence.setdefault(i, _evidence(i, row, m))
                        continue
                elif kind in ("term", "prefer"):
                    near_before = body[max(0, m.start() - 16):m.start()]
                    if _TERM_NEG.search(near_before):
                        if kind == "prefer":
                            continue
                        mentioned.add(i)
                        evidence.setdefault(i, _evidence(i, row, m))
                        continue
                    if kind == "term" and not explicit_non_formal and _FORMAL_TERM.search(m[0]):
                        if _INLINE_NON_FORMAL_SUFFIX.match(after):
                            mentioned.add(i)
                            evidence.setdefault(i, _evidence(i, row, m))
                            continue
                matched.add(i)
                evidence[i] = _evidence(i, row, m)
                break
            if i in matched and kind != "avoid_method":
                break
        if i not in evidence and hints[i]:
            for row in chunks[:MAX_CHUNKS]:
                match = hints[i].search(row["text"])
                if match:
                    mentioned.add(i)
                    evidence[i] = {**_evidence(i, row, match), "hint": True}
                    break
        # A missing mention can exclude a keyword from the scanned text, but
        # cannot establish that a method was not used.
        if kind in ("exclude", "exclude_language") and chunks and not clipped:
            matched.add(i)
    if topical and not topical.intersection(matched | mentioned):
        return None
    optional = {i for i, c in enumerate(clauses) if c["kind"] == "prefer"}
    if not topical and not matched - optional:
        return None
    missing = sorted(set(range(len(clauses))) - matched - optional)
    level = "full" if not missing else "partial" if matched & topical or not topical else "related"
    return {**dict(doc), "name": name, "level": level, "missing": missing,
            "preferred": len(optional & matched),
            "status_conflicts": status_conflicts,
            "evidence": [evidence[i] for i in sorted(evidence)], "clipped": clipped}


def _check_scope(conn, source_id):
    if source_id:
        source = store.get_source(conn, source_id)
        if not source or source["state"] != "active":
            raise ValueError("原知识库已移除或停用，请新建检索并选择范围")


def retrieve(conn, clauses, source_id=None):
    _check_scope(conn, source_id)
    synonyms = query.synonym_map(conn)
    expanded = [list(dict.fromkeys(word for t in c.get("terms", [])
                                   for word in smart_intent.variants(t, synonyms))) for c in clauses]
    patterns = [_pattern(words) if words else None for words in expanded]
    hints = [_pattern(c["hints"]) if c.get("hints") else None for c in clauses]
    docs, limited = _pool(conn, clauses, expanded, source_id)
    results = []
    for start in range(0, len(docs), 12):
        batch = docs[start:start+12]
        keys = {doc["version_id"]: [] for doc in batch}
        rows = conn.execute(
            "SELECT x.* FROM unnest(?::text[]) AS versions(vid) CROSS JOIN LATERAL"
            " (SELECT c.version_id,c.chunk_id,c.text,c.page,c.sheet,c.char_start FROM chunks c"
            " WHERE c.version_id=versions.vid ORDER BY c.ordinal,c.chunk_id LIMIT ?) x",
            (list(keys), MAX_CHUNKS+1)).fetchall()
        for row in rows:
            keys[row["version_id"]].append(row)
        for doc in batch:
            item = _verify(doc, keys[doc["version_id"]], clauses, patterns, hints)
            if item:
                results.append(item)
    results.sort(key=lambda item: (["full", "partial", "related"].index(item["level"]),
                                   len(item["missing"]), -item["preferred"],
                                   -sum(not e.get("hint") for e in item["evidence"]), item["name"]))
    return {"items": results, "checked": len(docs), "limited": limited,
            "chunk_limit": MAX_CHUNKS}


def sessions(conn):
    rows = conn.execute(
        "SELECT session_id,source_id,revision,updated_at,turns->0->>'text' AS title"
        " FROM smart_search_sessions ORDER BY updated_at DESC,session_id").fetchall()
    return {"items": [dict(row) for row in rows]}


def _load(conn, sid):
    row = conn.execute("SELECT * FROM smart_search_sessions WHERE session_id=?", (sid,)).fetchone()
    if not row:
        raise KeyError(sid)
    return dict(row)


def resume(conn, sid):
    t0 = time.perf_counter()
    row = _load(conn, sid)
    t_ver0 = time.perf_counter()
    result = retrieve(conn, row["turns"][-1]["conditions"], row["source_id"])
    t_end = time.perf_counter()
    return {
        **row,
        **result,
        "timing": {
            "parse_ms": 0.0,
            "verify_ms": round((t_end - t_ver0) * 1000, 1),
            "persist_ms": 0.0,
            "server_total_ms": round((t_end - t0) * 1000, 1),
            "used_model": False,
            "fallback_code": None,
        },
    }


def run(conn, turn: Turn):
    t0 = time.perf_counter()
    old = _load(conn, turn.session_id) if turn.session_id else None
    if old and (turn.revision != old["revision"] or turn.source_id != old["source_id"]):
        raise Conflict("会话已更新或范围不符，请重新打开会话")
    turns = old["turns"] if old else []
    if len(turns) >= MAX_TURNS:
        raise ValueError("本次检索已达 60 轮，请新建检索")
    previous = turns[-1]["conditions"] if turns else []
    t_parse0 = time.perf_counter()
    used_model = False
    fallback_code = None
    if turn.remove is not None:
        if turn.remove >= len(previous) or len(previous) == 1:
            raise ValueError("请保留至少一项检索条件")
        conditions = previous.copy()
        removed = conditions.pop(turn.remove)
        text = "移除条件 · " + removed["label"]
        interpretation = "手动调整"
        if all(c["kind"].startswith("exclude") or c["kind"] in ("avoid_method", "prefer") for c in conditions):
            raise ValueError("请保留至少一项正向条件")
    else:
        _check_scope(conn, turn.source_id)
        conditions, interpretation = smart_model.interpret(conn, turn.text, previous, turn.source_id)
        trace = smart_model.get_last_trace()
        used_model = bool(trace.get("called_model"))
        fallback_code = trace.get("validation_code")
        text = turn.text
    t_parse1 = time.perf_counter()
    result = retrieve(conn, conditions, turn.source_id)
    t_ver1 = time.perf_counter()
    turns.append({"text": text, "conditions": conditions, "interpretation": interpretation})
    now = store.now_iso_us()
    if old:
        row = conn.execute(
            "UPDATE smart_search_sessions SET turns=?,revision=revision+1,updated_at=?"
            " WHERE session_id=? AND revision=? RETURNING *",
            (Jsonb(turns), now, turn.session_id, turn.revision)).fetchone()
        if not row:
            raise Conflict("会话已在其他窗口更新，请重新打开")
    else:
        row = conn.execute(
            "INSERT INTO smart_search_sessions(session_id,source_id,turns,updated_at)"
            " VALUES(?,?,?,?) RETURNING *", (store.new_id("ss"), turn.source_id, Jsonb(turns), now)).fetchone()
    t_end = time.perf_counter()
    return {
        **dict(row),
        **result,
        "timing": {
            "parse_ms": round((t_parse1 - t_parse0) * 1000, 1),
            "verify_ms": round((t_ver1 - t_parse1) * 1000, 1),
            "persist_ms": round((t_end - t_ver1) * 1000, 1),
            "server_total_ms": round((t_end - t0) * 1000, 1),
            "used_model": used_model,
            "fallback_code": fallback_code,
        },
    }


def delete(conn, sid, revision):
    if not conn.execute("DELETE FROM smart_search_sessions WHERE session_id=? AND revision=? RETURNING session_id",
                        (sid, revision)).fetchone():
        raise Conflict("会话已更新或删除，请刷新后重试")
    return {"deleted": True}
