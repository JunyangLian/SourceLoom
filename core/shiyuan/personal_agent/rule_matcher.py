"""Personal Agent（Beta 5.3 修复）纯函数规则抽取、多维身份对齐与保守变更判定。"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Callable

from . import evidence

_HEADING_LINE_RE = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*$")
_LEADING_GLUED_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s+[^\n：:]{1,40}?\s+)+"
)
_PROJ_ENTITY_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?(?:研究|项目|实验|试验|课题|方案))"
)
_COHORT_RE = re.compile(
    r"(第\s*[一二三四五六七八九十\d]+\s*[轮期批组]"
    r"|[一二三四]期"
    r"|(?:对照|实验|干预|观察|测试|初筛|复筛|正式|预实验|主|[甲乙丙丁ABCD])\s*[组队批]"
    r"|预实验|正式实验)"
)

_COMPARISON_PRE_RE = re.compile(
    r"(不超过|小于等于|不高于|不少于|大于等于|不低于|不足|少于|低于|小于|未满|未达"
    r"|至多|最多|大于|高于|超过|至少|上限(?:为|是|:|：)?|下限(?:为|是|:|：)?"
    r"|<=|>=|<|>|=)\s*"
    r"([-+]?\d+(?:\.\d+)?)\s*"
    r"(毫秒|ms|秒|s|分钟|min|小时|h|天|日|周|个月|月|年|万元|元|%|‰|次|个|份|人|例|条)?",
    re.IGNORECASE,
)
_COMPARISON_POST_RE = re.compile(
    r"([-+]?\d+(?:\.\d+)?)\s*"
    r"(毫秒|ms|秒|s|分钟|min|小时|h|天|日|周|个月|月|年|万元|元|%|‰|次|个|份|人|例|条)\s*"
    r"(以内|以上|以下|之前|之后|内)",
    re.IGNORECASE,
)

_ACTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("exclude", re.compile(r"(?:排除|剔除|过滤|去除|删除|移除|舍弃|淘汰|不纳入|不计入)")),
    ("keep", re.compile(r"(?:保留|纳入|采用|计入|录入|通过|有效样本)")),
    ("alert", re.compile(r"(?:告警|报警|预警|提示|标红|标注)")),
    ("cap", re.compile(r"(?:上限|不超过|至多|最多|小于等于|不高于|以内|以下)")),
    ("floor", re.compile(r"(?:下限|不少于|至少|大于等于|不低于|以上)")),
)

_UNIT_FAMILY_MAP = {
    "毫秒": "time",
    "ms": "time",
    "秒": "time",
    "s": "time",
    "分钟": "time",
    "min": "time",
    "小时": "time",
    "h": "time",
    "天": "time",
    "日": "time",
    "周": "time",
    "个月": "time",
    "月": "time",
    "年": "time",
    "元": "money",
    "万元": "money",
    "%": "ratio",
    "‰": "ratio",
    "次": "count",
    "个": "count",
    "份": "count",
    "人": "count",
    "例": "count",
    "条": "count",
}

_GENERIC_METRIC_TAIL = (
    "时间上限",
    "时间下限",
    "时间",
    "时长",
    "期限",
    "周期",
    "上限",
    "下限",
    "阈值",
    "标准",
    "规则",
    "要求",
    "数值",
    "比例",
    "占比",
    "数量",
    "次数",
    "金额",
    "预算",
    "费用",
    "率",
)

_DIRECTION_MAP = {
    "不足": "lt",
    "少于": "lt",
    "低于": "lt",
    "小于": "lt",
    "未满": "lt",
    "未达": "lt",
    "<": "lt",
    "不超过": "le",
    "小于等于": "le",
    "不高于": "le",
    "至多": "le",
    "最多": "le",
    "上限": "le",
    "以内": "le",
    "以下": "le",
    "内": "le",
    "<=": "le",
    "大于": "gt",
    "高于": "gt",
    "超过": "gt",
    ">": "gt",
    "不少于": "ge",
    "至少": "ge",
    "不低于": "ge",
    "大于等于": "ge",
    "下限": "ge",
    "以上": "ge",
    ">=": "ge",
    "=": "eq",
}

_REASON_EXPLANATIONS = {
    "no_matching_rule": "新版原件中未再找到与原摘记对应指标/口径相符的同一条规则，请打开新版核对。",
    "ambiguous_rule_candidates": "新版原件同一条件下出现多条候选数值规则，系统无法自动二选一。",
    "direction_changed": "新版原件中规则的比较方向或边界条件发生变化，需由用户核实确认。",
    "cohort_mismatch": "新版原件中的适用轮次或分组限定（如对照组/实验组）与原摘记不一致，未自动改写。",
    "unit_missing_or_incompatible": "新版原件规则缺少单位或单位量纲与原摘记不兼容，已转为待复核。",
    "incomplete_scan": "文档分片过多尚未完整扫描，保守维持原摘记并等待人工复核。",
    "unparseable_tracked_rule": "原摘记规则结构不完整，无法安全匹配新版变动。",
    "action_reversed": "新版原件中同一规则的处理动作发生反转（如“排除”改为“不再排除”）。旧结论已退出当前事实，相反的新引用不会挂到原结论下，请人工核实。",
    "metric_scope_changed": "新版原件中规则的指标范围发生改变（如“作答时间”改为“首题作答时间”）。系统保留原摘记与历史版本，暂缓自动更新，请人工核实。",
    "object_changed": "新版原件中规则的适用对象发生改变（如“样本”改为“受试者”）。系统保留原摘记，暂缓自动更新，请人工核实。",
}


@dataclass(frozen=True)
class ParsedRule:
    raw_text: str
    rule_text: str
    heading_context: str
    chunk_id: str
    chunk_ordinal: int
    page: int | None
    sheet: str | None
    span_start: int
    span_end: int
    norm_chunk_text: str
    project_entity: str
    cohort_qualifiers: tuple[str, ...]
    metric_core: str
    metric_qualifier: str
    operator_raw: str
    direction: str
    value_text: str
    unit: str
    unit_family: str
    action_group: str
    rule_signature: str
    char_start_global: int | None = None
    char_end_global: int | None = None
    applies_to: str = ""
    action_negated: bool = False


@dataclass(frozen=True)
class RuleMatchResult:
    outcome: str  # unchanged | unique_update | no_match | ambiguous | insufficient_evidence
    reason: str
    explanation: str
    matched: ParsedRule | None
    candidates: list[dict[str, Any]]


def explain_reason(reason: str | None) -> str:
    return _REASON_EXPLANATIONS.get(str(reason or ""), "原件规则发生变化或证据不足，请打开新版核实。")


def strip_leading_heading(text: str) -> str:
    raw = " ".join((text or "").split()).strip()
    if raw.startswith("#"):
        cleaned = _LEADING_GLUED_HEADING_RE.sub("", raw).strip()
        if cleaned:
            return cleaned
    return raw


def _normalize_cohort(raw: str) -> str:
    compact = re.sub(r"\s+", "", raw or "")
    digit_map = {"1": "一", "2": "二", "3": "三", "4": "四", "5": "五", "6": "六", "7": "七", "8": "八", "9": "九"}
    for d, zh in digit_map.items():
        compact = compact.replace(d, zh)
    return compact


def _extract_cohorts(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for m in _COHORT_RE.finditer(text or ""):
        norm = _normalize_cohort(m.group(0))
        if norm and norm not in found:
            found.append(norm)
    return tuple(found)


def _extract_project(text: str, heading_context: str = "", doc_name: str = "", scope_topic: str = "") -> str:
    lead_strip_re = re.compile(r"^(?:用户)?(?:已)?(?:确认|同意|决定|采用|记录|关于|针对|对于|按照|根据|核对|沿用)+")
    for probe in (text, heading_context, scope_topic, doc_name):
        cleaned_probe = lead_strip_re.sub("", (probe or "").strip())
        m = _PROJ_ENTITY_RE.search(cleaned_probe)
        if m:
            ent = lead_strip_re.sub("", m.group(1)).strip()
            for tail in ("规则", "标准", "规范", "问卷"):
                ent = ent.removesuffix(tail)
            if len(ent) >= 2:
                return ent
    if scope_topic:
        return scope_topic.strip()
    return ""


def _extract_metric(prefix_text: str) -> tuple[str, str]:
    cleaned = strip_leading_heading(prefix_text)
    cleaned = _COHORT_RE.sub(" ", cleaned)
    # 剥离项目名 + “规则：/规范：”前缀，尽量聚焦指标本身
    cleaned = re.sub(r"^.*?(?:规则|规范|标准)?\s*[：:]\s*", "", cleaned)
    # 剥离位于指标之前的主句动作动词（如“排除作答时间”“不排除作答时间”），避免把动词计入指标
    leading_verb = re.match(
        r"^(?:不再|无需|无须|取消|不|非)?(?:不纳入|不计入|有效样本|排除|剔除|过滤|去除|删除|移除|舍弃|淘汰|保留|纳入|采用|计入|录入|通过|告警|报警|预警|提示|标红|标注)",
        cleaned,
    )
    if leading_verb and len(cleaned) - leading_verb.end() >= 2:
        cleaned = cleaned[leading_verb.end():]
    cleaned = re.sub(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}?(?:研究|项目|实验|试验|课题)(?:的|中|里)?", " ", cleaned)
    clauses = re.split(r"[，,、\s]+", cleaned.strip())
    tail = "".join(clauses[-2:]) if len(clauses) >= 2 else (clauses[0] if clauses else "")
    tail = tail.strip("的中的里对将把 ")
    if len(tail) > 16:
        tail = tail[-16:]
    if tail in {"用户已确认采用", "已确认采用", "确认采用", "采用", "确认", "使用", "执行", "按照", "按"}:
        return "", ""
    metric_core = tail
    qualifier = metric_core
    for g in _GENERIC_METRIC_TAIL:
        if qualifier.endswith(g) and len(qualifier) > len(g):
            qualifier = qualifier[: -len(g)]
            break
    if qualifier in set(_GENERIC_METRIC_TAIL):
        qualifier = ""
    return metric_core, qualifier


_ACTION_VERB_RE = re.compile(
    r"(不纳入|不计入|有效样本|排除|剔除|过滤|去除|删除|移除|舍弃|淘汰|保留|纳入|采用|计入|录入|通过"
    r"|告警|报警|预警|提示|标红|标注|上限|不超过|至多|最多|小于等于|不高于|以内|以下|下限|不少于|至少|大于等于|不低于|以上)"
)
# 否定词必须紧邻动作动词（中间只允许“再/予以/设”等助词），才算对该动作的否定
_NEGATION_BEFORE_VERB_RE = re.compile(
    r"(?<!除非)(?:不再|无需|无须|取消|停止|不予|不得|不应|不可|不能|禁止|并非|并不|不算|不属于|不是|不|非)"
    r"(?:再|必|须|需|予|予以|做|进行|设|加以|用)?$"
)
_OBJECT_MODIFIER_TAIL_RE = re.compile(
    r"(?:不再|无需|无须|取消|停止|不予|不得|不应|不可|不能|不算|不属于|不是|并非|并不|不|均|都|应|须|需|必须|全部|所有|一律|予以|加以|进行|做|并|且|则|即|也)+$"
)
_OBJECT_CJK_RE = re.compile(r"[\u4e00-\u9fff]{1,8}")


# “采用”描述的是对规则的态度（如“采用不足 30 秒排除标准”），不是规则本身的处理动作
_META_ACTION_VERBS = frozenset({"采用"})


def _locate_action_verb(text: str, *, cmp_start: int | None, cmp_end: int | None) -> tuple[int, int] | None:
    """取比较子句之外最靠前的动作动词（主句动词优先，如“剔除 X”/“X 排除”）；跳过“采用/按照”类元动词。"""
    verbs = [
        (m.start(), m.end())
        for m in _ACTION_VERB_RE.finditer(text or "")
        if m.group(0) not in _META_ACTION_VERBS
    ]
    if cmp_start is not None and cmp_end is not None:
        verbs = [(s, e) for s, e in verbs if e <= cmp_start or s >= cmp_end]
    return verbs[0] if verbs else None


def _extract_action(
    text: str,
    operator_raw: str,
    *,
    cmp_start: int | None = None,
    cmp_end: int | None = None,
) -> tuple[str, bool, tuple[int, int] | None]:
    """返回 (动作组, 是否被否定, 动词位置)。识别紧邻动词的否定及其作用范围。"""
    chosen = _locate_action_verb(text, cmp_start=cmp_start, cmp_end=cmp_end)
    if chosen is None:
        op_key = re.sub(r"[为是:：]", "", operator_raw or "").strip()
        if op_key in {"上限", "不超过", "至多", "最多", "小于等于", "不高于", "以内", "以下"}:
            return "cap", False, None
        if op_key in {"下限", "不少于", "至少", "大于等于", "不低于", "以上"}:
            return "floor", False, None
        return "rule", False, None
    verb_text = text[chosen[0]:chosen[1]]
    group = "rule"
    for grp, pat in _ACTION_RULES:
        if pat.search(verb_text):
            group = grp
            break
    negated = bool(_NEGATION_BEFORE_VERB_RE.search(text[:chosen[0]] or ""))
    if negated:
        if group == "exclude":
            return "keep", True, chosen
        if group == "keep":
            return "exclude", True, chosen
        return "rule", True, chosen
    return group, False, chosen


def _extract_applies_to(text: str, *, cmp_end: int | None, verb_span: tuple[int, int] | None) -> str:
    """提取动作的适用对象（比较子句与动作动词之间的名词，如“样本”）。"""
    if cmp_end is None or cmp_end >= len(text):
        return ""
    seg = text[cmp_end:verb_span[0]] if verb_span is not None and verb_span[0] >= cmp_end else text[cmp_end:]
    seg = re.split(r"[，,、。；;]", seg)[0].strip()
    seg = re.sub(r"^(?:的|之)+", "", seg).strip()
    seg = _OBJECT_MODIFIER_TAIL_RE.sub("", seg).strip()
    if seg and _OBJECT_CJK_RE.fullmatch(seg):
        return seg
    return ""


def _compute_signature(
    *,
    project_entity: str,
    cohorts: tuple[str, ...],
    metric_core: str,
    metric_qualifier: str,
    direction: str,
    unit_family: str,
    action_group: str,
) -> str:
    raw = "|".join([
        project_entity or "",
        ",".join(cohorts),
        metric_qualifier or metric_core or "",
        direction,
        unit_family,
        action_group,
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def parse_rule_clause(
    text: str,
    *,
    heading_context: str = "",
    doc_name: str = "",
    scope_topic: str = "",
    chunk_id: str = "",
    chunk_ordinal: int = 0,
    page: int | None = None,
    sheet: str | None = None,
    span_start: int = 0,
    span_end: int = 0,
    norm_chunk_text: str = "",
    char_start_global: int | None = None,
    char_end_global: int | None = None,
    allow_empty_metric: bool = False,
) -> ParsedRule | None:
    raw_clean = " ".join((text or "").split()).strip()
    if not raw_clean:
        return None
    rule_clean = strip_leading_heading(raw_clean).strip("。；;，, ")
    if len(rule_clean) < 4:
        return None

    # 先遮蔽轮次/组别/结构编号，避免把“第1轮”“第2页”识别为规则阈值
    masked = _COHORT_RE.sub(lambda m: " " * len(m.group(0)), rule_clean)
    masked = re.sub(r"第\s*\d+\s*[页条章节款版次轮批]", lambda m: " " * len(m.group(0)), masked)

    m_pre = _COMPARISON_PRE_RE.search(masked)
    m_post = _COMPARISON_POST_RE.search(masked)
    if m_pre is not None:
        op_raw = re.sub(r"[为是:：]", "", m_pre.group(1)).strip()
        val_txt = m_pre.group(2).strip()
        unit = (m_pre.group(3) or "").strip()
        cmp_start = m_pre.start()
        cmp_end = m_pre.end()
    elif m_post is not None:
        val_txt = m_post.group(1).strip()
        unit = (m_post.group(2) or "").strip()
        op_raw = m_post.group(3).strip()
        cmp_start = m_post.start()
        cmp_end = m_post.end()
    else:
        return None

    direction = _DIRECTION_MAP.get(op_raw.lower(), "")
    if not direction:
        return None
    unit_family = _UNIT_FAMILY_MAP.get(unit.lower() if unit.isascii() else unit, "")
    metric_core, metric_qualifier = _extract_metric(rule_clean[:cmp_start])
    cohorts = _extract_cohorts(f"{rule_clean} {heading_context}")
    project_entity = _extract_project(rule_clean, heading_context=heading_context, doc_name=doc_name, scope_topic=scope_topic)
    action_group, action_negated, verb_span = _extract_action(rule_clean, op_raw, cmp_start=cmp_start, cmp_end=cmp_end)
    applies_to = _extract_applies_to(rule_clean, cmp_end=cmp_end, verb_span=verb_span)
    if not metric_core and not metric_qualifier:
        if not (allow_empty_metric and (project_entity or scope_topic) and unit_family and action_group != "rule"):
            return None
    sig = _compute_signature(
        project_entity=project_entity,
        cohorts=cohorts,
        metric_core=metric_core,
        metric_qualifier=metric_qualifier,
        direction=direction,
        unit_family=unit_family or unit,
        action_group=action_group,
    )

    return ParsedRule(
        raw_text=raw_clean,
        rule_text=rule_clean,
        heading_context=heading_context,
        chunk_id=chunk_id,
        chunk_ordinal=chunk_ordinal,
        page=page,
        sheet=sheet,
        span_start=span_start,
        span_end=span_end,
        norm_chunk_text=norm_chunk_text,
        project_entity=project_entity,
        cohort_qualifiers=cohorts,
        metric_core=metric_core,
        metric_qualifier=metric_qualifier,
        operator_raw=op_raw,
        direction=direction,
        value_text=val_txt,
        unit=unit,
        unit_family=unit_family,
        action_group=action_group,
        rule_signature=sig,
        char_start_global=char_start_global,
        char_end_global=char_end_global,
        applies_to=applies_to,
        action_negated=action_negated,
    )


def resolve_heading_context_for_ref(
    chunks: list[dict[str, Any]],
    *,
    chunk_id: str,
    span_start: int = 0,
    rule_text: str = "",
) -> str:
    """跨分片还原某个引用 span 在创建时所属的层级标题路径。"""
    ordered = sorted(chunks, key=lambda c: int(c.get("ordinal") or 0))
    running_headings: list[str] = []
    rule_norm = strip_leading_heading(rule_text or "").strip("。；;，, ")

    for ch in ordered:
        raw_chunk = str(ch.get("text") or "")
        is_target = str(ch.get("chunk_id") or "") == str(chunk_id or "")
        norm_chunk = evidence.normalize_ws_v1(raw_chunk) if is_target else ""
        cursor = 0
        span_fallback: str | None = None
        for line in raw_chunk.splitlines():
            sline = line.strip()
            if not sline:
                continue
            hm = _HEADING_LINE_RE.match(sline)
            if hm:
                level = len(hm.group(1))
                htext = hm.group(2).strip()
                while len(running_headings) >= level:
                    running_headings.pop()
                running_headings.append(htext)
                continue
            if is_target:
                sline_norm = " ".join(sline.split())
                pos = norm_chunk.find(sline_norm, cursor)
                if pos < 0:
                    pos = norm_chunk.find(strip_leading_heading(sline_norm), cursor)
                if pos >= 0:
                    line_end = pos + len(sline_norm)
                    cursor = line_end
                    if rule_norm and rule_norm in sline_norm:
                        return " > ".join(running_headings)
                    if span_fallback is None and ((span_start > 0 and pos <= span_start < line_end) or pos >= span_start):
                        span_fallback = " > ".join(running_headings)
        if is_target:
            return span_fallback if span_fallback is not None else " > ".join(running_headings)
    return " > ".join(running_headings)


def reconstruct_tracked_rule(
    memory_content: str,
    *,
    old_chunks: list[dict[str, Any]] | None = None,
    old_ref: dict[str, Any] | None = None,
    doc_name: str = "",
    scope_topic: str = "",
    excerpt: str = "",
    heading_context: str = "",
    allow_paraphrase: bool = False,
) -> ParsedRule | None:
    """结合当前记忆正文、旧版引用所在上下文与摘录还原待追踪规则。"""
    parsed_mem = parse_rule_clause(
        memory_content,
        heading_context=heading_context,
        doc_name=doc_name,
        scope_topic=scope_topic,
        allow_empty_metric=allow_paraphrase,
    )
    if not old_chunks:
        return parsed_mem

    old_rules, _ = extract_rules_from_chunks(old_chunks, doc_name=doc_name, is_injection_fn=None)
    if not old_rules:
        return parsed_mem

    ref_chunk_id = str((old_ref or {}).get("chunk_id") or "")
    ref_start = int((old_ref or {}).get("start") or 0)
    ref_end = int((old_ref or {}).get("end") or 0)

    best_old: ParsedRule | None = None
    best_score = -1
    mem_norm = strip_leading_heading(memory_content)
    for r in old_rules:
        sc = 0
        if r.rule_text == mem_norm or mem_norm in r.rule_text or r.rule_text in mem_norm:
            sc += 20
        if parsed_mem is not None:
            if r.value_text == parsed_mem.value_text and r.unit == parsed_mem.unit and r.direction == parsed_mem.direction:
                sc += 10
            if parsed_mem.metric_qualifier and r.metric_qualifier == parsed_mem.metric_qualifier:
                sc += 8
            if not parsed_mem.project_entity or not r.project_entity or parsed_mem.project_entity == r.project_entity:
                sc += 2
            elif parsed_mem.project_entity != r.project_entity:
                sc -= 10
        if ref_chunk_id and r.chunk_id == ref_chunk_id:
            sc += 4
            if ref_end > ref_start and not (r.span_end <= ref_start or r.span_start >= ref_end):
                sc += 6
        elif excerpt and excerpt in r.rule_text:
            sc += 4
        if sc > best_score:
            best_score = sc
            best_old = r

    if parsed_mem is None:
        return best_old if best_score >= 4 else None
    if best_old is None or best_score < 6:
        return parsed_mem

    # 若原记忆未写全标题中的轮次/分组限定或指标词，从命中的旧版原件上下文补全
    merged_cohorts = parsed_mem.cohort_qualifiers or best_old.cohort_qualifiers
    merged_metric_core = parsed_mem.metric_core or best_old.metric_core
    merged_metric_qual = parsed_mem.metric_qualifier or best_old.metric_qualifier
    merged_proj = parsed_mem.project_entity or best_old.project_entity
    merged_action = best_old.action_group if parsed_mem.action_group == "rule" else parsed_mem.action_group
    merged_sig = _compute_signature(
        project_entity=merged_proj,
        cohorts=merged_cohorts,
        metric_core=merged_metric_core,
        metric_qualifier=merged_metric_qual,
        direction=parsed_mem.direction,
        unit_family=parsed_mem.unit_family or parsed_mem.unit,
        action_group=merged_action,
    )
    return ParsedRule(
        raw_text=parsed_mem.raw_text,
        rule_text=parsed_mem.rule_text,
        heading_context=best_old.heading_context or heading_context,
        chunk_id=parsed_mem.chunk_id or best_old.chunk_id,
        chunk_ordinal=parsed_mem.chunk_ordinal,
        page=parsed_mem.page if parsed_mem.page is not None else best_old.page,
        sheet=parsed_mem.sheet if parsed_mem.sheet is not None else best_old.sheet,
        span_start=parsed_mem.span_start,
        span_end=parsed_mem.span_end,
        norm_chunk_text=parsed_mem.norm_chunk_text,
        project_entity=merged_proj,
        cohort_qualifiers=merged_cohorts,
        metric_core=merged_metric_core,
        metric_qualifier=merged_metric_qual,
        operator_raw=parsed_mem.operator_raw,
        direction=parsed_mem.direction,
        value_text=parsed_mem.value_text,
        unit=parsed_mem.unit,
        unit_family=parsed_mem.unit_family,
        action_group=merged_action,
        rule_signature=merged_sig,
        applies_to=parsed_mem.applies_to or best_old.applies_to,
        action_negated=parsed_mem.action_negated or (merged_action != parsed_mem.action_group and best_old.action_negated),
    )


def _locate_clause_span(norm_chunk: str, clause_norm: str, min_cursor: int) -> tuple[int, int] | None:
    if not norm_chunk or not clause_norm:
        return None
    idx = norm_chunk.find(clause_norm, min_cursor)
    if idx < 0:
        idx = norm_chunk.find(clause_norm)
    if idx < 0:
        return None
    return idx, idx + len(clause_norm)


def _chunks_overlap(prev_rule: ParsedRule, cur_rule: ParsedRule) -> bool:
    if prev_rule.chunk_id == cur_rule.chunk_id:
        return False
    if abs(cur_rule.chunk_ordinal - prev_rule.chunk_ordinal) > 1:
        return False
    if (
        prev_rule.char_start_global is not None
        and prev_rule.char_end_global is not None
        and cur_rule.char_start_global is not None
        and cur_rule.char_end_global is not None
    ):
        # 仅当两分片的全局字符范围真实重叠时才视作分片重叠边界重复
        if cur_rule.char_start_global < prev_rule.char_end_global:
            return True
    prev_tail = prev_rule.norm_chunk_text[-140:]
    cur_head = cur_rule.norm_chunk_text[:140]
    if cur_rule.rule_text in prev_tail and cur_rule.rule_text in cur_head:
        return True
    return False


def extract_rules_from_chunks(
    chunks: list[dict[str, Any]],
    *,
    doc_name: str = "",
    is_injection_fn: Callable[[str], bool] | None = None,
    max_chunks: int = 500,
) -> tuple[list[ParsedRule], bool]:
    """按 ordinal 遍历当前已确认版本的全部文本分片，抽取规则并定位精确 span。"""
    ordered = sorted(chunks, key=lambda c: int(c.get("ordinal") or 0))
    scan_complete = len(ordered) <= max_chunks
    slice_chunks = ordered[:max_chunks]

    rules: list[ParsedRule] = []
    running_headings: list[str] = []
    running_entity: str = ""

    for ch in slice_chunks:
        raw_chunk = str(ch.get("text") or "")
        if not raw_chunk.strip():
            continue
        if is_injection_fn is not None and is_injection_fn(raw_chunk):
            continue
        norm_chunk = evidence.normalize_ws_v1(raw_chunk)
        cursor = 0

        for line in raw_chunk.splitlines():
            sline = line.strip()
            if not sline:
                continue
            hm = _HEADING_LINE_RE.match(sline)
            if hm:
                level = len(hm.group(1))
                htext = hm.group(2).strip()
                while len(running_headings) >= level:
                    running_headings.pop()
                running_headings.append(htext)
                ent = _extract_project(htext, doc_name=doc_name)
                if ent:
                    running_entity = ent
                continue

            for sub in re.split(r"[。；;]+", sline):
                sub_clean = " ".join(sub.split()).strip("。；; ")
                if len(sub_clean) < 4:
                    continue
                if is_injection_fn is not None and is_injection_fn(sub_clean):
                    continue
                span = _locate_clause_span(norm_chunk, sub_clean, cursor)
                if span is None:
                    span = _locate_clause_span(norm_chunk, strip_leading_heading(sub_clean), cursor)
                if span is None:
                    continue
                span_start, span_end = span
                cursor = span_end

                h_ctx = " > ".join(running_headings) if running_headings else running_entity
                parsed = parse_rule_clause(
                    sub_clean,
                    heading_context=h_ctx,
                    doc_name=doc_name,
                    scope_topic=running_entity,
                    chunk_id=str(ch["chunk_id"]),
                    chunk_ordinal=int(ch.get("ordinal") or 0),
                    page=ch.get("page"),
                    sheet=ch.get("sheet"),
                    span_start=span_start,
                    span_end=span_end,
                    norm_chunk_text=norm_chunk,
                    char_start_global=ch.get("char_start"),
                    char_end_global=ch.get("char_end"),
                )
                if parsed is None:
                    continue

                if parsed.project_entity:
                    running_entity = parsed.project_entity

                # 只对相邻重叠分片的完全同出处同文重复去重；同分片或不同处多条（哪怕同值/不同值）绝不错误合并
                is_overlap_dup = any(
                    prev.rule_text == parsed.rule_text
                    and prev.value_text == parsed.value_text
                    and prev.unit == parsed.unit
                    and _chunks_overlap(prev, parsed)
                    for prev in rules
                )
                if not is_overlap_dup:
                    rules.append(parsed)

    return rules, scan_complete


def _norm_metric_token(raw: str) -> str:
    return re.sub(r"[\s的之与和及、，,。；;：:（）()]+", "", raw or "")


def _metric_compatible(tracked: ParsedRule, cand: ParsedRule) -> bool:
    """指标相同只接受归一化后的完全一致；子串包含或共享两个字（“作答”⊂“首题作答”）视为范围改变。"""
    tq = _norm_metric_token(tracked.metric_qualifier)
    cq = _norm_metric_token(cand.metric_qualifier)
    if tq and cq:
        return tq == cq
    if not tracked.metric_core and not tq:
        # 仅限转述类受保护决定（old chunk 已被新版本索引覆盖时允许按项目+动作+方向+量纲对齐）
        return bool(tracked.project_entity and tracked.action_group != "rule")
    if tq or cq:
        # 一方有明确修饰词（如“作答”）而另一方完全空缺，拒绝模糊匹配
        return False
    return _norm_metric_token(tracked.metric_core) == _norm_metric_token(cand.metric_core)


_ACTION_FLIP_PAIR = frozenset({"exclude", "keep"})


def _failure_reasons(tracked: ParsedRule, cand: ParsedRule) -> list[str]:
    """逐维度列出候选与追踪规则的差异；空列表表示可对齐同一规则。"""
    reasons: list[str] = []
    if tracked.project_entity and cand.project_entity and tracked.project_entity != cand.project_entity:
        reasons.append("project_mismatch")
    if tracked.cohort_qualifiers or cand.cohort_qualifiers:
        if set(tracked.cohort_qualifiers) != set(cand.cohort_qualifiers):
            reasons.append("cohort_mismatch")
    if not _metric_compatible(tracked, cand):
        reasons.append("metric_scope_changed")
    if tracked.action_group != cand.action_group and not ({"rule"} & {tracked.action_group, cand.action_group}):
        if {tracked.action_group, cand.action_group} == _ACTION_FLIP_PAIR:
            reasons.append("action_reversed")
        else:
            reasons.append("action_mismatch")
    if tracked.applies_to and cand.applies_to and tracked.applies_to != cand.applies_to:
        reasons.append("object_changed")
    if not cand.unit or not cand.unit_family or cand.unit_family != tracked.unit_family:
        reasons.append("unit_missing_or_incompatible")
    if tracked.direction != cand.direction:
        reasons.append("direction_changed")
    return reasons


def _compatible_reason(tracked: ParsedRule, cand: ParsedRule) -> str | None:
    reasons = _failure_reasons(tracked, cand)
    return reasons[0] if reasons else None


def _summarize_cand(cand: ParsedRule) -> dict[str, Any]:
    return {
        "rule_text": cand.rule_text,
        "chunk_id": cand.chunk_id,
        "chunk_ordinal": cand.chunk_ordinal,
        "span_start": cand.span_start,
        "span_end": cand.span_end,
        "value_text": cand.value_text,
        "unit": cand.unit,
    }


def match_tracked_rule(
    tracked: ParsedRule | None,
    candidates: list[ParsedRule],
    *,
    scan_complete: bool = True,
) -> RuleMatchResult:
    """按项目、轮次/分组、指标修饰、动作语义、单位量纲与比较方向保守对齐唯一规则。"""
    if not scan_complete:
        reason = "incomplete_scan"
        return RuleMatchResult("insufficient_evidence", reason, explain_reason(reason), None, [])
    if tracked is None or not tracked.unit or not tracked.unit_family:
        reason = "unparseable_tracked_rule"
        return RuleMatchResult("insufficient_evidence", reason, explain_reason(reason), None, [])

    compatible: list[ParsedRule] = []
    failures: list[tuple[ParsedRule, list[str]]] = []

    for cand in candidates:
        bad = _failure_reasons(tracked, cand)
        if not bad:
            compatible.append(cand)
        else:
            failures.append((cand, bad))

    if len(compatible) == 0:
        # 同一项目内，仅当候选只在一个维度上偏离时才报告具体原因（动作反转 / 指标范围 / 对象 / 组别 / 方向 / 单位）；
        # 多个维度同时偏离或仅剩其他项目规则时，保守报告 no_matching_rule
        same_project = [
            (cand, bad) for cand, bad in failures if "project_mismatch" not in bad
        ]
        if same_project:
            best_cand, best_bad = min(same_project, key=lambda item: (len(item[1]), item[0].chunk_ordinal, item[0].span_start))
            if len(best_bad) == 1:
                reason = best_bad[0]
                explanation = explain_reason(reason)
                if reason == "action_reversed" and best_cand.value_text != tracked.value_text:
                    explanation = (
                        f"{explanation}新版同时把数值由 {tracked.value_text}{tracked.unit} 改为 "
                        f"{best_cand.value_text}{best_cand.unit}，请一并核实。"
                    )
                return RuleMatchResult(
                    "insufficient_evidence",
                    reason,
                    explanation,
                    None,
                    [_summarize_cand(c) for c, _ in same_project[:6]],
                )
        return RuleMatchResult(
            "no_match",
            "no_matching_rule",
            explain_reason("no_matching_rule"),
            None,
            [],
        )

    if len(compatible) > 1:
        distinct_vals = {(c.value_text, c.unit, c.direction, c.rule_text) for c in compatible}
        if len(distinct_vals) > 1:
            return RuleMatchResult(
                "ambiguous",
                "ambiguous_rule_candidates",
                explain_reason("ambiguous_rule_candidates"),
                None,
                [_summarize_cand(c) for c in compatible[:6]],
            )

    chosen = compatible[0]
    # unchanged 除数值口径外，还必须确认动作、适用对象与轮次/分组限定完全一致
    same_identity = (
        chosen.action_group == tracked.action_group
        and (not tracked.applies_to or not chosen.applies_to or chosen.applies_to == tracked.applies_to)
        and set(chosen.cohort_qualifiers) == set(tracked.cohort_qualifiers)
    )
    if (
        same_identity
        and chosen.value_text == tracked.value_text
        and chosen.unit == tracked.unit
        and chosen.operator_raw == tracked.operator_raw
    ):
        return RuleMatchResult(
            "unchanged",
            "rule_unchanged",
            "新版原件与原摘记规则数值与口径一致。",
            chosen,
            [_summarize_cand(chosen)],
        )

    return RuleMatchResult(
        "unique_update",
        "unique_rule_matched",
        f"匹配到同一规则更新（{tracked.value_text}{tracked.unit} → {chosen.value_text}{chosen.unit}）。",
        chosen,
        [_summarize_cand(chosen)],
    )
