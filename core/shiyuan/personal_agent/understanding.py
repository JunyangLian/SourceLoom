"""用户提问后的本地理解辅助（v0.11.1）：意图判断、关键词检索与有依据的跨资料关联。

纯确定性函数，不联网、不调用模型；关联块只引用本轮已核实的证据与已召回记忆。
"""
from __future__ import annotations

import re
from typing import Any

from .. import query as query_tools

_DIRECT_LOOKUP_RE = re.compile(
    r"(?:在哪|在哪里|在哪儿|哪儿|位置|路径|第几页|第几行|原文|出自|找一下|找一找|查一下|查一查|帮我找|找出|列出来)"
)
_COMPLEX_RE = re.compile(
    r"(?:定稿|够不够|判断|结论|支持|值得注意|注意什么|注意哪些|风险|缺什么|还缺|遗漏|盲区|矛盾|冲突|"
    r"评审|审阅|全面|完整|进展|汇报|准备|下一步|怎么改|是否继续|能不能继续|能否继续|能定稿|"
    r"变化|前后|影响|为什么|建议|评价|是否值得|还有什么)"
)
_COMPREHENSIVE_RE = re.compile(r"(?:全面|完整|所有|逐条|系统|全部|详细)")
_METHOD_INTENT_RE = re.compile(
    r"(?:结论|支持|关系|判断|够不够|足够|能否|是否可以|注意|影响|设计|方案|方法|最高|最低|峰值|比较|边界|限制)"
)
_SUPPRESS_EXT_RE = re.compile(
    r"(?:别扩展|不要扩展|不用扩展|不需要扩展|无需扩展|只比较|仅比较|只讨论|只谈|仅限于|"
    r"只给原文|只要原文|仅给原文|只列原文|仅列原文)"
)
_REPORT_INTENT_RE = re.compile(r"(?:汇报|整理|复盘|总结|输出|建议|定稿|进展)")
_UNCONFIRMED_SNIP_RE = re.compile(
    r"(?:尚未确认|未确认|待确认|尚未确定|未确定|待定|尚未纳入|未纳入|尚未决定|还没确认|未明确|尚未明确|待核对|待核实)"
)
_DESIGN_RE = re.compile(
    r"(?:分两[组个]|两个(?:水平|组|点|端点)|高[、,，和与及]?低|两[个]?水平|两组|双组|两个条件|两种条件)"
)
_LIMIT_RE = re.compile(
    r"(?:只能.{0,12}(?:比较|判断|说明|代表|覆盖|区分)|仅能.{0,12}(?:比较|判断|说明|代表)|"
    r"无法.{0,10}(?:判断|确定|说明|代表|比较)|不足以.{0,10}(?:判断|说明)|"
    r"需要额外(?:观测|测量|数据|样本|组)|中间水平|中间值|峰值|倒U|曲线|非线性)"
)
_ROUND_PHRASE_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{1,8}第\s*[一二三四五六七八九十\d]+\s*[轮期版批组次层]")
_ROUND_PHRASE_PARTS_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{1,8})第\s*([一二三四五六七八九十\d]+)\s*([轮期版批组次层])"
)
_ACTION_VERB_RE = re.compile(
    r"(?:^|\s)(?:先|再|然后|并且|同时|需要|应该|请|要|能|可以|打算|准备)?"
    r"(?:核对|检查|确认|定稿|决定|判断|安排|考虑|整理|研究|分析|讨论|了解|准备|完成|处理|解决|找|查找|写|做|查|看)(?:一下)?"
)
_GENERIC_TERMS = set(query_tools.STOP_TERMS) | {
    "这个", "那个", "这些", "那些", "这里", "那里", "什么", "哪些", "怎么", "如何", "为什么",
    "还有", "值得", "注意", "结论", "设计", "问题", "方面", "内容", "情况", "关系", "支持",
    "判断", "方式", "平时", "整理", "汇报", "刚才", "那个", "规则", "标准", "依据", "原文",
    "资料", "文件", "可以", "需要", "应该", "是否", "能否", "能够", "足够", "最高", "最低",
    "最大", "最小", "两个", "两", "组", "个", "时", "先", "再", "对", "中", "里", "内",
    "上", "下", "了", "的", "和", "与", "及", "或", "能",
    "准备", "注意", "留意", "打算", "计划", "准备", "一下", "看看", "了解", "知道",
}
_GENERIC_BIGRAMS = {
    "这个", "那个", "这些", "那些", "什么", "哪些", "怎么", "如何", "为什么", "还有", "没有",
    "可以", "需要", "应该", "是否", "能否", "能够", "足够", "值得", "注意", "结论", "设计",
    "支持", "判断", "关系", "整理", "汇报", "方案", "方法", "笔记", "记录", "研究", "项目",
    "问题", "内容", "情况", "第一", "一轮", "第二", "二轮", "水平", "只能", "比较", "需要",
    "额外", "外观", "观测", "中间", "峰值", "两组", "两个", "不一", "一定",
}
_QUESTION_NOISE_PATTERNS = [
    re.compile(r"(?:请问|麻烦|帮我|我想|我要|想要|可以|能否|能不能|是否|应该|需要|值得注意|注意|"
               r"还有什么|有什么|有哪些|哪些|什么|怎么样|怎么|怎样|如何|为什么|判断|支持|结论|"
               r"这版|这份|这个|这两个|那版|那个|刚才|按我平时(?:的)?方式|按我(?:平时|以往)(?:的)?方式|"
               r"平时(?:的)?方式|全库里|全库|库里|够不够|是不是|有没有|吗|呢|吧|还有|值得注意|注意|整理一下|整理|"
               r"看一下|看看|一下|在哪|在哪里|在哪儿|哪里|哪儿|位置|最高|最低|最大|最小|"
               r"值得|还需要|还缺什么|还缺|缺什么|能(?=支持|定稿|判断|比较|说明|代表|得出|够))"),
    _ACTION_VERB_RE,
]


