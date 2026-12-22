"""回答与引用原文的一致性核验（v0.11.1）。

在模型结构化结果进入交付前做保守的字面/规则核验：
- 只使用模型实际被引用且本轮可见的原文窗口；
- 核对数值、单位、百分号、日期、轮次、动作方向、否定与确认状态；
- 记忆只能支持历史偏好/已确认决定，不替代文档证据；
- 单句可独立分离时移除危险句；无法安全分离时整段回退为本地原文与说明。
"""
from __future__ import annotations

import re
from typing import Any

from .. import fact_checks
from . import rule_matcher

_QUOTE_RE = re.compile(r"“([^”\n]{4,})”|「([^」\n]{4,})」")
_NEGATION_BEFORE_VERB_RE = re.compile(
    r"(?:不再|不是|不|未|没有|无需|无须|并非|尚未|未曾|并未|不用|不必)\s*$"
)
_CONFIRMED_RE = re.compile(
    r"(?:已经?确认|已经?确定|正式执行|已经?定稿|已经?要求|已经?决定|已经?纳入|已经?采用|"
    r"已定稿|已纳入|已采用|正式采用|已批准|批准纳入|(?<!尚未)(?<!未)(?<!待)(?<!不)(?<!经)批准|"
    r"已同意|同意纳入|(?<!不)(?<!未)(?<!尚)(?<!待)同意|已通过|(?<!尚未)(?<!未)(?<!待)(?<!不)通过|"
    r"已拍板|已敲定|明确要求|要求纳入|确认纳入|同意纳入|决定纳入)"
)
_UNCONFIRMED_RE = re.compile(
    r"(?:尚未确认|未确认|待确认|尚未确定|未确定|待定|尚未纳入|未纳入|尚未决定|还没确认|未明确|"
    r"尚未明确|尚未批准|未批准|待批准|尚未同意|未同意|待同意|尚未通过|待讨论|尚未讨论|尚在讨论|"
    r"是否纳入|是否确认|是否同意|是否批准)"
)
_REJECTED_RE = re.compile(
    r"(?:否决|已拒绝|拒绝|不同意|已驳回|驳回|不予批准|不批准|未采纳|已取消|取消纳入|未通过)"
)
_PROPOSAL_RE = re.compile(
    r"(?:提议|拟(?:定|于|将|纳入|增加|采用|提交|讨论|调整|修改)|计划|考虑|讨论中|待议|初步拟|草拟)"
)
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
    if fact_checks.numbers(stripped) or fact_checks.quantities(stripped):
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
    claim_labels = {m.group(0).lower() for m in _LATIN_LABEL_RE.finditer(claim_clean)} - _UNIT_WORDS
    ev_labels = {m.group(0).lower() for m in _LATIN_LABEL_RE.finditer(ev_clean)} - _UNIT_WORDS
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


_EXPIRY_RE = re.compile(
    r"有效(?:期)?(?:至|到|截止|止)?\s*[:：]?\s*(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})"
)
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


