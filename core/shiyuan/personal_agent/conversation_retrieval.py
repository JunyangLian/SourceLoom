"""Personal Agent 范围解析、查询抽取、跨库只读检索与本地边界推断（v0.13 拆分自 conversations.py）。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import evidence, resume, resume_model, semantics, understanding
from .conversation_models import MAX_CONVERSATION_CITATIONS, clean_ref_dict
from .models import CandidatesRequest

_PROGRESS_INTENT_RE = re.compile(
    r"(?:做到哪了?|进展(?:到哪|怎么样|如何)?|进行到哪了?|停在哪了?|上次|上回|下一步|已记进度)"
)
_EXPLICIT_LIB_SCOPE_RE = re.compile(
    r"(只看|仅看|只查|仅查|只在|仅在|只从|仅从|只搜|仅搜|限定在?|限看)([^\n，,。.？?!！]{1,28})"
)
_LIB_CONTAINER_WORD_RE = re.compile(
    r"(?:知识库|资料库|文档库|文献库|数据库|文件库|项目库|共享库|本地库|源库|目录|文件夹|数据源|库)"
)
_CONTAINER_ONLY_TRIGGER_RE = re.compile(r"^(?:只在|仅在|只从|仅从|限定在)$")
_QUERY_OBJECT_CUE_RE = re.compile(
    r"(?:现行|当前|现在|目前|规定|规则|条款|制度|标准|要求|决定|方案|流程|顺序|预算|金额|价格|报价|"
    r"日期|保修|排除|纳入|原文|片段|结论|限制|区别|差异|变化|进展|原因|影响|数据|样本|变量|方法|笔记|记录|合同|租约)"
)
_LIB_MULTI_COORD_RE = re.compile(r"(?:[和与或及、/]|以及)\s*[\u4e00-\u9fffA-Za-z0-9]{1,12}库")
_BOUNDARY_Q_RE = re.compile(r"(?:刚好|恰好|正好|恰恰|正好等于|等于)\s*(\d+(?:\.\d+)?)\s*(秒|分钟|小时|天|日|周|月|年|次|个|%|万元|元)?")
_COMPARATIVE_RULE_RE = re.compile(
    r"(不足|少于|低于|小于|不超过|小于等于|最多|至多|大于|高于|超过|不少于|至少|>=|<=|<|>)\s*(\d+(?:\.\d+)?)\s*(秒|分钟|小时|天|日|周|月|年|次|个|%|万元|元)?"
)
_RECALL_OR_FOLLOWUP_RE = re.compile(
    r"^(?:那|那么|如果|要是|假如|刚才|上面|上一条|这个|这条|它|其中)"
)
_HISTORY_NOISE_TAIL_RE = re.compile(r"(?:做到哪了?|进展|如何|怎么样|帮我找|查一下|找一下|看看)")


def _classify_scope_clause(
    text: str,
    active_sources: list[tuple[str, str]],
) -> dict[str, Any]:
    """区分“单库范围限定”与“只查某批次/某项规定的查询表达”，歧义或未知库必须澄清。"""
    m = _EXPLICIT_LIB_SCOPE_RE.search(text or "")
    if not m:
        return {"kind": "none"}

    trigger = m.group(1)
    clause = m.group(2).strip()
    clause_head = re.split(r"[：:]", clause, maxsplit=1)[0].strip()
    probe = clause_head or clause

    matched: list[tuple[str, str]] = []
    for sid, lbl in active_sources:
        if lbl and lbl.casefold() in probe.casefold():
            matched.append((sid, lbl))

    if len(matched) == 1:
        # 检查同一子句是否同时点名了另一个未知/并列库名（如“只查甲库和丙库”）
        rest = re.sub(re.escape(matched[0][1]), "", probe, flags=re.I)
        if _LIB_MULTI_COORD_RE.search(rest):
            return {"kind": "clarify", "matched": matched, "multiple_expr": True}
        return {"kind": "library", "source_id": matched[0][0], "label": matched[0][1], "match": m}

    if len(matched) > 1:
        return {"kind": "clarify", "matched": matched, "multiple_expr": True}

    # 没有命中任何活动库名：仅当不含“库/目录/数据源”等容器词且明显是查询对象时按普通问题处理
    if _LIB_CONTAINER_WORD_RE.search(probe):
        return {"kind": "clarify", "matched": [], "multiple_expr": False}

    has_query_object = bool(
        semantics.extract_cohorts(probe)
        or _QUERY_OBJECT_CUE_RE.search(probe)
    )
    if _CONTAINER_ONLY_TRIGGER_RE.match(trigger):
        if has_query_object and not re.search(r"(?:里|中|内)$", probe):
            return {"kind": "query_object", "match": m, "trigger": trigger}
        return {"kind": "clarify", "matched": [], "multiple_expr": False}

    if has_query_object:
        return {"kind": "query_object", "match": m, "trigger": trigger}

    return {"kind": "clarify", "matched": [], "multiple_expr": False}


def _strip_explicit_scope_prefix(text: str, library_labels: list[str] | None = None) -> str:
    """清理库名范围前缀；对“只查远帆采购第一批的现行规定”只去掉触发词，保留查询主体。"""
    raw = str(text or "")
    labels = [str(lbl).strip() for lbl in (library_labels or []) if str(lbl).strip()]

    def _repl(match: re.Match[str]) -> str:
        trigger = match.group(1)
        clause = match.group(2)
        clause_head = re.split(r"[：:]", clause, maxsplit=1)[0].strip()
        probe = clause_head or clause
        is_lib = any(lbl.casefold() in probe.casefold() for lbl in labels) or bool(
            _LIB_CONTAINER_WORD_RE.search(probe)
        )
        if is_lib:
            if "：" in clause or ":" in clause:
                return ""
            # 去掉触发词与命中的库名，保留后面的查询正文（如“只看甲库有依据吗” -> “有依据吗”）
            rest = clause
            for lbl in labels:
                rest = re.sub(re.escape(lbl), " ", rest, flags=re.I)
            return rest
        # 非库名限定（如“只查第一批的现行规定”）：保留查询对象，只移除前缀动词
        return clause

    return _EXPLICIT_LIB_SCOPE_RE.sub(_repl, raw)


def _parse_turn_scope_restriction(conn, text: str) -> tuple[str | None, str, dict[str, Any] | None]:
    """识别单轮限定词（如“只看甲库”）。未唯一定位到单一活跃库时澄清，绝不悄悄扩库。"""
    m = _EXPLICIT_LIB_SCOPE_RE.search(text or "")
    if not m:
        return None, "全部知识库", None

    sources = conn.execute(
        "SELECT source_id, label, root_uri FROM sources WHERE state = 'active' ORDER BY label ASC"
    ).fetchall()
    active_sources = [
        (s["source_id"], (s["label"] or Path(s["root_uri"]).name or s["source_id"]).strip())
        for s in sources
    ]
    cls = _classify_scope_clause(text, active_sources)
    if cls["kind"] in {"none", "query_object"}:
        return None, "全部知识库", None
    if cls["kind"] == "library":
        return cls["source_id"], cls["label"], None

    matched = cls.get("matched") or []
    options = [{"source_id": sid, "label": lbl} for sid, lbl in active_sources]
    if len(matched) > 1 or cls.get("multiple_expr"):
        hint = "、".join(lbl for _, lbl in matched) if matched else "多个目标"
        msg = f"检测到多个可能的目标知识库（{hint}），请明确本轮只查哪一个知识库。"
    else:
        msg = "未找到对应的可用知识库名称，请确认名称或直接取消单库限定后再试。"
    return None, "限定范围待澄清", {
        "kind": "ambiguous_scope",
        "message": msg,
        "candidates": options,
    }


_AMBIGUOUS_MATERIAL_RE = re.compile(
    r"(?:这份|那份|该|本|上面(?:的)?那?份|上一份)(?:材料|文件|文档|资料|记录|方案)"
)
_EXPLICIT_DOC_NAME_RE = re.compile(r"《[^》]{1,100}》|[^\s，,。？?！!《》]{1,100}\.(?:md|pdf|docx?|txt|xlsx?|pptx?|csv)", re.I)


def _ambiguous_material_clarification(
    *,
    message: str,
    recent_history: list[dict[str, str]],
    followup_refs: list[dict[str, Any]],
    saved_valid_refs: list[dict[str, Any]],
    reply_to_message_id: str | None,
) -> dict[str, Any] | None:
    """新会话里的“这份材料”没有可解析指代时先澄清，不猜测文件或直接臆答。"""
    text = str(message or "")
    m = _AMBIGUOUS_MATERIAL_RE.search(text)
    if not m:
        return None
    if _EXPLICIT_DOC_NAME_RE.search(text):
        return None
    if recent_history or followup_refs or saved_valid_refs or reply_to_message_id:
        return None
    ref = m.group(0)
    msg = (
        f"问题中的“{ref}”没有指明具体是哪一份材料。请写明文件名（例如《文件名》或带扩展名的文件名），"
        "或先引用上一轮打开的原文后再提问。"
    )
    return {
        "scope": {"source_id": None, "source_label": "待澄清材料"},
        "content": msg,
        "blocks": [{"kind": "notice", "label": "请指明材料", "content": msg, "citations": []}],
        "clarification": {
            "kind": "clarify_material",
            "message": msg,
            "original_message": text,
            "candidates": [],
        },
    }


def _subject_tokens(text: str, *, extra_stop: set[str] | None = None) -> set[str]:
    """从主题句中提取区分实体/研究名的锚点（排除动作、通用词、泛用尾词与库名）。"""
    cleaned = resume._strip_resume_filler(text)
    cleaned = re.sub(r"(?:全部知识库|全库|知识库|库里|原文)(?:里|中|内|或)?", " ", cleaned)
    for lbl in extra_stop or set():
        if lbl:
            cleaned = cleaned.replace(lbl, " ")
    cleaned = re.sub(r"(?:^|\s)[或及与和里中内](?:\s|$)", " ", cleaned)
    core = resume._strip_trailing_generic(cleaned)
    en, zh = resume._extract_tokens(core or cleaned)
    drop = {
        "导师", "排除", "标准", "规则", "依据", "原文", "条款", "方法", "样本", "协议", "对照",
        "全库", "知识", "库里", "或全", "里星", "再找", "一下", "找一", "库或", "算什",
    }
    zh_filtered = {g for g in zh if g not in drop and not any(d in g for d in ("全库", "知识", "库里", "库或", "算什", "再找"))}
    return {t for t in en | zh_filtered if len(t) >= 2}


def _extract_conversation_queries(
    *,
    message: str,
    goal: str,
    next_step: str,
    hard_constraints: list[str],
    history_topics: list[str],
    library_labels: list[str] | None = None,
) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        clean = " ".join(re.sub(r"[\r\n\t]+", " ", (raw or "")).split()).strip("，,。.；;：:！!？?\"' ")
        clean = _strip_explicit_scope_prefix(clean, library_labels).strip()
        if len(clean) < 2:
            return
        if len(clean) > 48:
            clean = clean[:48].strip()
        fold = clean.casefold()
        if fold not in seen:
            seen.add(fold)
            candidates.append(clean)

    # 先清理库名限定和口语后缀，避免“乙库或全库里...”污染主检索词
    msg_clean = _strip_explicit_scope_prefix(message or "", library_labels)
    for lbl in library_labels or []:
        if lbl:
            msg_clean = re.sub(re.escape(lbl) + r"(?:知识库|库)?(?:里|中|内|或)?", " ", msg_clean)
    msg_clean = re.sub(r"(?:全部知识库|全库|知识库)(?:里|中|内|或)?", " ", msg_clean)
    msg_clean = re.sub(r"(?:^|\s)(?:或|里|中|内|的原文|原文)+(?:\s|$)", " ", msg_clean)

    # 1. 引号短语与去掉套话/单库限制后的具体检索目标
    for m in resume._QUOTED_RE.finditer(message or ""):
        _add(m.group(1))
    stripped = resume._strip_resume_filler(msg_clean)
    stripped = re.sub(r"^(?:或|里|中|内)+|(?:的?原文)+$", "", stripped).strip()
    label_set = set(library_labels or [])
    subject_anchors = sorted(_subject_tokens(goal or stripped, extra_stop=label_set))

    if stripped and len(stripped) <= 32:
        _add(stripped)
    for part in re.split(r"(?:的|里的|中的|提到的|说的|关于|和|与)", stripped):
        p = resume._ACTION_PREFIX_RE.sub("", part.strip()).strip()
        p = _HISTORY_NOISE_TAIL_RE.sub("", p).strip()
        if 2 <= len(p) <= 28:
            _add(p)
            if subject_anchors and subject_anchors[0] not in p and len(subject_anchors[0]) + len(p) <= 28:
                _add(f"{subject_anchors[0]} {p}")

    # 2. 关联任务下一步与硬约束
    for q in resume._extract_local_queries(
        goal=goal,
        next_step=next_step,
        hard_constraints=hard_constraints,
        message=msg_clean,
    ):
        _add(q)

    # 3. 主体核心词兜底（覆盖“排除规则”与原文“排除标准”用词不一致的情形）
    for tok in subject_anchors[:2]:
        _add(tok)

    # 4. 若本轮是短追问且依赖最近轮次主题，补充最近主题词
    if _RECALL_OR_FOLLOWUP_RE.search(message or "") or len(stripped) <= 6:
        for ht in history_topics:
            _add(ht)

    return candidates[:8]


def _retrieve_cross_library(
    conn,
    *,
    queries: list[str],
    turn_source_id: str | None,
    relevance_anchors: dict[str, set[str]],
    subject_tokens: set[str],
    saved_identities: set[tuple[Any, ...]],
    budget: resume_model.ResumeBudget,
    max_calls: int = 3,
    related_terms: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """独立跨库只读召回（不传递 task_id 给 collect_candidates）；合并完全同文，绝不合并同名异文。"""
    raw_items: list[dict[str, Any]] = []
    seen_ident: set[tuple[Any, ...]] = set(saved_identities)
    queries_tried: list[str] = []
    missed_queries: list[str] = []

    for q in queries:
        if len(queries_tried) >= max_calls or budget.remaining_work_s() <= 0.25:
            break
        budget.retrieval_calls += 1
        queries_tried.append(q)
        with evidence.readonly_snapshot(conn):
            packet = evidence.collect_candidates(
                conn,
                CandidatesRequest(
                    goal=q,
                    hard_constraints=[],
                    task_id=None,  # 关键：永远不传 task_id，跨全库检索（或仅按单轮显式 source_id 收窄）
                    source_id=turn_source_id,
                    max_chars=4500,
                ),
            )
        added_this_call = 0
        for cand in packet.get("evidence") or []:
            raw_ref = cand.get("ref")
            if not isinstance(raw_ref, dict):
                continue
            try:
                clean_ref = clean_ref_dict(raw_ref)
            except Exception:
                continue
            if turn_source_id is not None and clean_ref["source_id"] != turn_source_id:
                continue
            if cand.get("pending_update"):
                continue
            ident = evidence.ref_identity(clean_ref)
            if ident in seen_ident:
                continue
            snippet_text = str(cand.get("excerpt") or cand.get("snippet") or "").strip()
            if not snippet_text:
                continue
            cand_name = Path(str(cand.get("name") or clean_ref["location_id"])).name
            combined_text = f"{cand_name} {snippet_text}"
            matches_anchors = resume_model.text_matches_anchors(combined_text, relevance_anchors)
            if not matches_anchors and related_terms and understanding.aligned_variant_match(combined_text, related_terms):
                matches_anchors = True
            if not matches_anchors:
                continue
            seen_ident.add(ident)
            hits_subject = bool(subject_tokens and any(tok in combined_text.casefold() for tok in subject_tokens))
            raw_items.append({
                "origin": "found",
                "name": cand_name,
                "ext": cand.get("ext") or "",
                "source_id": clean_ref["source_id"],
                "page": cand.get("page"),
                "sheet": cand.get("sheet"),
                "snippet": snippet_text,
                "hits_subject": hits_subject,
                "ref": clean_ref,
                "matched_queries": [q],
                "also_in": [],
            })
            added_this_call += 1
        if added_this_call == 0:
            missed_queries.append(q)

    # 若存在直接命中主题专有名词（如研究项目名）的候选，则优先保留并排除不相关其他研究项目干扰
    if subject_tokens and any(it["hits_subject"] for it in raw_items):
        raw_items = [it for it in raw_items if it["hits_subject"]]

    # 补充可读来源名称
    source_ids = list({it["source_id"] for it in raw_items})
    source_labels: dict[str, str] = {}
    if source_ids:
        for sr in conn.execute(
            "SELECT source_id, label, root_uri FROM sources WHERE source_id = ANY(?)",
            (source_ids,),
        ).fetchall():
            source_labels[sr["source_id"]] = sr["label"] or Path(sr["root_uri"]).name or sr["source_id"]
    for it in raw_items:
        it["source_label"] = source_labels.get(it["source_id"], it["source_id"])

    # 合并相同内容（同名 + 完全同文摘录），保留各出处；同名异文（内容不同）绝不合并
    merged: list[dict[str, Any]] = []
    by_content: dict[tuple[str, str], dict[str, Any]] = {}
    for it in raw_items:
        norm_key = (it["name"], evidence.normalize_ws_v1(it["snippet"]))
        primary = by_content.get(norm_key)
        if primary is not None and primary["source_id"] != it["source_id"]:
            primary["also_in"].append({
                "source_id": it["source_id"],
                "source_label": it["source_label"],
                "version_id": it["ref"]["version_id"],
                "ref": it["ref"],
            })
            continue
        if primary is None:
            by_content[norm_key] = it
            merged.append(it)

    return merged[:MAX_CONVERSATION_CITATIONS], queries_tried, missed_queries


def _infer_boundary_local(
    *,
    message: str,
    evidence_pool: list[dict[str, Any]],
) -> tuple[str | None, list[str]]:
    """对边界数值比较类追问（如“刚好 30 秒呢”）做确定性本地推断，并与原文事实严格分开。"""
    bm = _BOUNDARY_Q_RE.search(message or "")
    if not bm:
        return None, []
    q_val = bm.group(1)
    q_unit = bm.group(2) or ""

    matched_rules: list[tuple[str, str, str, str]] = []
    for item in evidence_pool:
        snip = item.get("snippet") or ""
        for rm in _COMPARATIVE_RULE_RE.finditer(snip):
            op_word, r_val, r_unit = rm.group(1), rm.group(2), rm.group(3) or ""
            if r_val == q_val and (not q_unit or not r_unit or r_unit == q_unit):
                matched_rules.append((item["id"], op_word, r_val, r_unit))

    if not matched_rules:
        return None, []

    eid, op_word, r_val, r_unit = matched_rules[0]
    val_disp = f"{r_val}{(' ' + r_unit) if r_unit else ''}"
    strict_less = {"不足", "少于", "低于", "小于"}
    strict_greater = {"大于", "高于", "超过"}
    inclusive_le = {"不超过", "小于等于", "最多", "至多", "<="}
    inclusive_ge = {"不少于", "至少", ">="}

    if op_word in strict_less or op_word == "<":
        text = (
            f"按 {eid} 中的规则表达“{op_word} {val_disp}”，恰好 {val_disp} 不属于“{op_word} {val_disp}”范畴"
            "（未触发该严格小于条件）；是否涉及其他排除条件仍需另行核对对应原文。"
        )
    elif op_word in strict_greater or op_word == ">":
        text = (
            f"按 {eid} 中的规则表达“{op_word} {val_disp}”，恰好 {val_disp} 不属于“{op_word} {val_disp}”范畴；"
            "是否受其他条件约束仍需另行核对对应原文。"
        )
    elif op_word in inclusive_le | inclusive_ge:
        text = f"按 {eid} 中的规则表达“{op_word} {val_disp}”，恰好 {val_disp} 包含在“{op_word} {val_disp}”边界内；其余适用条件仍需核对原文。"
    else:
        return None, []

    return text, [eid]


def _check_topic_switch(message: str, task_goal: str, hard_constraints: list[str], next_step: str) -> bool:
    """若当前输入明显切换至与关联任务无关的新主题，则返回 True 以便丢弃无关旧任务约束。"""
    if _RECALL_OR_FOLLOWUP_RE.search(message or "") or _PROGRESS_INTENT_RE.search(message or ""):
        return False
    msg_anchors = resume_model.extract_anchor_profile([message])
    if not (msg_anchors["en"] or msg_anchors["zh"]):
        return False
    task_anchors = resume_model.extract_anchor_profile([task_goal, next_step, *hard_constraints])
    return not resume_model.text_matches_anchors(message, task_anchors)
