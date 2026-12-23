"""Personal Agent 主张字面核验、控制变量边界与记忆支撑辅助（v0.13 拆分自 grounding.py）。"""
from __future__ import annotations

import re
from typing import Any

from . import rule_matcher, semantics, verification

_REVOKED_DOC_RE = semantics.REVOKED_DOC_RE
classify_rule_document_status = semantics.classify_rule_document_status
_REFUSAL_CUE_RE = re.compile(
    r"(?:未提供|未找到|未查到|查不到|没有找到|没有提供|没有提及|未提及|未包含|不包含|缺少|缺失|"
    r"暂无|暂未查到|无法确认|不能确认|未明确|未说明|无相关|没有相关|没有直接)"
)

_NEGATION_BEFORE_VERB_RE = re.compile(
    r"(?:不再|不是|不|未|没有|无需|无须|并非|尚未|未曾|并未|不用|不必)\s*$"
)
_CONFIRMED_RE = re.compile(
    r"(?:已经?确认|已经?确定|正式执行|已经?定稿|已经?要求|已经?决定|已经?纳入|已经?采用|"
    r"已定稿|已纳入|已采用|正式采用|已批准|批准纳入|(?<!尚未)(?<!未)(?<!待)(?<!不)(?<!经)批准|"
    r"已同意|同意纳入|(?<!不)(?<!未)(?<!尚)(?<!待)同意|已通过|(?<!尚未)(?<!未)(?<!待)(?<!不)通过|"
    r"已拍板|已敲定|明确要求|要求纳入|确认纳入|同意纳入|决定纳入)"
)
_UNCONFIRMED_RE = semantics.UNCONFIRMED_CUE_RE
_REJECTED_RE = re.compile(
    r"(?:否决|已拒绝|拒绝|不同意|已驳回|驳回|不予批准|不批准|未采纳|已取消|取消纳入|未通过)"
)
_PROPOSAL_RE = semantics.PROPOSAL_CUE_RE
_GAP_RE = re.compile(
    r"(?:待核实|待核对|待确认|尚未确认|未确认|尚未确认是否|尚缺|缺少|缺失|未见|未找到|暂未|暂无|需要核对|需核对|可选|待定|未提及|未包含|尚未明确|不确定)"
)
_ADVICE_START_RE = re.compile(
    r"^(?:请|建议|可以|可先|不妨|需要|下一步|应|值得|先|务必|你可以|可考虑|还需|仍需)"
)
_DOC_ASSERTION_RE = re.compile(
    r"(?:排除|剔除|过滤|保留|纳入|采用|要求|规定|标准|规则|定稿|分组|采集|观测|确认|决定|执行|"
    r"只能|仅能|无法|不足以|表明|意味着|比较|存在|遗漏|未包含|只列|仅列|设计|有效|必须|不得)"
)
_MEMORY_CUE_RE = re.compile(
    r"(?:此前|之前|上次|曾经?|你(?:曾|此前|之前|已经?)?(?:确认|决定|要求|说过|偏好|习惯)|"
    r"按你.{0,10}(?:偏好|习惯|方式)|你的(?:偏好|习惯|方式)|历史(?:决定|记录)|记忆(?:中|里)?)"
)
_DECISION_CLAIM_RE = re.compile(
    r"(?:你|此前|之前|上次).{0,16}(?:决定|拍板|选定|定下|选的是|定的是|拍板的是)|"
    r"(?:此前|之前|上次)的?决定|决定过|按你.{0,10}记录"
)
_DECISION_REFUSAL_RE = re.compile(
    r"(?:没有|未|暂未|未能|尚未)(?:查到|找到|检索到|发现|记录|见)[^，,。；;！？?但而]{0,10}(?:决定|确认)"
)
_NEG_CLAUSE_RE = re.compile(
    r"(?:不|未|没有|无需|无须|并非|不是|不再|尚未)(?:再)?(?:需要|要求|包含|包括|排除|纳入|采集|分组|比较|观测|支持|可以|应|会)"
)
_E_ID_RE = re.compile(r"(?<![A-Za-z0-9_\-])E(\d{1,3})(?![A-Za-z0-9_\-])")
_M_ID_RE = re.compile(r"(?<![A-Za-z0-9_\-])M(\d{1,3})(?![A-Za-z0-9_\-])")
_PRODUCT_MODEL_PREFIX_RE = re.compile(r"(?:型号|产品|设备|规格|款|版本)\s*$")
_PRODUCT_MODEL_SUFFIX_RE = re.compile(r"^\s*型号")
_MEM_NEG_SPAN_RE = re.compile(r"(?:不再|不是|不要|尚未|并未|未曾|没有|无需|无须|不|未)([\u4e00-\u9fff]{1,2})")
_META_PAGE_RE = re.compile(r"[（(]\s*第\s*\d+\s*页\s*[)）]")
_CURRENT_RULE_RE = re.compile(
    r"(?:现行(?:规则|规定|条款|要求|制度|规范)|当前(?:规则|规定|要求|制度)|"
    r"目前(?:的)?(?:规则|规定|要求|制度)|现在(?:的)?(?:规则|规定|要求))"
)
_EXTERNAL_CONFIRM_RE = re.compile(
    r"(?:导师|老师|领导|上级|负责人|审批人).{0,10}(?:已|已经|正式)?(?:同意|批准|确认|要求|通过)"
)
_ORDER_PAIR_RE = re.compile(
    r"先\s*(?P<first>[^，,。；;！？?：:\n]{1,30}?)\s*[，,、\s]*(?:再|然后|接着|后)\s*"
    r"(?P<second>[^，,。；;！？?：:\n]{1,30})"
)
_MEMORY_CUE_STRIP_RE = re.compile(
    r"(?:你|我)?(?:之前|以前|此前|上次|曾经?)?(?:的)?(?:决定|确认过?|记录过?|说过?|要求过?|偏好|习惯)|"
    r"按你.{0,10}(?:偏好|习惯|方式|决定)|(?:历史|此前|之前|上次)(?:的)?(?:决定|记录)"
)
_CONTROL_CUE_RE = re.compile(r"(?:控制(?!组)|校正|调整(?!组)|协变量)")
_CONTROL_GROUP_RE = re.compile(
    r"(本研究|本组|该研究|该项目|项目组|实验组|第一组|第二组|对照组|另一组|其他组|另一批|第一批|第二批|预实验|其他样本|[AB]组)"
)
_CONTROL_OTHER_GROUPS = {"另一组", "其他组", "对照组", "第二组", "另一批", "第一批", "第二批", "预实验", "其他样本", "A组", "B组"}
_CONTROL_ADVICE_RE = re.compile(r"(?:建议|可考虑|可以考虑|可先|可以|应当|应|不妨|值得|可(?:以)?(?:考虑)?)")
_CONTROL_PROPOSAL_RE = re.compile(r"(?:拟|计划|打算|准备|待|考虑)")
_CONTROL_NEG_RE = re.compile(r"(?:尚未|并未|未曾|没有|未|不|无需|无须)")
_DANGLING_LEAD_RE = re.compile(
    r"^(?:也可(?:以)?|亦可|此外|另外|同时|并且|而且|但是?|不过|因此|所以|还有|另)\s*[，,：:]?\s*"
)
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n；;]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，,；;]")
_CITE_AFTER_PUNCT_RE = re.compile(r"([。！？!?；;])\s*((?:\[\s*E\d{1,3}\s*\][，,、\s]*)+)")
_FALLBACK_REASON = "模型结论与引用原文不一致，已拦截并回退本地查证结果。"