def _select_evidence_for_claim(claim_clean: str, ev_clean: str) -> str:
    """同一原文包含多个对象/日期时，按与主张重合最多的子句核对数值归属。"""
    claim_words = _cjk_words(claim_clean)
    if not claim_words:
        return ev_clean
    segments = [s.strip() for s in re.split(r"[。；;，,\n]+", ev_clean) if s.strip()]
    if len(segments) <= 1:
        return ev_clean
    scored = []
    for seg in segments:
        seg_words = _cjk_words(seg)
        scored.append((len(claim_words & seg_words), seg))
    best = max(s for s, _ in scored)
    if best <= 0:
        return ev_clean
    chosen = [seg for score, seg in scored if score == best]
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
    value = fact_checks.normalize(str(text or ""))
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
    claim_clean = fact_checks.normalize(_strip_meta(claim, valid_e_ids=valid_e_ids, valid_m_ids=valid_m_ids))
    ev_full = fact_checks.normalize(str(evidence or ""))
    if not claim_clean.strip():
        return True

    # 轮次/批组限定（第一轮、第二轮等）在完整原文上核对
    claim_cohorts = set(rule_matcher._extract_cohorts(claim_clean))  # noqa: SLF001
    ev_cohorts = set(rule_matcher._extract_cohorts(ev_full))  # noqa: SLF001
    if claim_cohorts and not claim_cohorts.issubset(ev_cohorts):
        return False

    # 同一原文包含多个轮次/批组时，不能跨轮拼接证据：只保留与主张轮次匹配的局部片段
    ev_scope = ev_full
    if claim_cohorts and len(ev_cohorts) > len(claim_cohorts):
        ev_segments = [s.strip() for s in re.split(r"[。；;\n]+", ev_full) if s.strip()]
        matched = [s for s in ev_segments if claim_cohorts.issubset(set(rule_matcher._extract_cohorts(s)))]  # noqa: SLF001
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
    claim_nums = fact_checks.numbers(claim_clean)
    ev_nums = fact_checks.numbers(ev_clean)
    if claim_nums - ev_nums:
        return False
    claim_quants = fact_checks.quantities(claim_clean)
    ev_quants = fact_checks.quantities(ev_clean)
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
    for a, b in _QUOTE_RE.findall(claim_clean):
        quote = fact_checks.compact(a or b)
        if quote and quote not in fact_checks.compact(ev_clean):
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
        if not claim_bigrams and not fact_checks.numbers(claim_core):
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


# ---------------------------------------------------------------- 主问题相关性

# 跨领域常见“所问属性”概念组；只用于检查回答是否覆盖用户所问，不绑定具体题目。
_CONCEPT_GROUPS: dict[str, tuple[str, ...]] = {
    "amount": (
        "预算", "金额", "价格", "报价", "费用", "成本", "花费", "支出", "收费", "收入",
        "利润", "售价", "总价", "单价", "多少钱",
    ),
    "date": ("日期", "哪天", "何时", "什么时候", "几号", "截止", "开始日期", "结束日期"),
    "duration": (
        "天数", "工期", "周期", "时长", "时限", "用时", "多久", "几天", "交付时间",
        "交付周期", "交付天数", "小时数", "工作日",
    ),
    "warranty": ("保修期", "质保期", "保修", "质保", "三包期", "保修年限", "质保年限"),
    "exclude": ("排除", "剔除", "筛选", "过滤", "筛除", "去除"),
    "include": ("保留", "纳入", "计入", "录入"),
    "threshold": ("阈值", "上限", "下限", "门槛"),
    "quantity": ("数量", "人数", "份数", "个数", "次数", "比例", "占比", "百分比", "增长率"),
}
_CONCEPT_LABELS = {
    "amount": "金额/费用",
    "date": "日期",
    "duration": "天数/工期",
    "warranty": "保修期",
    "exclude": "排除/筛选",
    "include": "纳入/保留",
    "threshold": "阈值",
    "quantity": "数量/比例",
}
_COMPARE_RE = re.compile(r"(?:不同|区别|差异|对比|比较|分别|各自|相比|哪个|哪一个|哪种|vs|VS)")
_MULTI_UNIT_RE = re.compile(r"(?:不同|各|几|多|两)(?:个|种|批|轮|期|组|方案|类)")
_REFUSAL_CUE_RE = re.compile(
    r"(?:未提供|未找到|未查到|查不到|没有找到|没有提供|没有提及|未提及|未包含|不包含|缺少|缺失|"
    r"暂无|暂未查到|无法确认|不能确认|未明确|未说明|无相关|没有相关|没有直接)"
)
_PAIRED_ATTR_RE = re.compile(
    r"(?P<l1>[\u4e00-\u9fff]{1,4}?)(?P<suf>日期|时间|成本|费用|价格|金额|天数|周期)"
    r"(?:和|与|及|、|以及)(?P<l2>[\u4e00-\u9fff]{1,4}?)(?P=suf)"
)


def _compact_match(text: str) -> str:
    return re.sub(r"\s+", "", fact_checks.normalize(str(text or "")))


def _question_cohorts(message: str) -> list[str]:
    return list(dict.fromkeys(rule_matcher._extract_cohorts(message or "")))  # noqa: SLF001


