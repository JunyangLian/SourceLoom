"""回答与引用原文的一致性核验门面（v0.13 拆分自原 1,571 行 monolith）。

具体实现按职责拆分至：
- grounding_claims：引用编号/否定/顺序/控制变量/条件/记忆支撑检查；
- grounding_scope：主问题相关性、多批次适用范围与历史决定冲突判定；
- grounding：对外再导出门面与 verify_claims 编排。
"""
from __future__ import annotations

import re
from typing import Any

from . import rule_matcher, semantics, verification
from .grounding_claims import (
    _ADVICE_START_RE,
    _CLAUSE_SPLIT_RE,
    _CONFIRMED_RE,
    _DANGLING_LEAD_RE,
    _DECISION_CLAIM_RE,
    _DECISION_REFUSAL_RE,
    _DOC_ASSERTION_RE,
    _E_ID_RE,
    _EXTERNAL_CONFIRM_RE,
    _FALLBACK_REASON,
    _GAP_RE,
    _MEMORY_CUE_RE,
    _M_ID_RE,
    _ORDER_PAIR_RE,
    _REJECTED_RE,
    _UNCONFIRMED_RE,
    _cjk_bigrams,
    _cjk_words,
    _classify_m_tokens,
    _clause_supported,
    _control_boundary_ok,
    _control_signals,
    _extract_e_ids,
    _extract_m_ids,
    _extract_order_pair,
    _is_advice_or_gap,
    _is_bracketed_token,
    _is_product_model_context,
    _is_question,
    _join_sentences,
    _mem_neg_dropped,
    _memory_item_supports,
    _memory_order_ok,
    _memory_supports,
    _normalize_citation_placement,
    _object_mismatch,
    _requires_support,
    _select_evidence_for_claim,
    _split_sentences,
    _state_flags,
    _strip_meta,
)
from .grounding_scope import (
    _COMPARE_RE,
    _CONCEPT_GROUPS,
    _CONCEPT_LABELS,
    _MULTI_UNIT_RE,
    _REFUSAL_CUE_RE,
    _SCOPE_TOPIC_STOP,
    _compact_match,
    _concept_covered,
    _evidence_cohorts,
    _label_covered,
    _match_question_concepts,
    _question_cohorts,
    _question_object_labels,
    _question_requirements,
    assess_answer_relevance,
    classify_scope_match,
    extract_scope_profile,
    local_focus_gaps,
    memories_conflict,
)

# 兼容别名（原 grounding 模块对外导出）
classify_rule_document_status = semantics.classify_rule_document_status
extract_relevant_snippet_scope = semantics.extract_relevant_snippet_scope
_REVOKED_DOC_RE = semantics.REVOKED_DOC_RE
_DRAFT_DOC_CUE_RE = semantics.DRAFT_DOC_CUE_RE
_DRAFT_NAME_RE = semantics.DRAFT_NAME_RE
_EXPLICIT_EFFECTIVE_RE = semantics.EXPLICIT_EFFECTIVE_RE
_EXPLICIT_EFFECTIVE_NEG_RE = semantics.EXPLICIT_EFFECTIVE_NEG_RE
_extract_scope_project = semantics.extract_scope_project
_strip_doc_ext = semantics.strip_doc_ext