def _normalize_citation_placement(text: str) -> str:
    """把“句子结尾。[E1]”整理为“句子结尾[E1]。”，避免引用与主张被分到不同句子。"""
    value = str(text or "")
    prev = None
    while prev != value:
        prev = value
        value = _CITE_AFTER_PUNCT_RE.sub(
            lambda m: m.group(2).rstrip("，,、 \t") + m.group(1),
            value,
        )
    return value


def _is_bracketed_token(text: str, start: int, end: int) -> bool:
    before_ws = text[:start].rstrip()
    after_ws = text[end:].lstrip()
    return (
        bool(before_ws)
        and bool(after_ws)
        and before_ws[-1] in "（([【"
        and after_ws[0] in "）)]】"
    )


def _is_product_model_context(text: str, start: int, end: int) -> bool:
    if _is_bracketed_token(text, start, end):
        return False
    return bool(
        _PRODUCT_MODEL_PREFIX_RE.search(text[max(0, start - 8):start])
        or _PRODUCT_MODEL_SUFFIX_RE.search(text[end:end + 6])
    )


def _classify_m_tokens(
    text: str,
    *,
    mem_by_code: dict[str, Any] | None = None,
    literal_ev_text: str = "",
) -> tuple[list[str], list[tuple[int, int]]]:
    """区分记忆引用标签（M1）与原文中的产品型号（如“型号M2”）。"""
    raw = str(text or "")
    mem_map = mem_by_code or {}
    cite_ids: list[str] = []
    literal_spans: list[tuple[int, int]] = []
    for m in _M_ID_RE.finditer(raw):
        mid = f"M{m.group(1)}"
        bracketed = _is_bracketed_token(raw, m.start(), m.end())
        if not bracketed and _is_product_model_context(raw, m.start(), m.end()):
            literal_spans.append((m.start(), m.end()))
            continue
        if (
            not bracketed
            and mid not in mem_map
            and literal_ev_text
            and re.search(rf"(?<![A-Za-z0-9_\-]){re.escape(mid)}(?![A-Za-z0-9_\-])", literal_ev_text)
        ):
            literal_spans.append((m.start(), m.end()))
            continue
        if mid not in cite_ids:
            cite_ids.append(mid)
    return cite_ids, literal_spans