def _evidence_cohorts(evidence_pool: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for item in evidence_pool or []:
        text = f"{item.get('name') or ''} {item.get('snippet') or ''}"
        for c in rule_matcher._extract_cohorts(text):  # noqa: SLF001
            if c not in found:
                found.append(c)
    return found


def _concept_covered(group: str, context: str) -> bool:
    compact = _compact_match(context)
    if any(term in compact for term in _CONCEPT_GROUPS[group]):
        return True
    if group == "amount":
        return bool(re.search(r"(?:\d+(?:\.\d+)?\s*(?:亿|万|千)?元|(?:\d+(?:\.\d+)?\s*万(?!元))|美元|人民币)", compact))
    if group == "duration":
        return bool(re.search(r"\d+(?:\.\d+)?\s*(?:个?工作日|天|小时|分钟|周|个月)", compact))
    if group == "date":
        return bool(re.search(r"(?:\d{2,4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}\s*月\s*\d{1,2}\s*号)", compact))
    if group == "warranty":
        return bool(re.search(r"(?:(?:保修|质保|三包)[^。；，,]{0,8}\d|\d+\s*(?:年|个月))", compact))
    if group == "quantity":
        return bool(re.search(r"\d+(?:\.\d+)?\s*(?:%|个|人|份|次|例|条|台|件)", compact))
    return False


def _match_question_concepts(message: str) -> dict[str, list[str]]:
    compact = _compact_match(message)
    matched: dict[str, list[str]] = {}
    for group, terms in _CONCEPT_GROUPS.items():
        hits = [t for t in terms if t in compact]
        if hits:
            matched[group] = hits
    return matched


def _clean_attr_label(raw: str) -> str:
    value = re.sub(r"^(?:本|该|这|那|以及|和|与|及|、|，|,|的)+", "", str(raw or ""))
    parts = [p for p in re.split(r"[的和与及、，,]", value) if p]
    value = parts[-1] if parts else value
    return value or str(raw or "")


def _paired_attribute_labels(message: str) -> list[str]:
    """识别“安装日期和验收日期”这类同后缀成对属性，要求回答分别覆盖双方。"""
    compact = _compact_match(message)
    labels: list[str] = []
    for m in _PAIRED_ATTR_RE.finditer(compact):
        for raw in (m.group("l1"), m.group("l2")):
            cleaned = _clean_attr_label(raw)
            if len(cleaned) > 2:
                cleaned = cleaned[-2:]
            if len(cleaned) >= 2 and cleaned not in labels:
                labels.append(cleaned)
    return labels


def _question_object_labels(message: str) -> list[str]:
    compact = _compact_match(message)
    compare = bool(_COMPARE_RE.search(compact))
    labels: list[str] = []
    nouns = r"(?:方案|产品|设备|项目|批次|版本|型号|套餐|规格)"

    def add(label: str) -> None:
        if label and label not in labels:
            labels.append(label)

    for m in re.finditer(nouns + r"([甲乙丙丁]{1,2})", compact):
        for ch in m.group(1):
            add(ch)
    for m in re.finditer(r"([甲乙丙丁])" + nouns, compact):
        add(m.group(1))
    file_exts = {"md", "pdf", "doc", "docx", "txt", "xlsx", "xls", "pptx", "ppt", "csv"}
    for m in re.finditer(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]?)(?![A-Za-z0-9])", compact):
        tok = m.group(1)
        if tok.lower() in _UNIT_WORDS or tok.lower() in file_exts or re.fullmatch(r"[EMem]\d+", tok):
            continue
        if m.start() > 0 and compact[m.start() - 1] == ".":
            continue
        around = compact[max(0, m.start() - 3): m.end() + 3]
        if re.search(nouns, around) or (compare and len(tok) == 1 and tok.isupper()) or (
            compare and len(tok) <= 2 and tok.isalpha()
        ):
            add(tok)
    return labels


def _label_covered(label: str, context_compact: str) -> bool:
    key = _compact_match(label)
    if not key:
        return True
    return key.lower() in context_compact.lower()