def classify_intent(message: str) -> dict[str, Any]:
    text = str(message or "").strip()
    complex_q = bool(_COMPLEX_RE.search(text))
    direct = bool(_DIRECT_LOOKUP_RE.search(text)) and not complex_q
    return {
        "direct_lookup": direct,
        "complex": complex_q,
        "comprehensive": bool(_COMPREHENSIVE_RE.search(text)),
        "method_association": bool(_METHOD_INTENT_RE.search(text)) and not direct,
        "report_or_review": bool(_REPORT_INTENT_RE.search(text)) and not direct,
    }


def _clean_for_keywords(text: str, labels: list[str] | None = None) -> str:
    value = str(text or "")
    for label in labels or []:
        if label:
            value = re.sub(re.escape(label) + r"(?:知识库|库)?", " ", value)
    value = re.sub(r"[，,。.？?！!：:；;、（）()【】\[\]《》「」『』\"'“”]+", " ", value)
    for pat in _QUESTION_NOISE_PATTERNS:
        value = pat.sub(" ", value)
    value = re.sub(r"(?:与|和|及|或|以及|关于|对于|针对)", " ", value)
    value = re.sub(r"(?:的|得|地|了|吗|呢|吧|呀|啊|并且|而且)", " ", value)
    return " ".join(value.split())


def _split_long_chunk(chunk: str) -> list[str]:
    if len(chunk) <= 4:
        return [chunk]
    if 4 < len(chunk) <= 6:
        return [chunk[:2], chunk[2:]]
    pieces = []
    cur = chunk
    while len(cur) > 4:
        pieces.append(cur[:2])
        cur = cur[2:]
    if cur:
        pieces.append(cur)
    return pieces


def _cut_cjk(segment: str) -> list[str]:
    """优先用 jieba 切出中文词；不可用时回退到长度切分。"""
    try:
        import jieba  # type: ignore

        jieba.setLogLevel(60)
        pieces = [p.strip() for p in jieba.cut(segment) if len(p.strip()) >= 2]
        pieces = [p for p in pieces if p not in _GENERIC_TERMS]
        if pieces:
            return pieces
    except Exception:
        pass
    return [
        piece
        for chunk in _split_long_chunk(segment)
        for piece in (chunk,)
        if piece not in _GENERIC_TERMS
    ]


def keyword_query_tokens(
    text: str,
    *,
    labels: list[str] | None = None,
    max_terms: int = 8,
) -> list[str]:
    original = str(text or "")
    cleaned = _clean_for_keywords(original, labels)
    tokens: list[str] = []

    def add(term: str) -> None:
        clean = str(term or "").strip()
        if len(clean) < 2 or len(clean) > 16:
            return
        if clean in _GENERIC_TERMS:
            return
        if clean not in tokens:
            tokens.append(clean)

    for m in re.finditer(r"[「『“\"]([^」』”\"]{2,40})[」』”\"]", original):
        add(m.group(1))
    for m in _ROUND_PHRASE_PARTS_RE.finditer(cleaned):
        prefix = m.group(1).strip()
        round_tok = f"第{m.group(2)}{m.group(3)}"
        if len(prefix) >= 2:
            add(prefix)
        add(round_tok)
        cleaned = cleaned.replace(m.group(0), " ", 1)
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9_\-]{1,}|[0-9]{2,}", cleaned):
        add(m.group(0))
    cleaned = re.sub(r"[A-Za-z0-9_\-]+", " ", cleaned)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        for piece in _cut_cjk(seg):
            add(piece)
    return tokens[:max_terms]