def _strip_meta(
    text: str,
    *,
    valid_e_ids: set[str] | None = None,
    valid_m_ids: set[str] | None = None,
) -> str:
    raw = str(text or "")

    def _replace_e(match: re.Match[str]) -> str:
        eid = f"E{match.group(1)}"
        if valid_e_ids is not None:
            if eid not in valid_e_ids:
                return match.group(0)
            if _is_product_model_context(raw, match.start(), match.end()):
                return match.group(0)
        return " "

    def _replace_m(match: re.Match[str]) -> str:
        mid = f"M{match.group(1)}"
        if valid_m_ids is not None:
            if mid not in valid_m_ids:
                return match.group(0)
            if _is_product_model_context(raw, match.start(), match.end()):
                return match.group(0)
        return " "

    cleaned = _E_ID_RE.sub(_replace_e, raw)
    cleaned = _M_ID_RE.sub(_replace_m, cleaned)
    cleaned = _META_PAGE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[（(]\s*[)）]", " ", cleaned)
    return " ".join(cleaned.split())


def _extract_e_ids(text: str) -> list[str]:
    out: list[str] = []
    for m in _E_ID_RE.finditer(str(text or "")):
        eid = f"E{m.group(1)}"
        if eid not in out:
            out.append(eid)
    return out


def _extract_m_ids(text: str) -> list[str]:
    out: list[str] = []
    for m in _M_ID_RE.finditer(str(text or "")):
        mid = f"M{m.group(1)}"
        if mid not in out:
            out.append(mid)
    return out


def _cjk_bigrams(text: str) -> set[str]:
    out: set[str] = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", str(text or "")):
        for i in range(len(seg) - 1):
            out.add(seg[i:i + 2])
    return out


def _extract_order_pair(
    text: str,
    *,
    valid_e_ids: set[str] | None = None,
    valid_m_ids: set[str] | None = None,
) -> tuple[str, str] | None:
    m = _ORDER_PAIR_RE.search(_strip_meta(text, valid_e_ids=valid_e_ids, valid_m_ids=valid_m_ids))
    if not m:
        return None

    def _clean(value: str) -> str:
        value = re.sub(r"[\s，,。；;！？?、：:]+", "", str(value or ""))
        value = re.sub(r"^(?:先|再|然后|接着|把|将|对|关于|有关|你|我|此前|之前|上次|决定|的)+", "", value)
        return value.strip("的")[:30]

    first, second = _clean(m.group("first")), _clean(m.group("second"))
    if not first or not second:
        return None
    return first, second


def _memory_order_ok(
    claim: str,
    memory_content: str,
    *,
    valid_e_ids: set[str] | None = None,
    valid_m_ids: set[str] | None = None,
) -> bool:
    claim_norm = re.sub(
        r"\s+",
        "",
        _strip_meta(_MEMORY_CUE_STRIP_RE.sub(" ", str(claim or "")), valid_e_ids=valid_e_ids, valid_m_ids=valid_m_ids),
    )
    mem_norm = re.sub(r"\s+", "", _strip_meta(memory_content, valid_e_ids=set(), valid_m_ids=set()))
    claim_order = _extract_order_pair(claim, valid_e_ids=valid_e_ids, valid_m_ids=valid_m_ids)
    mem_order = _extract_order_pair(memory_content, valid_e_ids=set(), valid_m_ids=set())
    if claim_order:
        first, second = claim_order
        if first not in mem_norm or second not in mem_norm:
            return False
        if mem_norm.find(first) >= mem_norm.find(second):
            return False
    elif mem_order:
        first, second = mem_order
        p1, p2 = claim_norm.find(first), claim_norm.find(second)
        if p1 >= 0 and p2 >= 0 and p1 > p2:
            return False
    return True


def _mem_neg_dropped(claim_core: str, mem_content: str) -> bool:
    """记忆中的否定限定（如“不急定稿”“不采用甲方案”）不得在复述时被删掉或翻转。"""
    claim_compact = re.sub(r"\s+", "", str(claim_core or ""))
    mem_compact = re.sub(r"\s+", "", str(mem_content or ""))
    for m in _MEM_NEG_SPAN_RE.finditer(mem_compact):
        stem = m.group(1)
        if not stem or stem not in claim_compact:
            continue
        pos = 0
        while True:
            idx = claim_compact.find(stem, pos)
            if idx < 0:
                break
            prefix = claim_compact[max(0, idx - 3):idx]
            if not _NEGATION_BEFORE_VERB_RE.search(prefix):
                return True
            pos = idx + len(stem)
    return False