def _common_distinctive(labels: list[str]) -> list[str]:
    if len(labels) < 2:
        return labels
    prefix = labels[0]
    for item in labels[1:]:
        while prefix and not item.startswith(prefix):
            prefix = prefix[:-1]
    suffix = labels[0]
    for item in labels[1:]:
        while suffix and not item.endswith(suffix):
            suffix = suffix[1:]
    out: list[str] = []
    for item in labels:
        start = len(prefix)
        end = len(item) - len(suffix) if len(suffix) < len(item) - start else len(item)
        part = item[start:end].strip()
        out.append(part or item)
    return out


def _question_requirements(
    message: str,
    evidence_pool: list[dict[str, Any]],
) -> dict[str, Any]:
    compact = _compact_match(message)
    concepts = _match_question_concepts(message)
    q_cohorts = _question_cohorts(message)
    compare = bool(_COMPARE_RE.search(compact))
    ev_cohorts = _evidence_cohorts(evidence_pool)
    req_cohorts = list(q_cohorts)
    if not req_cohorts and (compare or _MULTI_UNIT_RE.search(compact)) and len(ev_cohorts) >= 2:
        req_cohorts = ev_cohorts
    object_labels = _question_object_labels(message)
    paired = _paired_attribute_labels(message)
    return {
        "concepts": concepts,
        "cohorts": req_cohorts,
        "object_labels": object_labels,
        "paired_labels": paired,
        "compare": compare,
    }


def assess_answer_relevance(
    *,
    message: str,
    action: str,
    inference: str,
    gaps: list[str],
    evidence_pool: list[dict[str, Any]],
    used_memory_ids: list[str],
    recalled_memories: list[dict[str, Any]] | None = None,
    insufficient_evidence: bool = False,
) -> dict[str, Any]:
    """判断可见回答是否覆盖用户明确问到的对象、轮次与属性；保留原文一致性检查之后再调用。"""
    if not str(message or "").strip():
        return {"relevant": True, "reason": None, "missing": []}
    answer_claims = f"{action or ''}\n{inference or ''}".strip()
    if not answer_claims:
        return {"relevant": True, "reason": None, "missing": []}

    mem_by_code = {str(m.get("id")): m for m in (recalled_memories or []) if m.get("id")}
    used_text = "\n".join(str(mem_by_code[c].get("content") or "") for c in used_memory_ids if c in mem_by_code)
    base_context = "\n".join(x for x in [answer_claims, used_text] if x)
    refusal_like = bool(insufficient_evidence) or bool(_REFUSAL_CUE_RE.search(base_context))

    # 纯建议/提问且没有事实断言时不强制相关性；但显式 insufficient_evidence 仍检查具体缺口。
    factual = any(
        _requires_support(sent) and not _is_question(sent)
        for sent in _split_sentences(answer_claims)
    )
    if not factual and not insufficient_evidence:
        return {"relevant": True, "reason": None, "missing": []}

    req = _question_requirements(message, evidence_pool)
    gap_text = "\n".join(str(g or "") for g in (gaps or []))
    coverage_context = base_context + (("\n" + gap_text) if refusal_like else "")
    coverage_compact = _compact_match(coverage_context)

    missing: list[str] = []
    for cohort in req["cohorts"]:
        if _compact_match(cohort) not in coverage_compact:
            missing.append(cohort)
    for group, hits in req["concepts"].items():
        if not _concept_covered(group, coverage_context):
            missing.append("、".join(hits) or _CONCEPT_LABELS[group])

    labels = [*req["object_labels"], *req["paired_labels"]]
    distinctive_map: dict[str, str] = {}
    for label in labels:
        distinctive_map[label] = label
    if req["object_labels"]:
        for label, part in zip(req["object_labels"], _common_distinctive(req["object_labels"])):
            if len(labels) > 1 or len(label) > 1:
                distinctive_map[label] = part
    if req["paired_labels"]:
        # 成对属性中相同的“安装/验收”等无公共前缀，保持原标签；若有共同词缀则取区分部分
        pass
    for label, part in distinctive_map.items():
        if not (_label_covered(label, coverage_compact) or _label_covered(part, coverage_compact)):
            missing.append(label)

    missing = list(dict.fromkeys(missing))
    if not missing:
        return {"relevant": True, "reason": None, "missing": []}

    missing_text = "、".join(missing)
    if req["compare"]:
        reason = (
            f"模型回答只覆盖了部分对象，缺少：{missing_text}，已按部分回答处理并回退本地查证结果。"
        )
    else:
        reason = (
            f"模型回答与问题不匹配，未覆盖用户所问的：{missing_text}，"
            "已省略无关建议并回退本地查证结果。"
        )
    return {"relevant": False, "reason": reason, "missing": missing}


