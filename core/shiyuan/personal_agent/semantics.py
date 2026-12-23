"""Personal Agent 共享语义基元（v0.13 架构瘦身）。

集中维护跨模块复用的批次/轮次、项目实体、文档生效/草案/废止状态、未确认/未决状态正则与纯函数，
避免 rule_matcher / grounding / understanding / followups / conversation_* 重复定义或私有跨调。
所有正则与既有实现保持逐字一致，确保纯重构零行为漂移。
"""
from __future__ import annotations

import datetime as _dt
import re
import unicodedata


def normalize_text(text: str) -> str:
    """统一数字/符号/千分位/百分号格式，供语义与事实核验共用。"""
    value = unicodedata.normalize("NFKC", str(text or "")).replace("−", "-")
    value = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", value)
    return re.sub(r"(?<=\d)\s+%", "%", value)

# ---------------------------------------------------------------- 批次 / 轮次 / 分组

COHORT_RE = re.compile(
    r"(第\s*[一二三四五六七八九十\d]+\s*[轮期批组]"
    r"|[一二三四]期"
    r"|(?:对照|实验|干预|观察|测试|初筛|复筛|正式|预实验|主|[甲乙丙丁ABCD])\s*[组队批]"
    r"|预实验|正式实验)"
)

_DIGIT_MAP = {
    "1": "一",
    "2": "二",
    "3": "三",
    "4": "四",
    "5": "五",
    "6": "六",
    "7": "七",
    "8": "八",
    "9": "九",
}


def normalize_cohort(raw: str) -> str:
    """将阿拉伯数字轮次/批次规范化为中文数字（如“第1批” -> “第一批”）。"""
    compact = re.sub(r"\s+", "", raw or "")
    for d, zh in _DIGIT_MAP.items():
        compact = compact.replace(d, zh)
    return compact


def extract_cohorts(text: str) -> tuple[str, ...]:
    """抽取文本中出现的所有规范化批次/轮次/分组标识（保序去重）。"""
    found: list[str] = []
    for m in COHORT_RE.finditer(text or ""):
        norm = normalize_cohort(m.group(0))
        if norm and norm not in found:
            found.append(norm)
    return tuple(found)


# ---------------------------------------------------------------- 项目 / 范围实体

PROJ_ENTITY_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?(?:研究|项目|实验|试验|课题|方案))"
)
_PROJ_LEAD_STRIP_RE = re.compile(
    r"^(?:用户)?(?:已)?(?:确认|同意|决定|采用|记录|关于|针对|对于|按照|根据|核对|沿用)+"
)

SCOPE_TRIGGER_PREFIX_RE = re.compile(
    r"^\s*(?:请|帮我)?(?:只看|仅看|只查|仅查|只在|仅在|只从|仅从|只搜|仅搜|限定在?|限看|关于|对于|针对)\s*"
)
SCOPE_PROJECT_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?(?:采购|研究|项目|实验|试验|课题|方案|合同|计划))"
)
_SCOPE_LEAD_STRIP_RE = re.compile(
    r"^(?:请问|帮我|查看|查询|查一下|找一下|确认|关于|针对|对于|有关|按|依据)+"
)


def extract_project(
    text: str,
    heading_context: str = "",
    doc_name: str = "",
    scope_topic: str = "",
) -> str:
    """从规则正文、标题、主题或文件名抽取项目/研究实体名。"""
    for probe in (text, heading_context, scope_topic, doc_name):
        cleaned_probe = _PROJ_LEAD_STRIP_RE.sub("", (probe or "").strip())
        m = PROJ_ENTITY_RE.search(cleaned_probe)
        if m:
            ent = _PROJ_LEAD_STRIP_RE.sub("", m.group(1)).strip()
            for tail in ("规则", "标准", "规范", "问卷"):
                ent = ent.removesuffix(tail)
            if len(ent) >= 2:
                return ent
    if scope_topic:
        return scope_topic.strip()
    return ""


def extract_scope_project(text: str) -> str:
    """抽取适用范围比较用的项目/采购/合同实体名（先剥离触发词，回退到 extract_project）。"""
    cleaned = SCOPE_TRIGGER_PREFIX_RE.sub("", str(text or "").strip())
    m = SCOPE_PROJECT_RE.search(cleaned)
    if m:
        ent = SCOPE_TRIGGER_PREFIX_RE.sub("", m.group(1)).strip()
        ent = _SCOPE_LEAD_STRIP_RE.sub("", ent).strip()
        if len(ent) >= 2:
            return ent
    return extract_project(cleaned)


# ---------------------------------------------------------------- 未确认 / 提议 / 未决状态

UNCONFIRMED_CUE_RE = re.compile(
    r"(?:尚未确认|未确认|待确认|尚未确定|未确定|待定|尚未纳入|未纳入|尚未决定|还没确认|未明确|"
    r"尚未明确|尚未批准|未批准|待批准|尚未同意|未同意|待同意|尚未通过|待讨论|尚未讨论|尚在讨论|"
    r"是否纳入|是否确认|是否同意|是否批准)"
)

UNCONFIRMED_SNIP_RE = re.compile(
    r"(?:尚未确认|未确认|待确认|尚未确定|未确定|待定|尚未纳入|未纳入|尚未决定|还没确认|未明确|尚未明确|待核对|待核实)"
)