def _control_signals(text: str) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    for clause in re.split(r"(?:[。；;，,\n]+|但是?|却|然而|不过)", str(text or "")):
        clause = clause.strip()
        if not clause:
            continue
        for m in _CONTROL_CUE_RE.finditer(clause):
            before = clause[:m.start()]
            after = clause[m.end():]
            window_before = before[-14:]
            if _CONTROL_NEG_RE.search(window_before):
                mode = "negative"
            elif _CONTROL_ADVICE_RE.search(window_before):
                mode = "advice"
            elif _CONTROL_PROPOSAL_RE.search(window_before) or _CONTROL_PROPOSAL_RE.search(after[:8]):
                mode = "proposal"
            else:
                mode = "done"
            seg = ""
            tail = re.split(r"(?:进行|纳入|分析|处理|后|中|时|来|以|用于|的)", after)[0]
            tail = re.sub(r"^[了的]+", "", tail).strip().strip("。；;，,！？!? \t")
            if re.search(r"[\u4e00-\u9fffA-Za-z]", tail):
                seg = tail
            else:
                bm = re.search(
                    r"(?:对|将|把)([^，,。；;]{1,24}?)(?:进行|做|采取|作为|纳入|控制|校正|调整|$)",
                    before,
                )
                if bm:
                    seg = bm.group(1)
                else:
                    bm2 = re.search(
                        r"([\u4e00-\u9fffA-Za-z0-9]{1,12}(?:[与和及、][\u4e00-\u9fffA-Za-z0-9]{1,12})*)"
                        r"\s*(?:尚未被?|并未被?|已被?|未被?|已得到|未得到|得到|获得|经过|受|作为|纳入|进行|$)",
                        before,
                    )
                    if bm2:
                        seg = bm2.group(1)
            seg = re.sub(
                r"(?:尚未被?|并未被?|已被?|未被?|已得到|未得到|得到|获得|经过|受|"
                r"进行|做|采取|采用|作为|纳入|分析|处理|的|了|中|时)+$",
                "",
                seg,
            )
            variables: list[str] = []
            for part in re.split(r"(?:与|和|及|、|以及|并且|并|,|，)+", seg):
                part = re.sub(r"^(?:对|将|把|的|了|进行|做|采取|采用|作为|纳入|分析|处理|变量)+", "", part)
                part = re.sub(
                    r"(?:尚未被?|并未被?|已被?|未被?|已得到|未得到|得到|获得|经过|受|"
                    r"进行|做|采取|采用|作为|纳入|分析|处理|变量|因素|指标|的|了|中|时)+$",
                    "",
                    part,
                )
                part = part.strip().strip("。；;，,！？!? \t")
                if part and part not in {"的", "了", "进行", "做", "分析", "处理", "研究", "变量", "因素", "指标"}:
                    variables.append(part)
            subject_match = _CONTROL_GROUP_RE.search(clause)
            signals.append({
                "mode": mode,
                "variables": list(dict.fromkeys(variables)),
                "subject": subject_match.group(1) if subject_match else None,
            })
    return signals


def _control_boundary_ok(claim: str, evidence: str) -> bool:
    claim_signals = _control_signals(claim)
    if not claim_signals:
        return True
    factual_claims = [s for s in claim_signals if s["mode"] != "advice"]
    if not factual_claims:
        return True
    ev_signals = _control_signals(evidence)
    if not ev_signals:
        return False
    claim_text = re.sub(r"\s+", "", str(claim or ""))
    for cs in factual_claims:
        matched = False
        for es in ev_signals:
            if es["mode"] != cs["mode"]:
                continue
            cs_subject, es_subject = cs.get("subject"), es.get("subject")
            if cs_subject and es_subject and cs_subject != es_subject:
                continue
            if es_subject in _CONTROL_OTHER_GROUPS and es_subject not in claim_text:
                continue
            if cs_subject in _CONTROL_OTHER_GROUPS and cs_subject not in re.sub(r"\s+", "", str(evidence or "")):
                continue
            claim_vars = set(cs.get("variables") or [])
            ev_vars = set(es.get("variables") or [])
            if claim_vars and not claim_vars.issubset(ev_vars):
                continue
            matched = True
            break
        if not matched:
            return False
    return True


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(str(text or "")) if s.strip()]


def _join_sentences(sentences: list[str], *, trailing: bool = True) -> str:
    cleaned = []
    for s in sentences:
        item = str(s or "").strip().strip("。！？!?；; ")
        if item:
            cleaned.append(item)
    if not cleaned:
        return ""
    return "。".join(cleaned) + ("。" if trailing else "")


def _is_question(text: str) -> bool:
    stripped = str(text or "").strip()
    if stripped.endswith(("?", "？")):
        return True
    return bool(re.search(r"(?:是否|能否|可否|吗|呢)\s*$", stripped))


def _is_advice_or_gap(text: str) -> bool:
    stripped = str(text or "").strip()
    if _ADVICE_START_RE.search(stripped):
        return True
    return bool(_GAP_RE.search(stripped))


def _state_flags(text: str) -> dict[str, bool]:
    compact = re.sub(r"\s+", "", str(text or ""))
    return {
        "confirmed": bool(_CONFIRMED_RE.search(compact)),
        "unconfirmed": bool(_UNCONFIRMED_RE.search(compact)),
        "rejected": bool(_REJECTED_RE.search(compact)),
        "proposal": bool(_PROPOSAL_RE.search(compact)),
    }