def local_focus_gaps(message: str, citations: list[dict[str, Any]]) -> list[str]:
    """本地回退时检查现有原文片段是否覆盖明确问到的轮次、属性与比较双方；不足则给出具体缺口。"""
    pool = [
        {"name": c.get("name") or "", "snippet": c.get("snippet") or c.get("excerpt") or ""}
        for c in (citations or [])
    ]
    req = _question_requirements(message, pool)
    if not req["cohorts"] and not req["concepts"] and not req["object_labels"] and not req["paired_labels"]:
        return []
    contexts = [_compact_match(f"{p['name']} {p['snippet']}") for p in pool]
    missing: list[str] = []

    def covered_by_some(check) -> bool:
        return any(check(ctx) for ctx in contexts)

    concept_terms = req["concepts"]
    if req["cohorts"]:
        for cohort in req["cohorts"]:
            cohort_key = _compact_match(cohort)
            for group, hits in concept_terms.items():
                ok = any(
                    cohort_key in ctx and _concept_covered(group, ctx)
                    for ctx in contexts
                )
                if not ok:
                    missing.append(f"{cohort}{'、'.join(hits) if hits else _CONCEPT_LABELS[group]}")
            if not concept_terms and not covered_by_some(lambda ctx, ck=cohort_key: ck in ctx):
                missing.append(cohort)
    else:
        for group, hits in concept_terms.items():
            if not covered_by_some(lambda ctx, g=group: _concept_covered(g, ctx)):
                missing.append("、".join(hits) or _CONCEPT_LABELS[group])
    labels = [*req["object_labels"], *req["paired_labels"]]
    if labels:
        distinctive = _common_distinctive(labels) if req["object_labels"] else labels
        for label in labels:
            part = distinctive[req["object_labels"].index(label)] if label in req["object_labels"] else label
            if not covered_by_some(lambda ctx, lb=label, pt=part: _label_covered(lb, ctx) or _label_covered(pt, ctx)):
                missing.append(label)
    return list(dict.fromkeys(missing))


# ---------------------------------------------------------------- 多批次/多版本适用范围与生效状态判定