# “提及了缺口”不等于“给出了答案”：尚未确定、拟讨论、待批复、仅提出问题的句子不算依据
UNSETTLED_CUE_RE = re.compile(
    r"(尚未|还未|暂未|仍未|暂不|暂缓|未(?:经)?(?:确定|定|明确|敲定|批复|审定|通过|公布)|有待|另行(?:通知|确定|讨论|公布)"
    r"|等待|等(?:导师|老师|组会|审批|批复)|待(?:导师|老师|组会|上会|审批|批复|确认|定|讨论|议|核实|商议|研究|定稿|明确)"
    r"|拟(?:讨论|定|采用|于|提交|在|将|报|上会)|(?:讨论|研究|协商|审议)(?:后|之后再)|下次(?:组会|会议|讨论)"
    r"|(?:再|后)(?:行)?(?:确定|议|讨论)(?!了)|不确定|存疑|待定|暂定|考虑中|讨论中|提议|建议|是否)"
)

PROPOSAL_CUE_RE = re.compile(
    r"(?:提议|拟(?:定|于|将|纳入|增加|采用|提交|讨论|调整|修改)|计划|考虑|讨论中|待议|初步拟|草拟)"
)


# ---------------------------------------------------------------- 文档生效 / 草案 / 废止状态

REVOKED_DOC_RE = re.compile(
    r"(?:已撤销|撤销|已废止|废止|已作废|作废|已取消|已失效|已过期|已停用|不再执行|不再适用|"
    r"否决|已拒绝|已驳回|不予批准|不批准|未通过|未采纳|废除|已废除)"
)
DRAFT_DOC_CUE_RE = re.compile(
    r"(?:尚未批准|未批准|未获批|待审批|待批准|尚待批准|尚未生效|未生效|未定稿|待定稿|"
    r"尚未确认|未确认|待确认|尚未确定|未确定|待定|仅供参考|仅供讨论|仅为提议|仅作提议|"
    r"尚在讨论|讨论中|拟定|征求意见稿|讨论稿|草案|草稿|意见稿|初稿|试行稿|征求意见)"
)
DRAFT_NAME_RE = re.compile(r"(?:讨论稿|征求意见稿|意见稿|草案|草稿|待审|初稿|未批准)")
EXPLICIT_EFFECTIVE_RE = re.compile(
    r"(?:已批准|已获批|正式批准|正式生效|已生效|正式执行|已正式执行|正式发布|已定稿|现行有效|现行规定|现行规则)"
)
EXPLICIT_EFFECTIVE_NEG_RE = re.compile(
    r"(?:尚未|并未|未曾|未|不|非|待)\s*(?:批准|获批|生效|定稿|执行|发布)"
)
LEADING_HEADING_STRIP_RE = re.compile(
    r"^(?:#{1,6}\s+[^\n：:]{1,40}?(?=\s+[\u4e00-\u9fffA-Za-z0-9]|$)\s*)+"
)
EXPIRY_RE = re.compile(
    r"有效(?:期)?(?:至|到|截止|止)?\s*[:：]?\s*(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})"
)
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n；;]+")
_DOC_EXT_RE = re.compile(r"\.(?:md|pdf|docx?|txt|xlsx?|pptx?|csv)$", re.I)


def strip_doc_ext(name: str) -> str:
    return _DOC_EXT_RE.sub("", str(name or "").strip())


def _compact_match(text: str) -> str:
    return re.sub(r"\s+", "", normalize_text(text))


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(str(text or "")) if s.strip()]


def extract_relevant_snippet_scope(
    snippet: str,
    name: str,
    target_cohorts: list[str],
) -> str:
    """多批次混在同一文档时，只抽取目标批次对应的句子（沿用标题或前句批次）。"""
    raw = str(snippet or "").strip()
    if not target_cohorts or not raw:
        return raw
    sentences = _split_sentences(raw)
    if len(sentences) <= 1:
        return raw
    name_cohorts = list(extract_cohorts(strip_doc_ext(name)))
    target_set = set(target_cohorts)
    matched: list[str] = []
    inherited: list[str] = list(name_cohorts)
    any_sentence_has_cohort = False
    for sent in sentences:
        sc = list(extract_cohorts(sent))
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
    if REVOKED_DOC_RE.search(body_for_check):
        has_override = bool(
            EXPLICIT_EFFECTIVE_RE.search(body_for_check)
            and not EXPLICIT_EFFECTIVE_NEG_RE.search(body_for_check)
            and not re.search(r"(?:原|旧).{0,6}(?:现行|正式|已生效)", body_for_check)
        )
        if not has_override or re.search(r"(?:已撤销|已废止|已作废|已取消|已失效|已停用|不再执行|不再适用)", body_for_check):
            return "revoked"

    # 2) 检查有效期过期
    em = EXPIRY_RE.search(scoped)
    if em:
        try:
            exp = _dt.date(int(em.group(1)), int(em.group(2)), int(em.group(3)))
            if exp < _dt.date.today():
                return "revoked"
        except (TypeError, ValueError):
            pass

    # 3) 检查讨论稿/尚未批准/提议/未确认（正文优先于文件名）
    unconfirmed = bool(UNCONFIRMED_CUE_RE.search(body_for_check))
    proposal = bool(PROPOSAL_CUE_RE.search(body_for_check))
    if DRAFT_DOC_CUE_RE.search(body_for_check) or unconfirmed:
        return "draft_or_unconfirmed"
    if proposal and not (
        EXPLICIT_EFFECTIVE_RE.search(body_for_check) and not EXPLICIT_EFFECTIVE_NEG_RE.search(body_for_check)
    ):
        return "draft_or_unconfirmed"

    # 4) 文件名标注讨论稿/草案/草稿/征求意见稿，且正文未明确说明“已批准/已生效/已定稿”
    clean_name = strip_doc_ext(name)
    if clean_name and DRAFT_NAME_RE.search(clean_name):
        if not (
            EXPLICIT_EFFECTIVE_RE.search(body_for_check)
            and not EXPLICIT_EFFECTIVE_NEG_RE.search(body_for_check)
        ):
            return "draft_or_unconfirmed"

    return "valid_current"