def _requires_support(
    sentence: str,
    *,
    valid_e_ids: set[str] | None = None,
    valid_m_ids: set[str] | None = None,
) -> bool:
    if _is_question(sentence):
        return False
    stripped = _strip_meta(sentence, valid_e_ids=valid_e_ids, valid_m_ids=valid_m_ids)
    if verification.numbers(stripped) or verification.quantities(stripped):
        return True
    control_claims = _control_signals(stripped)
    if control_claims and all(c["mode"] == "advice" for c in control_claims):
        if _DECISION_CLAIM_RE.search(stripped) and not _DECISION_REFUSAL_RE.search(stripped):
            return True
        return False
    # 事实状态（确认/未定/否决/提议）与历史决定断言优先于“建议/缺口”豁免：
    # 像“建议按这个要求执行，导师已确认”或“建议按你此前决定先定稿再核对”必须逐项核验。
    states = _state_flags(stripped)
    if any(states.values()):
        return True
    if _DECISION_CLAIM_RE.search(stripped) and not _DECISION_REFUSAL_RE.search(stripped):
        return True
    if control_claims and any(c["mode"] != "advice" for c in control_claims):
        return True
    if _is_advice_or_gap(stripped):
        return False
    if control_claims:
        return False
    return bool(_DOC_ASSERTION_RE.search(stripped))


_LATIN_LABEL_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9_\-]{0,}(?![A-Za-z0-9])")
_UNIT_WORDS = {"ms", "s", "h", "min", "km", "kg", "mg", "gb", "mb", "tb"}
_FILE_FORMAT_WORDS = {
    "csv", "tsv", "xlsx", "xlsm", "xls", "pdf", "docx", "doc",
    "pptx", "ppt", "md", "txt", "json", "html", "xml",
}
_DATE_TOKEN_RE = re.compile(
    r"(?<!\d)(?:\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?|\d{1,2}月\d{1,2}日?)(?!\d)"
)
_OBJECT_STOP_WORDS = {
    "可以", "需要", "应该", "已经", "尚未", "如果", "那么", "因为", "所以", "但是", "并且",
    "或者", "以及", "进行", "相关", "对应", "当前", "目前", "现有", "其中", "一个", "这个",
    "那个", "这些", "那些", "主要", "一定", "可能", "必须", "不得", "不能", "不是", "没有",
    "仍然", "依然", "只是", "仅仅", "说明", "表明", "表示", "认为", "进行", "用于", "作为",
    "排除", "剔除", "保留", "纳入", "采用", "过滤", "去除", "删除", "移除", "舍弃", "淘汰",
    "确认", "决定", "定稿", "核对", "比较", "判断", "观测", "额外", "支持", "要求", "规定",
    "有效", "失效", "过期", "作废", "提前", "到期",
}


def _cjk_words(text: str) -> set[str]:
    out: set[str] = set()
    try:
        import jieba  # type: ignore

        jieba.setLogLevel(60)
        for w in jieba.cut(text or ""):
            w = w.strip()
            if len(w) >= 2 and re.fullmatch(r"[\u4e00-\u9fff]+", w) and w not in _OBJECT_STOP_WORDS:
                out.add(w)
    except Exception:
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
            for i in range(len(seg) - 1):
                out.add(seg[i:i + 2])
    return out


def _object_mismatch(claim_clean: str, ev_clean: str) -> bool:
    """对象/标签替换检查：不同编号/主体（如 A设备 vs B设备、续租 vs 退租）不得相互借证。"""
    excluded_labels = _UNIT_WORDS | _FILE_FORMAT_WORDS
    claim_labels = {m.group(0).lower() for m in _LATIN_LABEL_RE.finditer(claim_clean)} - excluded_labels
    ev_labels = {m.group(0).lower() for m in _LATIN_LABEL_RE.finditer(ev_clean)} - excluded_labels
    if claim_labels - ev_labels:
        return True
    claim_words = _cjk_words(claim_clean)
    ev_words = _cjk_words(ev_clean)
    missing = {w for w in claim_words if w not in ev_words}
    if not missing:
        return False
    for word in missing:
        if len(word) < 2:
            continue
        for ev_word in ev_words:
            if len(ev_word) != len(word) or ev_word == word:
                continue
            same = sum(1 for a, b in zip(word, ev_word) if a == b)
            if same == len(word) - 1:
                return True
    return False


_EXPIRY_RE = semantics.EXPIRY_RE
_CURRENT_USE_RE = re.compile(
    r"(?:可以?按|按此|按该|按这|依此|依据这个|采用|确认|作为预算|用于预算|计入预算|"
    r"当前预算|现预算|按.{0,4}报价.{0,4}(?:确认|预算|执行|付款))"
)