_SCOPE_TRIGGER_PREFIX_RE = re.compile(
    r"^\s*(?:请|帮我)?(?:只看|仅看|只查|仅查|只在|仅在|只从|仅从|只搜|仅搜|限定在?|限看|关于|对于|针对)\s*"
)
_SCOPE_PROJECT_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?(?:采购|研究|项目|实验|试验|课题|方案|合同|计划))"
)
_SCOPE_TOPIC_STOP = {
    "现行", "当前", "现在", "目前", "规则", "规定", "条款", "要求", "制度", "规范", "标准",
    "之前", "以前", "此前", "上次", "历史", "过去", "决定", "怎么", "如何", "什么", "哪些",
    "是否", "能否", "可以", "应该", "需要", "确认", "定下", "拍板", "选定", "记录", "记忆",
    "原文", "依据", "资料", "文件", "材料", "区别", "不同", "差异", "对比", "比较", "分别",
    "各自", "相比", "一下", "查一下", "找一下", "看看", "帮我", "请问", "我", "你", "我们",
    "用户", "这里", "那里", "这个", "那个", "这些", "那些", "还有", "有关", "关于", "针对",
    "对于", "限定", "只查", "仅查", "只看", "仅看", "只搜", "仅搜", "通知", "讨论稿", "草案",
    "草稿", "意见稿", "征求意见稿", "方案", "版本", "批次", "批", "轮", "期", "组",
}
_REVOKED_DOC_RE = re.compile(
    r"(?:已撤销|撤销|已废止|废止|已作废|作废|已取消|已失效|已过期|已停用|不再执行|不再适用|"
    r"否决|已拒绝|已驳回|不予批准|不批准|未通过|未采纳|废除|已废除)"
)
_DRAFT_DOC_CUE_RE = re.compile(
    r"(?:尚未批准|未批准|未获批|待审批|待批准|尚待批准|尚未生效|未生效|未定稿|待定稿|"
    r"尚未确认|未确认|待确认|尚未确定|未确定|待定|仅供参考|仅供讨论|仅为提议|仅作提议|"
    r"尚在讨论|讨论中|拟定|征求意见稿|讨论稿|草案|草稿|意见稿|初稿|试行稿|征求意见)"
)
_DRAFT_NAME_RE = re.compile(r"(?:讨论稿|征求意见稿|意见稿|草案|草稿|待审|初稿|未批准)")
_EXPLICIT_EFFECTIVE_RE = re.compile(
    r"(?:已批准|已获批|正式批准|正式生效|已生效|正式执行|已正式执行|正式发布|已定稿|现行有效|现行规定|现行规则)"
)
_EXPLICIT_EFFECTIVE_NEG_RE = re.compile(
    r"(?:尚未|并未|未曾|未|不|非|待)\s*(?:批准|获批|生效|定稿|执行|发布)"
)
_LEADING_HEADING_STRIP_RE = re.compile(r"^(?:#{1,6}\s+[^\n：:]{1,40}?(?=\s+[\u4e00-\u9fffA-Za-z0-9]|$)\s*)+")


def _extract_scope_project(text: str) -> str:
    cleaned = _SCOPE_TRIGGER_PREFIX_RE.sub("", str(text or "").strip())
    m = _SCOPE_PROJECT_RE.search(cleaned)
    if m:
        ent = _SCOPE_TRIGGER_PREFIX_RE.sub("", m.group(1)).strip()
        ent = re.sub(r"^(?:请问|帮我|查看|查询|查一下|找一下|确认|关于|针对|对于|有关|按|依据)+", "", ent).strip()
        if len(ent) >= 2:
            return ent
    return rule_matcher._extract_project(cleaned)  # noqa: SLF001


def _scope_topic_terms(text: str, *, project: str = "", cohorts: list[str] | None = None) -> set[str]:
    cleaned = _SCOPE_TRIGGER_PREFIX_RE.sub(" ", str(text or ""))
    if project:
        cleaned = cleaned.replace(project, " ")
    for c in cohorts or []:
        cleaned = cleaned.replace(c, " ")
    cleaned = re.sub(r"第\s*[一二三四五六七八九十\d]+\s*[轮期批组]", " ", cleaned)
    terms: set[str] = set()
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9_\-]{1,}", cleaned):
        tok = m.group(0).lower()
        if tok not in _UNIT_WORDS and not re.fullmatch(r"[em]\d+", tok):
            terms.add(tok)
    for w in _cjk_words(cleaned):
        if w not in _SCOPE_TOPIC_STOP and len(w) >= 2:
            terms.add(w)
    return terms


def extract_scope_profile(question: str, *, task_goal: str = "") -> dict[str, Any]:
    """抽取当前问题的项目、批次/轮次、对象、概念与比较意图，用于多来源范围判定。"""
    q = str(question or "").strip()
    cohorts = _question_cohorts(q)
    if not cohorts and task_goal and _DECISION_CLAIM_RE.search(q):
        cohorts = _question_cohorts(task_goal)
    objects = _question_object_labels(q)
    concepts = _match_question_concepts(q)
    project = _extract_scope_project(q) or _extract_scope_project(task_goal)
    topic_terms = _scope_topic_terms(q, project=project, cohorts=cohorts)
    compact = _compact_match(q)
    wants_compare = bool(
        _COMPARE_RE.search(compact)
        or _MULTI_UNIT_RE.search(compact)
        or len(cohorts) >= 2
        or len(objects) >= 2
    )
    return {
        "question": q,
        "cohorts": cohorts,
        "objects": objects,
        "concepts": concepts,
        "project": project,
        "topic_terms": topic_terms,
        "wants_compare": wants_compare,
    }