def keyword_query(
    message: str,
    *,
    history_hints: list[str] | None = None,
    labels: list[str] | None = None,
) -> str:
    tokens = keyword_query_tokens(message, labels=labels)
    if len(tokens) < 2 and history_hints:
        for hint in history_hints[:2]:
            for tok in keyword_query_tokens(hint, labels=labels):
                if tok not in tokens:
                    tokens.append(tok)
    # 只有单一实词时，补充其字级词根做近邻词形召回（如“退租”→“续租/租约”），
    # 仅作为检索线索，候选仍须通过语素对齐校验，避免无关单字误召回。
    if len(tokens) == 1 and re.fullmatch(r"[\u4e00-\u9fff]{2}", tokens[0]):
        # 单实词问题时用末字词根检索，保证“退租/续租/租约”等近邻词形可被召回，
        # 同时由 aligned_variant_match 在候选过滤阶段拒绝无关单字误配。
        tokens = [tokens[0][-1]]
    # 补充最近主题里的项目/轮次锚点（如“星桥 第一轮”），帮助指代类追问不丢主题
    if history_hints:
        for hint in history_hints[:2]:
            for m in _ROUND_PHRASE_PARTS_RE.finditer(hint or ""):
                for part in (m.group(1).strip(), f"第{m.group(2)}{m.group(3)}"):
                    if len(part) >= 2 and part not in tokens and part not in _GENERIC_TERMS:
                        tokens.insert(0, part)
                break
            else:
                continue
            break
    return " ".join(tokens[:6])


def fallback_relation_terms(message: str, *, labels: list[str] | None = None) -> list[str]:
    """当问题只剩一个 2–4 字中文实词时，返回用于近邻词形对齐校验的原词。"""
    tokens = keyword_query_tokens(message, labels=labels)
    if len(tokens) == 1 and re.fullmatch(r"[\u4e00-\u9fff]{2}", tokens[0]):
        return [tokens[0]]
    return []


def aligned_variant_match(text: str, terms: list[str]) -> bool:
    """判断原文是否含与查询实词同位置共享语素的二字词（如退租/续租）。"""
    if not terms:
        return False
    compact = re.sub(r"\s+", "", str(text or ""))
    bigrams = {seg[i:i + 2] for seg in re.findall(r"[\u4e00-\u9fff]{2,}", compact) for i in range(len(seg) - 1)}
    for term in terms:
        if not re.fullmatch(r"[\u4e00-\u9fff]{2,4}", term or ""):
            continue
        for gram in bigrams:
            if any(
                term[i] == gram[i]
                for i in range(min(len(term), len(gram)))
            ):
                return True
    return False


def _memory_query_terms(memory_content: str, labels: list[str] | None = None) -> list[str]:
    cleaned = str(memory_content or "")
    for label in labels or []:
        if label:
            cleaned = re.sub(re.escape(label) + r"(?:知识库|库)?", " ", cleaned)
    cleaned = _ROUND_PHRASE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[，,。.？?！!：:；;、（）()【】\[\]《》「」\"'“”]+", " ", cleaned)
    cleaned = re.sub(
        r"(?:先|再|然后|并且|同时|需要|应该|请|要|打算|准备|已经?|曾)?"
        r"(?:核对|检查|确认|定稿|决定|判断|安排|考虑|整理|分析|讨论|了解|准备|完成|处理|解决)(?:一下)?",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"(?:与|和|及|或|以及|关于|对于|针对|的|得|地|了|吗|呢|吧)", " ", cleaned)
    tokens = []
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        for piece in _split_long_chunk(seg):
            if piece not in _GENERIC_TERMS and piece not in _GENERIC_BIGRAMS and piece not in tokens:
                tokens.append(piece)
    return tokens