def _expired_evidence_blocks_claim(claim: str, evidence: str) -> bool:
    m = _EXPIRY_RE.search(evidence or "")
    if not m:
        return False
    try:
        import datetime as _dt

        exp = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except (TypeError, ValueError):
        return False
    if exp >= _dt.date.today():
        return False
    if re.search(r"(?:过期|失效|已过|作废|不能再|不可用|不再有效)", claim or ""):
        return False
    return bool(_CURRENT_USE_RE.search(claim or ""))


def _labels_in(text: str) -> set[str]:
    return {
        m.group(0).lower()
        for m in _LATIN_LABEL_RE.finditer(text or "")
        if m.group(0).lower() not in (_UNIT_WORDS | _FILE_FORMAT_WORDS)
    }


def _dates_in(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0)) for m in _DATE_TOKEN_RE.finditer(text or "")}


def _has_competing_comma_clauses(clauses: list[str]) -> bool:
    """逗号分段是否存在竞争主体/批次/日期/同单位冲突数值。"""
    if len(clauses) <= 1:
        return False
    cohorts: set[str] = set()
    labels: set[str] = set()
    dates: set[str] = set()
    values_by_unit: dict[str, set[str]] = {}
    for clause in clauses:
        cohorts.update(str(c) for c in semantics.extract_cohorts(clause))
        labels.update(_labels_in(clause))
        dates.update(_dates_in(clause))
        for value, unit in verification.quantities(clause):
            values_by_unit.setdefault(unit, set()).add(value)
    if len(cohorts) >= 2 or len(labels) >= 2 or len(dates) >= 2:
        return True
    return any(len(values) >= 2 for values in values_by_unit.values())


def _marker_score(claim_clean: str, text: str, claim_words: set[str]) -> tuple[int, int, int, int, int]:
    return (
        len(claim_words & _cjk_words(text)),
        len(_labels_in(claim_clean) & _labels_in(text)),
        len(set(semantics.extract_cohorts(claim_clean)) & set(semantics.extract_cohorts(text))),
        len(_dates_in(claim_clean) & _dates_in(text)),
        len(verification.quantities(claim_clean) & verification.quantities(text)),
    )


def _select_evidence_for_claim(claim_clean: str, ev_clean: str) -> str:
    """同文存在多句/竞争对象时，按重合度定位证据；单一主体并列属性保留整句。"""
    claim_words = _cjk_words(claim_clean)
    if not claim_words:
        return ev_clean
    sentences = [s.strip() for s in re.split(r"[。；;\n]+", ev_clean) if s.strip()]
    if not sentences:
        return ev_clean
    if len(sentences) > 1:
        scored = [(len(claim_words & _cjk_words(sent)), sent) for sent in sentences]
        best = max(score for score, _ in scored)
        if best <= 0:
            return ev_clean
        chosen_sentences = [sent for score, sent in scored if score == best]
    else:
        chosen_sentences = sentences
    if len(chosen_sentences) > 1:
        return "；".join(chosen_sentences)
    sentence = chosen_sentences[0]
    clauses = [c.strip() for c in re.split(r"[，,]+", sentence) if c.strip()]
    if len(clauses) <= 1 or not _has_competing_comma_clauses(clauses):
        # 同一条规定的并列属性（如“先验收再付款，账期30天，质保金5%”）必须保留整句
        return sentence
    scored_clauses = [(_marker_score(claim_clean, clause, claim_words), clause) for clause in clauses]
    best_score = max(score for score, _ in scored_clauses)
    if best_score == (0, 0, 0, 0, 0):
        return sentence
    chosen = [clause for score, clause in scored_clauses if score == best_score]
    return "；".join(chosen)


_CONDITION_UNIT = (
    r"(?:亿元|万元|元|英亩|公里|千米|米|千克|毫克|公斤|克|小时|分钟|秒|"
    r"天|年|月|日|%|‰|(?:km|kg|mg|ms|s|h|min|gb|mb|tb)(?![a-z]))"
)
_CONDITION_QTY_RE = re.compile(
    r"(?P<num>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>" + _CONDITION_UNIT + r")",
    re.I,
)
# 长词优先，避免“不超过”被拆成“超过”、“不小于”被拆成“小于”
_PREFIX_OPS: tuple[tuple[str, str], ...] = (
    (r"小于等于|不超过|不多于|不大于|不高于|至多|最多|上限为?|<=|≤|以内|之内", "le"),
    (r"大于等于|不少于|不低于|不小于|至少|下限为?|达到|>=|≥", "ge"),
    (r"超过|大于|多于|高于|超出|逾|(?<![<>=!])>(?!=)", "gt"),
    (r"不足|少于|小于|低于|未满|未达到?|不到|<(?!=)", "lt"),
    (r"等于|==", "eq"),
)
_SUFFIX_OPS: tuple[tuple[str, str], ...] = (
    (r"及以上|以上", "ge"),
    (r"及以下|以下|以内|之内", "le"),
)
_COND_UNIT_ALIASES = {
    "kg": "千克", "公斤": "千克", "km": "公里", "千米": "公里",
    "mg": "毫克", "acre": "英亩", "acres": "英亩",
}


