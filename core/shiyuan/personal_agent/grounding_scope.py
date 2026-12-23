"""Personal Agent 主问题相关性、多批次适用范围与历史决定冲突判定（v0.13 拆分自 grounding.py）。"""
from __future__ import annotations

import re
from typing import Any

from . import semantics, verification
from .grounding_claims import (
    _DECISION_CLAIM_RE,
    _REFUSAL_CUE_RE,
    _UNIT_WORDS,
    _cjk_words,
    _extract_order_pair,
    _is_question,
    _mem_neg_dropped,
    _requires_support,
    _split_sentences,
)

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
# _REFUSAL_CUE_RE defined in grounding_claims.py (imported above)
_PAIRED_ATTR_RE = re.compile(
    r"(?P<l1>[\u4e00-\u9fff]{1,4}?)(?P<suf>日期|时间|成本|费用|价格|金额|天数|周期)"
    r"(?:和|与|及|、|以及)(?P<l2>[\u4e00-\u9fff]{1,4}?)(?P=suf)"
)


def _compact_match(text: str) -> str:
    return re.sub(r"\s+", "", verification.normalize(str(text or "")))


def _question_cohorts(message: str) -> list[str]:
    return list(dict.fromkeys(semantics.extract_cohorts(message or "")))


def _evidence_cohorts(evidence_pool: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for item in evidence_pool or []:
        text = f"{item.get('name') or ''} {item.get('snippet') or ''}"
        for c in semantics.extract_cohorts(text):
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

_SCOPE_TRIGGER_PREFIX_RE = semantics.SCOPE_TRIGGER_PREFIX_RE
_SCOPE_PROJECT_RE = semantics.SCOPE_PROJECT_RE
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
_REVOKED_DOC_RE = semantics.REVOKED_DOC_RE
_DRAFT_DOC_CUE_RE = semantics.DRAFT_DOC_CUE_RE
_DRAFT_NAME_RE = semantics.DRAFT_NAME_RE
_EXPLICIT_EFFECTIVE_RE = semantics.EXPLICIT_EFFECTIVE_RE
_EXPLICIT_EFFECTIVE_NEG_RE = semantics.EXPLICIT_EFFECTIVE_NEG_RE
_LEADING_HEADING_STRIP_RE = semantics.LEADING_HEADING_STRIP_RE
_extract_scope_project = semantics.extract_scope_project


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


_strip_doc_ext = semantics.strip_doc_ext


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
    item_cohorts = list(dict.fromkeys(semantics.extract_cohorts(combined)))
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


extract_relevant_snippet_scope = semantics.extract_relevant_snippet_scope
classify_rule_document_status = semantics.classify_rule_document_status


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
    nums_a = verification.quantities(ca) or verification.numbers(ca)
    nums_b = verification.quantities(cb) or verification.numbers(cb)
    if nums_a and nums_b and nums_a != nums_b:
        return True
    return na not in nb and nb not in na