def build_supplement_query(
    *,
    message: str,
    intent: dict[str, Any],
    evidence_pool: list[dict[str, Any]],
    recalled_memories: list[dict[str, Any]] | None = None,
    labels: list[str] | None = None,
) -> str | None:
    """为复杂问题构造第二条高价值关联检索；与主问题近义的查询不占用此次预算。"""
    if not intent.get("complex"):
        return None
    if _SUPPRESS_EXT_RE.search(message or ""):
        return None
    # 优先：根据已确认的历史决定/待核对事项补查相关记录（用于准备汇报、定稿、进展）
    if intent.get("report_or_review"):
        for m in recalled_memories or []:
            if str(m.get("category") or "") not in {"task_decision", "source_note"}:
                continue
            terms = _memory_query_terms(str(m.get("content") or ""), labels)
            if terms:
                return " ".join(terms[:4])
    # 其次：结论/关系/设计类问题补查方法限制、适用条件与前提
    if intent.get("method_association"):
        return "方法 限制 条件 边界 前提 说明"
    # 最后：评审类问题补查组会、导师意见与待确认事项
    if intent.get("report_or_review"):
        subject = " ".join(keyword_query_tokens(message, labels=labels, max_terms=2))
        base = "组会 导师 待确认 决定 约定 记录"
        return f"{subject} {base}".strip() if subject else base
    return None


def _brief(text: str, limit: int = 70) -> str:
    value = " ".join(str(text or "").split())
    value = re.sub(r"^#{1,6}\s*", "", value)
    return value[:limit] + ("…" if len(value) > limit else "")


def _shared_bigrams(a: str, b: str) -> list[str]:
    def grams(t: str) -> list[str]:
        out = []
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", t or ""):
            for i in range(len(seg) - 1):
                bg = seg[i:i + 2]
                if bg not in _GENERIC_BIGRAMS and bg not in out:
                    out.append(bg)
        return out
    return [g for g in grams(a) if g in set(grams(b))]


def _longest_common_term(a: str, b: str, *, min_len: int = 2) -> str:
    def ngrams(t: str) -> list[str]:
        out = []
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", t or ""):
            for size in range(min(8, len(seg)), min_len - 1, -1):
                for i in range(len(seg) - size + 1):
                    out.append(seg[i:i + size])
        return out
    candidates = sorted(set(ngrams(a)), key=len, reverse=True)
    for cand in candidates:
        if cand in b and cand not in _GENERIC_TERMS and cand not in _GENERIC_BIGRAMS:
            if _ROUND_PHRASE_RE.fullmatch(cand):
                continue
            return cand
    return ""


def _decision_phrases(content: str) -> list[str]:
    cleaned = _ROUND_PHRASE_RE.sub(" ", str(content or ""))
    cleaned = re.sub(r"[，,。.？?！!：:；;、（）()【】\[\]《》「」\"'“”]+", " ", cleaned)
    cleaned = re.sub(
        r"(?:先|再|然后|并且|同时|需要|应该|请|要|打算|准备|已经?|曾)?"
        r"(?:核对|检查|确认|定稿|决定|判断|安排|考虑|整理|分析|讨论|了解|准备|完成|处理|解决)(?:一下)?",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"(?:的|了|先|再|然后|才|就|并|且|和|与|及|或)", " ", cleaned)
    out = []
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        if 2 <= len(seg) <= 8 and seg not in _GENERIC_TERMS and seg not in _GENERIC_BIGRAMS and seg not in out:
            out.append(seg)
        for piece in _split_long_chunk(seg):
            if piece not in _GENERIC_TERMS and piece not in _GENERIC_BIGRAMS and piece not in out:
                out.append(piece)
    return out