def _strip_doc_ext(name: str) -> str:
    return re.sub(r"\.(?:md|pdf|docx?|txt|xlsx?|pptx?|csv)$", "", str(name or "").strip(), flags=re.I)


def classify_scope_match(
    profile: dict[str, Any],
    text: str,
    *,
    meta_text: str = "",
    task_id: str | None = None,
    item_task_id: str | None = None,
) -> tuple[str, list[str]]:
    """判断候选记忆或原文是否属于当前问题的适用范围；返回 (状态, 命中批次列表)。"""
    combined = f"{meta_text or ''} {text or ''}".strip()
    if not combined:
        return "off_topic", []

    q_project = str(profile.get("project") or "")
    item_project = _extract_scope_project(combined)
    if q_project and item_project:
        if q_project not in item_project and item_project not in q_project:
            return "other_project", []

    q_objects = set(profile.get("objects") or [])
    if q_objects:
        item_objects = set(_question_object_labels(combined))
        if item_objects and not (q_objects & item_objects):
            return "other_object", []

    q_cohorts = list(profile.get("cohorts") or [])
    item_cohorts = list(dict.fromkeys(rule_matcher._extract_cohorts(combined)))  # noqa: SLF001
    same_task = bool(task_id and item_task_id and str(task_id) == str(item_task_id))

    if q_cohorts:
        overlap = [c for c in item_cohorts if c in q_cohorts]
        if item_cohorts and not overlap:
            return "other_cohort", []
        if not item_cohorts and not same_task:
            return "unattributed", []
        matched_cohorts = overlap or q_cohorts
    else:
        matched_cohorts = item_cohorts

    q_concepts = profile.get("concepts") or {}
    if q_concepts:
        if not any(_concept_covered(group, combined) for group in q_concepts):
            return "off_topic", []

    q_terms = profile.get("topic_terms") or set()
    if q_terms and not same_task and not q_cohorts:
        item_compact = _compact_match(combined).lower()
        if not any(term.lower() in item_compact for term in q_terms):
            return "off_topic", []

    return "matched", matched_cohorts


def extract_relevant_snippet_scope(
    snippet: str,
    name: str,
    target_cohorts: list[str],
) -> str:
    """多批次混在同一文档时，只抽取目标批次对应的句子（沿用标题或前句批次）。"""
    raw = str(snippet or "").strip()
    if not target_cohorts or not raw:
        return raw
    # 先剥离紧贴在正文开头的 markdown 标题，以免把文件名/标题当成独立句子混淆切分
    sentences = _split_sentences(raw)
    if len(sentences) <= 1:
        return raw
    name_cohorts = list(rule_matcher._extract_cohorts(_strip_doc_ext(name)))  # noqa: SLF001
    target_set = set(target_cohorts)
    matched: list[str] = []
    inherited: list[str] = list(name_cohorts)
    any_sentence_has_cohort = False
    for sent in sentences:
        sc = list(rule_matcher._extract_cohorts(sent))  # noqa: SLF001
        if sc:
            any_sentence_has_cohort = True
            inherited = sc
            if target_set & set(sc):
                matched.append(sent)
        elif inherited and (target_set & set(inherited)):
            matched.append(sent)
    if matched:
        return "。".join(matched)
    if any_sentence_has_cohort:
        return ""
    return raw