def _match_prefix_op(prefix: str) -> str | None:
    compact = re.sub(r"\s+", "", prefix or "")
    for pattern, op in _PREFIX_OPS:
        if re.search(r"(?:" + pattern + r")$", compact):
            return op
    return None


def _extract_conditions(text: str) -> list[tuple[str | None, str, str]]:
    """抽取“比较符 + 数值 + 单位”三元条件；没有比较符时记录为 None。"""
    value = verification.normalize(str(text or ""))
    out: list[tuple[str | None, str, str]] = []
    for m in _CONDITION_QTY_RE.finditer(value):
        num = m.group("num")
        unit = _COND_UNIT_ALIASES.get(m.group("unit").lower(), m.group("unit").lower())
        pre = value[max(0, m.start() - 10):m.start()]
        op = _match_prefix_op(pre)
        if op is None:
            tail = re.sub(r"\s+", "", value[m.end():m.end() + 6])
            for pattern, suffix_op in _SUFFIX_OPS:
                if re.match(pattern, tail):
                    op = suffix_op
                    break
        out.append((op, num, unit))
    return out


def _check_conditions(claim_clean: str, ev_clean: str) -> tuple[bool, str | None]:
    """主张中的阈值条件必须与同一局部证据的比较符、边界、数值和单位一致。"""
    claim_conds = _extract_conditions(claim_clean)
    if not claim_conds:
        return True, None
    ev_conds = _extract_conditions(ev_clean)
    for claim_op, claim_num, claim_unit in claim_conds:
        same_value = [c for c in ev_conds if c[1] == claim_num and c[2] == claim_unit]
        if not same_value:
            # 数值或单位缺失时交给后续数值/单位核验给出原因
            continue
        if claim_op is not None:
            if not any(op == claim_op for op, _, _ in same_value):
                return False, "comparator"
        else:
            # 原文带明确比较条件时，不能丢掉比较符只保留数字
            if same_value and not any(op is None for op, _, _ in same_value):
                return False, "comparator"
    return True, None


def _clause_supported(
    claim: str,
    evidence: str,
    *,
    valid_e_ids: set[str] | None = None,
    valid_m_ids: set[str] | None = None,
) -> bool:
    claim_clean = verification.normalize(_strip_meta(claim, valid_e_ids=valid_e_ids, valid_m_ids=valid_m_ids))
    ev_full = verification.normalize(str(evidence or ""))
    if not claim_clean.strip():
        return True

    # 轮次/批组限定（第一轮、第二轮等）在完整原文上核对
    claim_cohorts = set(semantics.extract_cohorts(claim_clean))
    ev_cohorts = set(semantics.extract_cohorts(ev_full))
    if claim_cohorts and not claim_cohorts.issubset(ev_cohorts):
        return False

    # 同一原文包含多个轮次/批组时，不能跨轮拼接证据：只保留与主张轮次匹配的局部片段
    ev_scope = ev_full
    if claim_cohorts and len(ev_cohorts) > len(claim_cohorts):
        ev_segments = [s.strip() for s in re.split(r"[。；;\n]+", ev_full) if s.strip()]
        matched = [s for s in ev_segments if claim_cohorts.issubset(set(semantics.extract_cohorts(s)))]
        if not matched:
            return False
        ev_scope = "。".join(matched)

    # 动作方向与否定（排除/保留反转、不再排除等）绑定到对应轮次的局部证据
    claim_group, _, _ = rule_matcher._extract_action(claim_clean, "")  # noqa: SLF001
    ev_group, _, _ = rule_matcher._extract_action(ev_scope, "")  # noqa: SLF001
    if claim_group != "rule" and ev_group != "rule" and claim_group != ev_group:
        return False

    ev_clean = _select_evidence_for_claim(claim_clean, ev_scope)

    # 比较符、边界是否包含、数值与单位绑定到同一条件
    conditions_ok, _ = _check_conditions(claim_clean, ev_clean)
    if not conditions_ok:
        return False

    # 数值与单位（含百分号、日期、金额）在归属对象对应的原文子句上核对
    claim_nums = verification.numbers(claim_clean)
    ev_nums = verification.numbers(ev_clean)
    if claim_nums - ev_nums:
        return False
    claim_quants = verification.quantities(claim_clean)
    ev_quants = verification.quantities(ev_clean)
    if claim_quants - ev_quants:
        return False

    # 明确否定子句不能凭空出现
    if _NEG_CLAUSE_RE.search(claim_clean) and not _NEG_CLAUSE_RE.search(ev_clean):
        return False

    # 确认 / 未定 / 否决 / 提议状态必须在同一局部证据上区分
    claim_state = _state_flags(claim_clean)
    ev_state = _state_flags(ev_scope)
    if claim_state["confirmed"] and (ev_state["unconfirmed"] or ev_state["rejected"] or ev_state["proposal"]) and not ev_state["confirmed"]:
        return False
    if claim_state["rejected"] and (ev_state["confirmed"] or ev_state["unconfirmed"] or ev_state["proposal"]) and not ev_state["rejected"]:
        return False
    if claim_state["unconfirmed"] and ev_state["confirmed"] and not ev_state["unconfirmed"]:
        return False

    # 讨论稿/未批准/提议/已撤销证据不能升级为“现行规定/现行规则”
    if (
        _CURRENT_RULE_RE.search(claim_clean)
        and not _REFUSAL_CUE_RE.search(claim_clean)
        and not _UNCONFIRMED_RE.search(claim_clean)
        and not _REJECTED_RE.search(claim_clean)
        and not _PROPOSAL_RE.search(claim_clean)
        and not _REVOKED_DOC_RE.search(claim_clean)
    ):
        ev_doc_status = classify_rule_document_status("", ev_scope)
        if ev_doc_status != "valid_current":
            return False

    # 过期报价不得继续用于确认当前预算/价格
    if _expired_evidence_blocks_claim(claim_clean, ev_full):
        return False

    # 直接引号内容必须原文可查
    for raw_quote in verification.extract_quotes(claim_clean, min_len=4):
        quote = verification.compact(raw_quote)
        if quote and quote not in verification.compact(ev_clean):
            return False

    # 对象/标签替换（A设备 vs B设备、续租 vs 退租等）
    if _object_mismatch(claim_clean, ev_full):
        return False

    # 科研事实边界：采集/测量不能升级成已经控制；建议与事实分开
    if not _control_boundary_ok(claim_clean, ev_scope):
        return False
    return True