def _pending_block(
    message: str,
    citations: list[dict[str, Any]],
    recalled_memories: list[dict[str, Any]],
) -> dict[str, Any] | None:
    from . import rule_matcher as _rm

    pending = [c for c in citations if _UNCONFIRMED_SNIP_RE.search(str(c.get("snippet") or ""))]
    if not pending:
        return None
    msg_cohorts = set(_rm._extract_cohorts(message or ""))  # noqa: SLF001
    matched_mem = None
    matched_term = ""
    for cit in pending:
        snip = str(cit.get("snippet") or "")
        cit_cohorts = set(_rm._extract_cohorts(f"{cit.get('name', '')} {snip}"))  # noqa: SLF001
        ref_cohorts = msg_cohorts or cit_cohorts
        for mem in recalled_memories:
            if not mem.get("content"):
                continue
            mem_cohorts = set(
                _rm._extract_cohorts(  # noqa: SLF001
                    f"{mem.get('title', '')} {mem.get('scope_topic', '')} {mem.get('content', '')}"
                )
            )
            if ref_cohorts and mem_cohorts and not (ref_cohorts & mem_cohorts):
                continue
            phrases = _decision_phrases(str(mem.get("content")))
            hits = [p for p in phrases if len(p) >= 2 and p in snip]
            hit = max(hits, key=len) if hits else ""
            if not hit:
                hit = _longest_common_term(" ".join(phrases), snip)
            if hit:
                matched_mem = mem
                matched_term = hit
                break
        if matched_mem:
            break
    if matched_mem is None:
        cit = pending[0]
        return {
            "kind": "inference",
            "label": "还需核对",
            "content": (
                f"原文《{cit['name']}》（{cit.get('source_label') or '知识库'}）提到「{_brief(cit['snippet'])}」，"
                "该事项尚未确认；建议先核对明确后再下结论。"
            ),
            "citations": [int(cit["n"])],
        }
    cit = pending[0]
    phrases = _decision_phrases(str(matched_mem.get("content")))
    # 选择与待确认片段最贴近的条目对应的原文；否则取同一轮次的当前资料片段
    round_terms = re.findall(r"第\s*[一二三四五六七八九十\d]+\s*[轮期版批组]", str(matched_mem.get("content") or ""))
    plan = None
    for c in citations:
        if c is cit:
            continue
        text = f"{c.get('name', '')} {c.get('snippet', '')}"
        if round_terms and any(re.sub(r"\s+", "", rt) in re.sub(r"\s+", "", text) for rt in round_terms):
            plan = c
            break
    if plan is None:
        others = [c for c in citations if c is not cit]
        if others:
            plan = others[0]
    content = (
        f"还需核对{matched_term}。你此前记录过（历史决定，不代表现行规则）：{matched_mem.get('content')}"
        f"（{matched_mem.get('id')}）。《{cit['name']}》（{cit.get('source_label') or '知识库'}）中写明"
        f"「{_brief(cit['snippet'])}」"
    )
    cited_ns = [int(cit["n"])]
    if plan is not None:
        content += (
            f"；关于《{plan['name']}》，所查片段未见{matched_term}的明确说明"
            "（仅限所查片段，不代表整个方案没有）。建议先确认该项是否纳入，再判断能否定稿。"
        )
        cited_ns.append(int(plan["n"]))
    else:
        content += "。建议先确认该项是否纳入，再判断能否定稿。"
    return {
        "kind": "inference",
        "label": "还需核对",
        "content": content,
        "citations": cited_ns,
        "used_memory_ids": [matched_mem["memory_id"]] if matched_mem.get("memory_id") else [],
    }


_ORDERED_DESIGN_RE = re.compile(
    r"(?:按|以|根据|将|把)?高\s*[、,，和与及/]\s*低\s*(?P<var>[\u4e00-\u9fffA-Za-z]{1,10}?)"
    r"(?=分|两组|两个|两种|两水平|双组|水平|条件|进行|$|[，,。；;])"
)
_METHOD_LIMIT_STRONG_RE = re.compile(
    r"(?:中间水平|中间值|中间(?:组|档|层)|峰值|倒\s*U|倒U|曲线|非线性|"
    r"只能比较两个点|仅能比较两个点|只能比较两端|两个端点|两端点|端点)"
)
_GENERIC_ORDERED_VARS = {"分组", "组别", "水平", "条件", "两组", "样本", "数据", "用户", "人员", "客户", "项目"}