def classify_rule_document_status(
    name: str,
    snippet: str,
    target_cohorts: list[str] | None = None,
) -> str:
    """区分“现行有效规定 / 未批准讨论稿或提议 / 已撤销或失效”。"""
    scoped = extract_relevant_snippet_scope(snippet, name, list(target_cohorts or []))
    if not scoped:
        return "draft_or_unconfirmed"
    scoped_compact = _compact_match(scoped)
    body_for_check = scoped_compact

    # 1) 检查已撤销/废止/作废/否决/驳回
    if _REVOKED_DOC_RE.search(body_for_check):
        # 仅当同一句/片段明确覆盖“已重新生效/已批准”且不在否定前瞻下才视为有效
        has_override = bool(
            _EXPLICIT_EFFECTIVE_RE.search(body_for_check)
            and not _EXPLICIT_EFFECTIVE_NEG_RE.search(body_for_check)
            and not re.search(r"(?:原|旧).{0,6}(?:现行|正式|已生效)", body_for_check)
        )
        if not has_override or re.search(r"(?:已撤销|已废止|已作废|已取消|已失效|已停用|不再执行|不再适用)", body_for_check):
            return "revoked"

    # 2) 检查有效期过期
    em = _EXPIRY_RE.search(scoped)
    if em:
        try:
            import datetime as _dt

            exp = _dt.date(int(em.group(1)), int(em.group(2)), int(em.group(3)))
            if exp < _dt.date.today():
                return "revoked"
        except (TypeError, ValueError):
            pass

    # 3) 检查讨论稿/尚未批准/提议/未确认（正文优先于文件名）
    st = _state_flags(body_for_check)
    if _DRAFT_DOC_CUE_RE.search(body_for_check) or st["unconfirmed"]:
        return "draft_or_unconfirmed"
    if st["proposal"] and not (
        _EXPLICIT_EFFECTIVE_RE.search(body_for_check) and not _EXPLICIT_EFFECTIVE_NEG_RE.search(body_for_check)
    ):
        return "draft_or_unconfirmed"

    # 4) 文件名标注讨论稿/草案/草稿/征求意见稿，且正文未明确说明“已批准/已生效/已定稿”
    clean_name = _strip_doc_ext(name)
    if clean_name and _DRAFT_NAME_RE.search(clean_name):
        if not (
            _EXPLICIT_EFFECTIVE_RE.search(body_for_check)
            and not _EXPLICIT_EFFECTIVE_NEG_RE.search(body_for_check)
        ):
            return "draft_or_unconfirmed"

    return "valid_current"


def memories_conflict(mem_a: dict[str, Any], mem_b: dict[str, Any]) -> bool:
    """判断同一适用范围内的两条历史决定是否互相冲突。"""
    ca = str(mem_a.get("content") or "").strip()
    cb = str(mem_b.get("content") or "").strip()
    if not ca or not cb:
        return False
    na = _compact_match(ca)
    nb = _compact_match(cb)
    if na == nb:
        return False
    oa = _extract_order_pair(ca, valid_e_ids=set(), valid_m_ids=set())
    ob = _extract_order_pair(cb, valid_e_ids=set(), valid_m_ids=set())
    if oa and ob and oa != ob:
        return True
    if _mem_neg_dropped(ca, cb) or _mem_neg_dropped(cb, ca):
        return True
    nums_a = fact_checks.quantities(ca) or fact_checks.numbers(ca)
    nums_b = fact_checks.quantities(cb) or fact_checks.numbers(cb)
    if nums_a and nums_b and nums_a != nums_b:
        return True
    return na not in nb and nb not in na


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
                    grp_cohorts = list(rule_matcher._extract_cohorts(grp))  # noqa: SLF001
                    if grp_cohorts:
                        inherited_cohorts = grp_cohorts
                    effective_grp = grp
                    if not grp_cohorts and inherited_cohorts:
                        stripped_grp = _strip_meta(grp, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
                        grp_group, _, _ = rule_matcher._extract_action(stripped_grp, "")  # noqa: SLF001
                        if (
                            fact_checks.numbers(stripped_grp)
                            or fact_checks.quantities(stripped_grp)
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
                clause_cohorts = list(rule_matcher._extract_cohorts(clause))  # noqa: SLF001
                if clause_cohorts:
                    inherited_cohorts = clause_cohorts
                effective_clause = clause
                if not clause_cohorts and inherited_cohorts:
                    stripped_clause = _strip_meta(clause, valid_e_ids=valid_e_set, valid_m_ids=valid_m_set)
                    clause_group, _, _ = rule_matcher._extract_action(stripped_clause, "")  # noqa: SLF001
                    if (
                        fact_checks.numbers(stripped_clause)
                        or fact_checks.quantities(stripped_clause)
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
        if fact_checks.numbers(stripped_err) or fact_checks.quantities(stripped_err):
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