def _memory_item_supports(sentence: str, mem: dict[str, Any]) -> bool:
    content = str(mem.get("content") or "").strip()
    if not content:
        return False
    if _CURRENT_RULE_RE.search(sentence) or _EXTERNAL_CONFIRM_RE.search(sentence):
        # 记忆只能支持历史偏好/决定，不能推成现行条款或外部事实
        return False
    status = str(mem.get("status") or "").strip().lower()
    if status and status not in {"active", "current"}:
        return False
    verify_state = str(mem.get("verify_state") or "").strip().lower()
    if verify_state in {"revoked", "deleted", "purged", "invalidated"}:
        return False
    mem_id = str(mem.get("id") or "")
    valid_m = {mem_id} if mem_id else set()
    is_decision_mem = str(mem.get("category") or "") == "task_decision"
    decision_claim = bool(_DECISION_CLAIM_RE.search(sentence))
    stripped_sentence = _strip_meta(sentence, valid_e_ids=set(), valid_m_ids=valid_m)
    claim_core = _MEMORY_CUE_STRIP_RE.sub(" ", stripped_sentence)
    mem_stripped = _strip_meta(content, valid_e_ids=set(), valid_m_ids=set())
    if not _memory_order_ok(claim_core, content, valid_e_ids=set(), valid_m_ids=valid_m):
        return False
    if _mem_neg_dropped(claim_core, content):
        return False
    claim_bigrams = _cjk_bigrams(claim_core)
    mem_bigrams = _cjk_bigrams(mem_stripped)
    if decision_claim or is_decision_mem:
        if not is_decision_mem or not bool(mem.get("user_confirmed")):
            return False
        if not claim_bigrams and not verification.numbers(claim_core):
            return False
        if claim_bigrams - mem_bigrams:
            return False
        return _clause_supported(claim_core, content, valid_e_ids=set(), valid_m_ids=valid_m)
    if not (claim_bigrams & mem_bigrams):
        return False
    if len(mem_bigrams) >= 2 and len(claim_bigrams & mem_bigrams) < 2:
        return False
    return _clause_supported(sentence, content, valid_e_ids=set(), valid_m_ids=valid_m)


def _memory_supports(
    sentence: str,
    used_memory_items: list[dict[str, Any]],
    *,
    bound_items: list[dict[str, Any]] | None = None,
    require_all_bound: bool = False,
) -> bool:
    candidates = list(bound_items) if bound_items is not None else list(used_memory_items)
    if not candidates:
        return False
    if _CURRENT_RULE_RE.search(sentence) or _EXTERNAL_CONFIRM_RE.search(sentence):
        return False
    # 每个历史断言必须由同一条有效记忆独立支持，禁止跨记忆拼接或借用确认状态
    if bound_items is not None:
        if require_all_bound and len(candidates) > 1:
            return all(_memory_item_supports(sentence, mem) for mem in candidates)
        return any(_memory_item_supports(sentence, mem) for mem in candidates)
    matched = [mem for mem in candidates if _memory_item_supports(sentence, mem)]
    if not matched:
        return False
    distinct_contents = {re.sub(r"\s+", "", str(m.get("content") or "")) for m in matched}
    # 无内联编号时必须唯一对应到同一决定内容，存在歧义时拒绝放行
    return len(distinct_contents) == 1