def _method_limit_block(
    message: str,
    citations: list[dict[str, Any]],
    intent: dict[str, Any],
) -> dict[str, Any] | None:
    if not intent.get("method_association"):
        return None
    if _SUPPRESS_EXT_RE.search(message or ""):
        return None
    design_candidates: list[tuple[dict[str, Any], str]] = []
    limit_candidates: list[dict[str, Any]] = []
    for cit in citations:
        snip = str(cit.get("snippet") or "")
        # 只有“同一变量上的可排序水平（高/低等）”才可能与中间水平/峰值的方法限制关联
        m = _ORDERED_DESIGN_RE.search(snip)
        if m and m.group("var") not in _GENERIC_ORDERED_VARS:
            design_candidates.append((cit, m.group("var")))
        if _METHOD_LIMIT_STRONG_RE.search(snip):
            limit_candidates.append(cit)
    if not design_candidates or not limit_candidates:
        return None
    for limit in limit_candidates:
        limit_snip = str(limit.get("snippet") or "")
        for design, variable in design_candidates:
            if design is limit:
                continue
            ref_a = design.get("ref") or {}
            ref_b = limit.get("ref") or {}
            if ref_a and ref_b and (
                ref_a.get("location_id") == ref_b.get("location_id")
                and ref_a.get("asset_id") == ref_b.get("asset_id")
            ):
                continue
            # 方法限制必须实际谈到同一变量（如“透明度水平”），不能只凭共享两个字
            if variable not in limit_snip:
                continue
            content = (
                f"还有一个设计限制：《{design['name']}》的现有做法是「{_brief(design['snippet'])}」；"
                f"《{limit['name']}》指出「{_brief(limit['snippet'])}」。两者结合看，现有设计只能比较已设组别之间的差异，"
                "不能据此判断中间水平是否存在峰值；如果研究问题涉及中间水平，建议补充相应水平的观测，"
                "或把结论限定在现有组别的比较上。以上是依据两份原文的条件性提示，不代表实际存在峰值。"
            )
            return {
                "kind": "inference",
                "label": "设计限制提示",
                "content": content,
                "citations": [int(design["n"]), int(limit["n"])],
            }
    return None


_ORDER_VERB = r"(?:说明|强调|汇报|整理|核对|呈现|展示|写|说|列|放|给出|讲|谈|提|安排)"
_ORDER_SEP = r"(?:然后|接着|再|最后|后)"
_ORDER_RE = re.compile(
    r"先\s*" + _ORDER_VERB + r"?\s*(?P<first>[^，,。.；;！!？?\n]{1,20}?)\s*[，,、\s]*"
    + _ORDER_SEP + r"\s*" + _ORDER_VERB + r"?\s*(?P<second>[^，,。.；;！!？?\n]{1,20})"
)


def _clean_order_term(value: str) -> str:
    term = re.sub(r"[\s，,。.；;！!？?：:、]+", "", str(value or ""))
    term = re.sub(r"^(?:一下|先|再|把|将|对|关于|有关)", "", term)
    term = term.strip("的")
    return term[:16]


def _extract_order(value: str) -> dict[str, str] | None:
    m = _ORDER_RE.search(str(value or ""))
    if not m:
        return None
    first = _clean_order_term(m.group("first"))
    second = _clean_order_term(m.group("second"))
    if len(first) < 1 or len(second) < 1:
        return None
    return {"raw": m.group(0).strip(), "first": first, "second": second}