def verify_claims(
    *,
    action: str,
    inference: str,
    basis: str,
    gaps: list[str],
    selected_ids: list[str],
    used_memory_ids: list[str],
    evidence_pool: list[dict[str, Any]],
    recalled_memories: list[dict[str, Any]] | None = None,
    message: str = "",
    task_summary: str = "",
    insufficient_evidence: bool = False,
) -> dict[str, Any]:
    ev_map = {
        str(item.get("id")): str(item.get("snippet") or "")
        for item in evidence_pool
        if item.get("id")
    }
    valid_e_set = set(ev_map.keys())
    literal_ev_text = "\n".join(x for x in [message, task_summary, *ev_map.values()] if x)
    mem_by_code = {
        str(m.get("id")): m
        for m in (recalled_memories or [])
        if m.get("id")
    }
    valid_m_set = set(mem_by_code.keys())
    used_items = [mem_by_code[c] for c in used_memory_ids if c in mem_by_code]
    issues: list[dict[str, str]] = []

    def _group_clauses(sentence: str) -> list[str]:
        parts = [c.strip() for c in _CLAUSE_SPLIT_RE.split(sentence) if c.strip()]
        if len(parts) <= 1:
            return parts
        grouped: list[str] = []
        i = 0
        while i < len(parts):
            cur = parts[i]
            cur_m, _ = _classify_m_tokens(cur, mem_by_code=mem_by_code, literal_ev_text=literal_ev_text)
            cur_e = _extract_e_ids(cur)
            if (
                i + 1 < len(parts)
                and not cur_m
                and not cur_e
                and "先" in cur
                and not re.search(r"(?:再|然后|接着)", cur)
                and re.match(r"^(?:再|然后|接着|后)", parts[i + 1])
            ):
                grouped.append(f"{cur}，{parts[i + 1]}")
                i += 2
                continue
            grouped.append(cur)
            i += 1
        return grouped

    def _sentence_supported(sentence: str) -> tuple[bool, str | None]:
        inline_m_ids, _ = _classify_m_tokens(sentence, mem_by_code=mem_by_code, literal_ev_text=literal_ev_text)
        bound_mem_items: list[dict[str, Any]] | None = None
        if inline_m_ids:
            for mid in inline_m_ids:
                if mid not in mem_by_code:
                    return False, "invalid_reference"
            bound_mem_items = [mem_by_code[mid] for mid in inline_m_ids]

        inline_ids = _extract_e_ids(sentence)
        if inline_ids:
            for eid in inline_ids:
                if eid not in ev_map:
                    return False, "invalid_reference"
            cited_ids = inline_ids
        elif len(selected_ids) == 1:
            if selected_ids[0] not in ev_map:
                return False, "invalid_reference"
            cited_ids = [selected_ids[0]]
        elif len(selected_ids) > 1:
            cited_ids = [sid for sid in selected_ids if sid in ev_map]
            if not cited_ids:
                return False, "invalid_reference"
        else:
            cited_ids = []

        needs_support = _requires_support(sentence, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
        if bound_mem_items is not None and not needs_support:
            stripped_for_order = _strip_meta(sentence, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
            if _ORDER_PAIR_RE.search(stripped_for_order) or (
                not _is_advice_or_gap(stripped_for_order) and not _is_question(stripped_for_order)
            ):
                needs_support = True
        if not needs_support:
            return True, None

        # 复合句同时包含 M 与 E 时，逐子句绑定各自来源，禁止用 E 放行错误的 M 决定
        if bound_mem_items is not None and inline_ids:
            groups = _group_clauses(sentence)
            if len(groups) > 1:
                all_ok = True
                inherited_cohorts: list[str] = []
                for grp in groups:
                    grp_m, _ = _classify_m_tokens(grp, mem_by_code=mem_by_code, literal_ev_text=literal_ev_text)
                    grp_e = _extract_e_ids(grp)
                    if grp_m:
                        if any(mid not in mem_by_code for mid in grp_m):
                            return False, "invalid_reference"
                        if not _memory_supports(
                            grp, used_items, bound_items=[mem_by_code[mid] for mid in grp_m], require_all_bound=True,
                        ):
                            return False, "unsupported_claim"
                        continue
                    grp_cohorts = list(semantics.extract_cohorts(grp))
                    if grp_cohorts:
                        inherited_cohorts = grp_cohorts
                    effective_grp = grp
                    if not grp_cohorts and inherited_cohorts:
                        stripped_grp = _strip_meta(grp, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
                        grp_group, _, _ = rule_matcher._extract_action(stripped_grp, "")  # noqa: SLF001
                        if (
                            verification.numbers(stripped_grp)
                            or verification.quantities(stripped_grp)
                            or any(_state_flags(stripped_grp).values())
                            or grp_group != "rule"
                            or _DOC_ASSERTION_RE.search(stripped_grp)
                        ):
                            effective_grp = " ".join(inherited_cohorts) + " " + grp
                    if not _requires_support(effective_grp, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set):
                        continue
                    if grp_e:
                        if any(eid not in ev_map for eid in grp_e):
                            return False, "invalid_reference"
                        windows = [{"id": eid, "snippet": ev_map[eid]} for eid in grp_e]
                    else:
                        windows = [{"id": eid, "snippet": ev_map[eid]} for eid in inline_ids if eid in ev_map]
                    if not windows or not any(
                        _clause_supported(effective_grp, w["snippet"], valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
                        for w in windows
                    ):
                        all_ok = False
                        break
                if all_ok:
                    return True, None
                return False, "unsupported_claim"
            # 单子句同时挂 M 和 E 时，必须先通过所有绑定 M 核验，不得借 E 绕过
            if not _memory_supports(sentence, used_items, bound_items=bound_mem_items, require_all_bound=True):
                return False, "unsupported_claim"

        # 记忆支持的格式偏好/历史决定（不得用于外部事实证据）
        if (
            _MEMORY_CUE_RE.search(sentence)
            or _DECISION_CLAIM_RE.search(sentence)
            or bound_mem_items is not None
        ):
            if _memory_supports(
                sentence,
                used_items,
                bound_items=bound_mem_items,
                require_all_bound=bound_mem_items is not None,
            ):
                return True, None
            if bound_mem_items is not None and not inline_ids:
                # 显式 M 编号绑定的记忆不支持本句时，不能靠删标记或借用全局 E 放行
                return False, "unsupported_claim"

        if not cited_ids:
            return False, "uncited"

        cited_windows = [{"id": eid, "snippet": ev_map[eid]} for eid in cited_ids]

        # 先尝试整句由单个引用窗口支撑
        if any(
            _clause_supported(sentence, w["snippet"], valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
            for w in cited_windows
        ):
            return True, None

        # 多对象/多事实同句：逐子句核对，但每个子句仍必须由某个被引用窗口单独支撑；
        # 后续子句继承同句先前的轮次/批组主语，禁止把不同轮次拆开拼接证据。
        clauses = _group_clauses(sentence)
        if len(clauses) > 1:
            all_ok = True
            inherited_cohorts: list[str] = []
            for clause in clauses:
                clause_cohorts = list(semantics.extract_cohorts(clause))
                if clause_cohorts:
                    inherited_cohorts = clause_cohorts
                effective_clause = clause
                if not clause_cohorts and inherited_cohorts:
                    stripped_clause = _strip_meta(clause, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
                    clause_group, _, _ = rule_matcher._extract_action(stripped_clause, "")  # noqa: SLF001
                    if (
                        verification.numbers(stripped_clause)
                        or verification.quantities(stripped_clause)
                        or any(_state_flags(stripped_clause).values())
                        or clause_group != "rule"
                        or _DOC_ASSERTION_RE.search(stripped_clause)
                    ):
                        effective_clause = " ".join(inherited_cohorts) + " " + clause
                clause_ids = _extract_e_ids(clause)
                if clause_ids:
                    windows = []
                    for eid in clause_ids:
                        if eid not in ev_map:
                            all_ok = False
                            break
                        windows.append({"id": eid, "snippet": ev_map[eid]})
                    if not all_ok:
                        break
                else:
                    windows = cited_windows
                if not any(
                    _clause_supported(effective_clause, w["snippet"], valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
                    for w in windows
                ):
                    all_ok = False
                    break
            if all_ok:
                return True, None

        stripped_err = _strip_meta(sentence, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
        if verification.numbers(stripped_err) or verification.quantities(stripped_err):
            return False, "number_or_unit"
        return False, "unsupported_claim"

    def _verify_field(field_name: str, text: str) -> str:
        sentences = _split_sentences(_normalize_citation_placement(text))
        if not sentences:
            return ""
        kept: list[str] = []
        removed_before = False
        for sent in sentences:
            ok, reason = _sentence_supported(sent)
            if ok:
                item = sent
                if removed_before:
                    item = _DANGLING_LEAD_RE.sub("", item).strip()
                if item and _strip_meta(item, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set).strip():
                    kept.append(item)
            else:
                issues.append({"field": field_name, "kind": reason or "unsupported", "detail": sent[:120]})
                removed_before = True
        return _join_sentences(kept)

    cleaned_action = _verify_field("action", action)
    cleaned_inference = _verify_field("inference", inference)
    cleaned_basis = _verify_field("basis", basis)
    cleaned_gaps: list[str] = []
    for gap in gaps or []:
        cleaned = _verify_field("gaps", str(gap or ""))
        if cleaned:
            cleaned_gaps.append(cleaned)

    if action and (not cleaned_action or not _strip_meta(cleaned_action, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set).strip()):
        return {
            "fallback_reason": _FALLBACK_REASON,
            "action": "",
            "inference": "",
            "basis": "",
            "gaps": [],
            "selected_ids": list(selected_ids),
            "used_memory_ids": [],
            "issues": issues,
            "removed_any": True,
        }

    # 原文一致性核验通过后，再核对回答是否覆盖用户明确问到的对象、轮次与所问属性
    relevance = assess_answer_relevance(
        message=message,
        action=cleaned_action,
        inference=cleaned_inference,
        gaps=cleaned_gaps,
        evidence_pool=evidence_pool,
        used_memory_ids=used_memory_ids,
        recalled_memories=recalled_memories,
        insufficient_evidence=insufficient_evidence,
    )
    if not relevance.get("relevant", True):
        reason = str(relevance.get("reason") or "模型回答未覆盖用户问题，已回退本地查证结果。")
        issues.append({"field": "relevance", "kind": "missing_focus", "detail": reason})
        return {
            "fallback_reason": reason,
            "action": "",
            "inference": "",
            "basis": "",
            "gaps": [],
            "selected_ids": list(selected_ids),
            "used_memory_ids": [],
            "issues": issues,
            "removed_any": True,
        }

    if issues and cleaned_action:
        note = "部分模型结论未通过引用原文核验，已移除；请以原文依据为准。"
        if note not in cleaned_gaps:
            cleaned_gaps.append(note)

    # 剔除未被任何保留字段真正引用的记忆编号（仅保留本轮可用且实际保留支撑的编号）
    kept_text = "\n".join(x for x in [cleaned_action, cleaned_inference, cleaned_basis, *cleaned_gaps] if x)
    kept_m_ids, _ = _classify_m_tokens(kept_text, mem_by_code=mem_by_code, literal_ev_text=literal_ev_text)
    kept_m_set = set(kept_m_ids)
    issue_details = "\n".join(str(it.get("detail") or "") for it in issues)
    flagged_m_ids, _ = _classify_m_tokens(issue_details, mem_by_code=mem_by_code, literal_ev_text=literal_ev_text)
    flagged_m_set = set(flagged_m_ids)
    kept_sents = [
        s for s in _split_sentences("\n".join(x for x in [cleaned_action, cleaned_inference, cleaned_basis] if x))
        if s.strip()
    ]
    used_kept: list[str] = []
    for c in used_memory_ids:
        if c not in mem_by_code or c in used_kept:
            continue
        mem = mem_by_code[c]
        if c in kept_m_set:
            used_kept.append(c)
        elif str(mem.get("category") or "") == "preference":
            used_kept.append(c)
        elif c not in flagged_m_set and any(_memory_supports(s, [mem], bound_items=None) for s in kept_sents):
            used_kept.append(c)

    return {
        "fallback_reason": None,
        "action": cleaned_action,
        "inference": cleaned_inference,
        "basis": cleaned_basis,
        "gaps": cleaned_gaps,
        "selected_ids": list(selected_ids),
        "used_memory_ids": used_kept,
        "issues": issues,
        "removed_any": bool(issues),
    }