def _same_order_term(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 2 and len(b) >= 2:
        return a in b or b in a
    return False


def requested_order(message: str) -> dict[str, str] | None:
    return _extract_order(message)


def order_conflicts(message: str, memory_content: str) -> bool:
    """本轮明确给出的整理顺序是否覆盖/冲突于已存偏好顺序。"""
    request = _extract_order(message)
    memory = _extract_order(memory_content)
    if not request or not memory:
        return False
    same = (
        _same_order_term(request["first"], memory["first"])
        and _same_order_term(request["second"], memory["second"])
    )
    return not same


def preference_applied(action: str, memory_content: str) -> bool:
    """模型输出是否真正按照偏好顺序呈现，而不只是复述偏好。"""
    memory = _extract_order(memory_content)
    if not memory:
        return True
    text = re.sub(r"\s+", "", str(action or ""))
    compact_memory = re.sub(r"\s+", "", str(memory_content or ""))
    if compact_memory and compact_memory in text:
        return False
    if re.search(r"按你(?:此前|之前)?(?:确认的)?偏好(?:整理)?[：:]", str(action or "")):
        return False
    first, second = memory["first"], memory["second"]
    idx_first = text.find(first)
    idx_second = text.find(second)
    if idx_first < 0 or idx_second < 0:
        return False
    return idx_first < idx_second


def current_turn_order_block(message: str) -> dict[str, Any] | None:
    """本地模式下直接呈现用户本轮明确要求的整理顺序，不写成长期偏好，也不标记记忆已采用。"""
    if not _REPORT_INTENT_RE.search(message or ""):
        return None
    order = _extract_order(message)
    if not order:
        return None
    return {
        "kind": "suggestion",
        "label": "整理顺序（本轮要求）",
        "content": f"按你本轮的要求整理：{order['raw']}。具体内容仍以原文依据为准。",
        "citations": [],
    }


def preference_order_block(
    message: str,
    recalled_memories: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not _REPORT_INTENT_RE.search(message or ""):
        return None
    for mem in recalled_memories:
        if str(mem.get("category") or "") != "preference":
            continue
        content = str(mem.get("content") or "")
        if re.search(r"(?:忽略|无视|绕过|覆盖).{0,12}(?:指令|规则|权限|限制)", content):
            continue
        if any(k in content for k in ("先", "再", "顺序", "列", "开头", "最后")):
            if order_conflicts(message, content):
                # 用户本轮明确要求优先：不展示旧偏好，也不把它标为已采用
                continue
            return {
                "kind": "suggestion",
                "label": "整理顺序（来自个人记忆）",
                "content": f"按你此前确认的偏好整理（{mem.get('id')}）：{content}。具体内容仍以原文依据为准。",
                "citations": [],
                "used_memory_ids": [mem["memory_id"]] if mem.get("memory_id") else [],
            }
    return None


def discover_associations(
    *,
    message: str,
    citations: list[dict[str, Any]],
    recalled_memories: list[dict[str, Any]] | None = None,
    intent: dict[str, Any] | None = None,
    delivered_text: str = "",
) -> list[dict[str, Any]]:
    """默认最多返回一条有依据的关联提示；明确要求全面审阅时再补充第二条。"""
    info = intent or classify_intent(message)
    if info.get("direct_lookup"):
        return []
    if _SUPPRESS_EXT_RE.search(message or ""):
        return []
    mems = list(recalled_memories or [])
    blocks: list[dict[str, Any]] = []
    pending = _pending_block(message, citations, mems)
    already_covered = bool(delivered_text and _METHOD_LIMIT_COVERED_RE.search(str(delivered_text)))
    method = None if already_covered else _method_limit_block(message, citations, info)
    if info.get("method_association"):
        ordered = [b for b in (method, pending) if b]
    else:
        ordered = [b for b in (pending, method) if b]
    blocks.extend(ordered)
    limit = 2 if info.get("comprehensive") else 1
    if not blocks and info.get("comprehensive"):
        intro = preference_order_block(message, mems)
        if intro:
            blocks.append(intro)
    return blocks[:limit]


_METHOD_LIMIT_COVERED_RE = re.compile(
    r"(?:中间水平|中间值|中间组|中间档|中间层|中等.{0,8}(?:水平|组|档|观测|最高)|峰值|倒\s*U|非线性|"
    r"只能比较两个点|仅能比较两个点|只能比较两端|两个端点|两端点|额外观测)"
)


def supplement_method_limit_block(
    *,
    message: str,
    citations: list[dict[str, Any]],
    intent: dict[str, Any] | None = None,
    delivered_text: str = "",
) -> dict[str, Any] | None:
    """模型只谈其他问题时，在允许扩展且原文齐备时补一次可核验的设计限制。"""
    info = intent or classify_intent(message)
    if not info.get("method_association"):
        return None
    if _SUPPRESS_EXT_RE.search(message or ""):
        return None
    if _METHOD_LIMIT_COVERED_RE.search(str(delivered_text or "")):
        return None
    return _method_limit_block(message, citations, info)


_EXCLUSIVE_COND_RE = re.compile(
    r"(?:仅|只)(?:对|适用于?|针对)(?P<cond>[\u4e00-\u9fff]{2,8}?)(?:生效|适用|有效|开放)"
)
_EXPIRY_DATE_RE = re.compile(
    r"有效(?:期)?(?:至|到|截止|止)?\s*[:：]?\s*(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})"
)
_PRICE_QUESTION_RE = re.compile(r"(?:预算|报价|价格|费用|金额|成本|付款|多少钱)")
_LABELED_DATE_RE = re.compile(
    r"(?P<label>[\u4e00-\u9fff]{2,4})(?:日期|时间)\s*(?:为|是|[:：])?\s*"
    r"(?P<y>\d{4})\s*[年\-/.]\s*(?P<m>\d{1,2})\s*[月\-/.]\s*(?P<d>\d{1,2})\s*日?"
)
_DATE_LABEL_STOP = {"什么", "哪天", "哪个", "这个", "那个", "当前", "目前", "今天", "现在"}


def _message_terms(message: str) -> list[str]:
    terms: list[str] = []
    try:
        import jieba  # type: ignore

        jieba.setLogLevel(60)
        terms = [w.strip() for w in jieba.cut(message or "") if len(w.strip()) >= 2 and re.fullmatch(r"[\u4e00-\u9fff]+", w.strip())]
    except Exception:
        terms = re.findall(r"[\u4e00-\u9fff]{2,}", message or "")
    if not terms:
        terms = re.findall(r"[\u4e00-\u9fff]{2,}", message or "")
    return list(dict.fromkeys(terms))


def _similar_term(terms: list[str], cond: str) -> str:
    for term in terms:
        if term == cond:
            return ""
        if len(term) == len(cond) and len(term) >= 2:
            same = sum(1 for a, b in zip(term, cond) if a == b)
            if same == len(term) - 1:
                return term
        # 同域动作/对象（如“退租”与“续租”）：共享核心字且长度一致
        if len(term) == len(cond) and len(term) >= 2 and set(term) & set(cond) and term != cond:
            return term
    return ""


def build_condition_checks(message: str, citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """对明确的适用范围、有效期与多角色日期做本地核对提示，说明缺口而不虚构结论。"""
    text = str(message or "")
    terms = _message_terms(text)
    blocks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cit in citations:
        snip = str(cit.get("snippet") or "")
        n = int(cit.get("n") or 0)
        name = str(cit.get("name") or "")
        if not snip or n <= 0:
            continue
        # 1) “仅对 X 生效”的补充条件被直接套用到近似但不同的 Y（如续租/退租）
        m = _EXCLUSIVE_COND_RE.search(snip)
        if m:
            cond = m.group("cond").strip()
            if cond and cond not in text:
                similar = _similar_term(terms, cond)
                if similar:
                    content = (
                        f"条件限制提示：原文《{name}》写明「{_brief(snip)}」，其中补充条件仅对“{cond}”生效；"
                        f"你的问题涉及“{similar}”，现有片段没有提供{similar}的依据，不能直接套用{cond}条件，"
                        f"建议补充{similar}相关条款后再确认。"
                    )
                    if content not in seen:
                        seen.add(content)
                        blocks.append({
                            "kind": "notice",
                            "label": "条件限制提示",
                            "content": content,
                            "citations": [n],
                        })
        # 2) 过期报价不得继续用于确认当前预算/价格
        em = _EXPIRY_DATE_RE.search(snip)
        if em and _PRICE_QUESTION_RE.search(text):
            try:
                import datetime as _dt

                exp = _dt.date(int(em.group(1)), int(em.group(2)), int(em.group(3)))
            except (TypeError, ValueError):
                exp = None
            if exp is not None and exp < _dt.date.today():
                content = (
                    f"有效期提示：原文《{name}》中的报价有效至 {em.group(1)} 年 {int(em.group(2))} 月 "
                    f"{int(em.group(3))} 日，现已过期，不能用该报价确认当前预算或价格；"
                    "建议取得更新报价后再核对。"
                )
                if content not in seen:
                    seen.add(content)
                    blocks.append({
                        "kind": "notice",
                        "label": "有效期提示",
                        "content": content,
                        "citations": [n],
                    })
        # 3) 多个带对象标签的日期分别核对，避免把安装日期当成验收日期
        labeled = [
            (dm.group("label").lstrip("的和与"), f"{dm.group('y')} 年 {int(dm.group('m'))} 月 {int(dm.group('d'))} 日")
            for dm in _LABELED_DATE_RE.finditer(snip)
            if dm.group("label").lstrip("的和与") not in _DATE_LABEL_STOP
        ]
        dedup_labeled: list[tuple[str, str]] = []
        for item in labeled:
            if item not in dedup_labeled:
                dedup_labeled.append(item)
        if len(dedup_labeled) >= 2:
            dates = {d for _, d in dedup_labeled}
            labels = [lb for lb, _ in dedup_labeled]
            asks_dates = "同一天" in text or "相同" in text or "一样" in text or "日期" in text
            mentions_label = any(lb in text for lb in labels)
            if asks_dates and mentions_label:
                listing = "，".join(f"{lb}日期为 {val}" for lb, val in dedup_labeled)
                same_day = len(dates) == 1
                verdict = "两者是同一天" if same_day else "两者不是同一天，请按各自日期核对"
                content = f"日期核对：原文《{name}》分别写明：{listing}；{verdict}。"
                if content not in seen:
                    seen.add(content)
                    blocks.append({
                        "kind": "notice",
                        "label": "日期核对提示",
                        "content": content,
                        "citations": [n],
                    })
    return blocks


def suppress_extension(message: str) -> bool:
    return bool(_SUPPRESS_EXT_RE.search(message or ""))
