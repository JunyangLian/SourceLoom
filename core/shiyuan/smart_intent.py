"""Deterministic search conditions. The UI exposes each interpretation for correction."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

try:
    import jieba
    jieba.setLogLevel(60)
except Exception:  # noqa: BLE001 - 缺少 jieba 时仍可退回词典守卫
    jieba = None

KNOWN_METHOD_GROUPS = (
    ("双重差分法", "双重差分", "双重差分模型", "DID", "difference-in-differences", "difference in differences"),
    ("固定效应模型", "固定效应", "fixed effects", "fixed-effects", "fixed effect"),
    ("随机森林", "random forest", "random forests"),
    ("断点回归", "断点回归设计", "RDD", "regression discontinuity", "regression discontinuity design"),
    ("倾向得分匹配", "PSM", "propensity score matching"),
    ("合成控制法", "合成控制", "synthetic control", "synthetic control method"),
    ("工具变量法", "工具变量", "instrumental variable", "instrumental variables"),
    ("交叉验证", "cross validation", "cross-validation"),
    ("机器学习", "machine learning"),
    ("深度学习", "deep learning"),
    ("双重机器学习", "DML", "double machine learning"),
    ("事件研究法", "事件研究", "event study"),
)
KNOWN_METHODS = {t.casefold() for g in KNOWN_METHOD_GROUPS for t in g}

_TERM_ALIASES = (
    ("数字经济", "digital economy"),
    ("碳排放", "carbon emissions", "carbon emission", "CO2 emissions"),
    ("中国地级市数据", "中国地级市", "中国地级市面板数据", "Chinese prefecture-level cities",
     "prefecture-level cities in China"),
    ("大语言模型", "大模型", "LLM", "large language model"),
    ("项目预算", "project budget"),
    ("预算", "budget"),
    ("采购合同", "procurement contract"),
    ("验收标准", "acceptance criteria"),
)
_ALIASES = KNOWN_METHOD_GROUPS + _TERM_ALIASES
_FORMATS = {"word": ["docx", "doc"], "excel": ["xlsx", "xls"], "ppt": ["pptx", "ppt"],
            "markdown": ["md", "markdown"]}
_FORMAT = re.compile(r"(?<![a-z0-9])\.?(pdf|docx?|word|xlsx?|excel|pptx?|markdown|md|txt|html)(?![a-z0-9])", re.I)
_YEAR = re.compile(r"((?:19|20)\d\d)\s*年?\s*(?:[-~至到–]\s*((?:19|20)\d\d)\s*年?|(以来|及以后|以后|之后|及以前|之前|以前|后|前)|(?=发表|出版|发布|刊发))")
_RECENT = re.compile(r"(?:最近|近|过去)\s*([一二两三四五六七八九十]|\d{1,2})\s*年")
_PREFIX = re.compile(
    r"(?:请问|请|帮我|给我|我想要|我想|我之前|我记得|之前|看过|记得|有没有|有哪些|哪些|"
    r"这些|那些|既|那[篇份个]|一[篇份个]|查找|查询|搜索|检索|找出|找到|找一下|找|看看|限定为|只保留|只看|只要|"
    r"在(?:刚才|上次|以上|这些)的?结果(?:里|中)|同时|还要|还需|需要|必须有|必须|要有|带有|具有|"
    r"且(?=(?:有|含|包含|使用|采用|具备|必须|需要|带|涉))|"
    r"有(?!(?:关|效|限|望|意|害|益|机|色|毒|序|趣|无|余|名))|还|只|"
    r"发表于|出版于|发表的?|出版的?|发布的?|刊发的?|研究了?|探讨了?|讨论了?|分析了?|引用了?|"
    r"关于|涉及到?|包含了?|含有|提到过?|有关|相关的|的|其中|内容为|主题为|"
    r"(?:find|show me|about|containing|with)\s+)\s*", re.I)
_METHOD = re.compile(r"^(?:使用了?|采用了?|运用了?|基于|利用了?|用到|用|应用了?|using\b|used\b)\s*", re.I)
_EXCLUDE = re.compile(r"^(?:排除(?:关键)?词|排除|去掉|剔除|不包含|不含|不要|不出现|不涉及|不采用|不使用|未采用|未使用|NOT\b|excluding\b|!)\s*", re.I)
_LITERAL_EXCLUDE = re.compile(r"^(?:排除(?:关键)?词|不包含|不含|不出现|不涉及|NOT\b|!)", re.I)
_PREFER = re.compile(r"^(?:最好(?:能|是)?|优先(?:考虑|看)?|尽量|如果有|preferably\b)\s*", re.I)
_CLAUSE_SPLIT = re.compile(
    r"(?:[，,；;。\n]+(?:\s*(?:但是|但(?=(?:不|排除|必须|要|只|需|含|包含|使用|采用|有|最好|优先))))?\s*"
    r"|\s*(?:但是|但(?=(?:不|排除|必须|要|只|需|含|包含|使用|采用|有|最好|优先)))\s*"
    r"|(?=(?:排除(?:关键)?词|排除|不要|不包含|不含|不出现|不使用|不采用|未采用|未使用|剔除|去掉|\bNOT\b|excluding\b"
    r"|只保留|只要|只看|限定为|必须|最好(?:能|是)?|优先(?:考虑|看)?|尽量|preferably\b)))",
    re.I,
)
_ITEM_SPLIT = re.compile(
    r"(?:[、+&\n]|以及|又(?=使用|包含|含有|涉及|采用)|并且|并(?=使用|包含|采用|排除)|同时|且|"
    r"(?<!共)和(?!平)|与|还有|(?<!涉)及(?!到|以)|\bAND\b)",
    re.I,
)
_NON_METHOD_LEAD = re.compile(r"^(?:包含了?|含有|涉及到?|研究了?|探讨了?|讨论了?|分析了?|提到过?|关于|引用了?)\s*")
_OR = re.compile(r"\s*(?:或者|或是|或|\bOR\b|\|)\s*", re.I)
_PLACEHOLDER = re.compile(r"\ue000\d+\ue001")
_EXPLICIT_MULTI_CONJ = {"以及", "并且", "同时", "还有", "and"}
_LEXICAL_CONJ_WORDS = re.compile(
    r"碳中和|酸碱中和|中和反应|中和抗体|中和滴定|中和剂|"
    r"参与|与会|共和|和平|和谐|温和|柔和|饱和|亲和|总和|平方和|"
    r"涉及|普及|及时|及格|触及|波及|提及|顾及|惠及|危及|"
    r"而且|暂且|姑且|尚且|况且"
)
_ANALYTICAL_HEAD = re.compile(
    r"^([\u4e00-\u9fff]{3,10})((?:政策|经济|财政|环境|减排|创新|就业|挤出|溢出|空间溢出|激励|福利)效应|"
    r"(?:传导|影响|作用)机制|(?:作用|实现|实施)路径|(?:实施|政策)效果)$"
)
_MODIFIER_PREFIX = {
    "宏观", "微观", "短期", "长期", "直接", "间接", "综合", "整体", "总体",
    "局部", "区域", "市场", "显著", "动态", "静态", "潜在", "实际", "正负", "正向", "负向",
}


def _split_items(segment: str) -> list[str]:
    """按并列分隔符切分，但保护中文多字词内部的『和 / 与 / 及 / 且』与引号占位符。"""
    protected: set[int] = set()
    for m in _PLACEHOLDER.finditer(segment):
        protected.update(range(m.start(), m.end()))
    if jieba is not None:
        for word, s, e in jieba.tokenize(segment):
            if len(word) >= 2 and word.casefold() not in _EXPLICIT_MULTI_CONJ:
                protected.update(range(s, e))
    for m in _LEXICAL_CONJ_WORDS.finditer(segment):
        protected.update(range(m.start(), m.end()))

    parts: list[str] = []
    last = 0
    for m in _ITEM_SPLIT.finditer(segment):
        sep = m[0]
        s, e = m.start(), m.end()
        if s in protected:
            continue
        if len(sep) == 1 and sep in ("和", "与", "及"):
            left = segment[:s].rstrip()
            right = segment[e:].lstrip()
            if not left or not right or left[-1] in ("、", "+", "&") or right[0] in ("、", "+", "&"):
                continue
        parts.append(segment[last:s])
        last = e
    parts.append(segment[last:])
    return parts


_DOC_TAIL_EXACT = re.compile(
    r"的((?:正式)?(?:(?:采购|服务|外包|劳务|技术|框架)?(?:合同|协议书?|合约)(?:模板|草稿)?|"
    r"(?:财务|审计|评估|研究|年度|信用评级|调研|测试|验收)?报告(?:模板|草稿)?|"
    r"(?:立项)?批复|(?:评审|专题|项目)?会议纪要|"
    r"(?:技术|实施|建设|采购)?方案(?:模板|草稿)?|通知|公告|交付确认单|确认单|预算书?))(?=[,，。？?]|$)"
)
_TOPIC_DOC_TAIL = re.compile(
    r"(?<=[\u4e00-\u9fffA-Za-z0-9]{2})的"
    r"([\u4e00-\u9fffA-Za-z0-9]{2,8})"
    r"(通知|公告|报告|合同(?:模板)?|协议书?|批复|会议纪要|方案|预算书?|确认单)"
    r"(?=[,，。？?]|$)"
)
_BLOCKED_DE_LEFT = set("我你他她它这那某该新旧好大小的")
_BLOCKED_DE_LEFT_2 = {"影响", "作用", "局限", "不足", "原理", "方法", "模型", "效应", "研究", "分析", "评估", "探讨", "讨论"}
_DOC_MODIFIER_TOPICS = {
    "正式", "年度", "财务", "审计", "评估", "研究", "信用评级", "调研", "测试", "验收",
    "采购", "服务", "外包", "劳务", "技术", "框架", "立项", "评审", "专题", "项目",
    "实施", "建设", "交付", "正式采购", "正式服务", "正式技术", "正式实施", "正式立项", "正式建设",
    "最新", "原有", "相关", "有关", "重要", "主要", "一般", "普通", "常规", "专项", "内部", "外部", "全部", "所有", "上述",
}


def _rewrite_topic_doc(text: str) -> str:
    text = _DOC_TAIL_EXACT.sub(r"，\1", text)

    def _split_match(m: re.Match) -> str:
        pos = m.start()
        if text[pos - 1] in _BLOCKED_DE_LEFT:
            return m[0]
        if pos >= 2 and text[pos - 2:pos] in _BLOCKED_DE_LEFT_2:
            return m[0]
        topic, doc = m[1], m[2]
        if topic in _DOC_MODIFIER_TOPICS or re.search(r"[与及或]", topic):
            return m[0]
        return f"，{topic}，{doc}"

    return _TOPIC_DOC_TAIL.sub(_split_match, text)


def variants(term: str, synonyms: dict) -> list[str]:
    key = term.casefold()
    user_syns = list(synonyms.get(key) or synonyms.get(term) or [])
    group_aliases: list[str] = []
    for group in _ALIASES:
        if key in {t.casefold() for t in group}:
            group_aliases.extend(group)
    term_is_ascii = term.isascii()
    opp_aliases = [v for v in group_aliases if v.isascii() != term_is_ascii]
    same_aliases = [v for v in group_aliases if v.isascii() == term_is_ascii]
    ordered = [term, *opp_aliases[:2], *user_syns, *same_aliases, *opp_aliases[2:]]
    out: list[str] = []
    seen: set[str] = set()
    for raw in ordered:
        clean = str(raw).strip()
        cf = clean.casefold()
        if clean and cf not in seen:
            seen.add(cf)
            out.append(clean)
    return out[:10]


_STRIP_CHARS = " :：?？!"


def _strip(text: str) -> str:
    end = len(text)
    while end > 0 and text[end - 1] in _STRIP_CHARS:
        end -= 1
    pos = 0
    while pos < end:
        while pos < end and text[pos] in _STRIP_CHARS:
            pos += 1
        if pos >= end:
            break
        m = _PREFIX.match(text, pos, end)
        if m is None or m.end() == pos:
            break
        pos = m.end()
    return text[pos:end]


def _year(start, end):
    if start and end and start > end:
        raise ValueError("起始年份不能晚于结束年份")
    label = (str(start) if start == end else f"{start}–{end}" if start and end
             else f"{start} 年及以后" if start else f"{end} 年及以前")
    return {"kind": "year", "label": "发表时间 · " + label, "start": start, "end": end}


def keyword(kind: str, terms: list[str]) -> dict:
    prefix = {"method": "使用 · ", "avoid_method": "排除使用 · ", "exclude": "排除 · ",
              "prefer": "优先 · ", "term": ""}[kind]
    return {"kind": kind, "terms": terms, "label": prefix + " 或 ".join(terms)}


def parse(text: str, previous: list[dict] | None = None) -> list[dict]:
    text = unicodedata.normalize("NFKC", text).strip()
    clauses = list(previous or [])
    if re.match(r"^(?:重新搜索|重新查找|重新检索|换个问题|改查)", text):
        clauses = []
        text = re.sub(r"^(?:重新搜索|重新查找|重新检索|换个问题|改查)[:： ]*", "", text)
    quoted = {}
    def protect(m):
        key = f"\ue000{len(quoted)}\ue001"
        quoted[key] = m[1]
        return key
    text = re.sub(r'["“「《]([^"”」》]+)["”」》]', protect, text)

    changed = False
    def add(item):
        nonlocal clauses, changed
        changed = True
        if item["kind"] in ("year", "format", "language"):
            clauses = [c for c in clauses if c["kind"] != item["kind"]]
        if item.get("terms") and any(c["kind"] == item["kind"] and c.get("mode") == item.get("mode")
                                    and c.get("terms") == item["terms"]
                                    for c in clauses):
            return
        if item not in clauses:
            clauses.append(item)

    def year(m):
        n, end, op = int(m[1]), m[2], m[3]
        if end:
            add(_year(n, int(end)))
        elif op in ("以前", "之前", "及以前", "前"):
            add(_year(None, n - int(op != "及以前")))
        elif op:
            add(_year(n + int(op in ("以后", "之后", "后")), None))
        else:
            add(_year(n, n))
        return " "
    text = re.sub(r"(?:发表于|出版于|发布于|刊发于)\s*((?:19|20)\d\d)年?(?!\d)", r"\1年发表", text)
    text = _YEAR.sub(year, text)
    def recent(m):
        n = int(m[1]) if m[1].isdigit() else "〇一二三四五六七八九十".index(m[1].replace("两", "二"))
        if not n:
            raise ValueError("年份范围须大于零")
        now = date.today().year
        add(_year(now - n + 1, now))
        return " "
    text = _RECENT.sub(recent, text)
    text = _rewrite_topic_doc(text)

    # 第一层按主从句边界切分：每个分句拥有独立的「否定 / 偏好 / 硬过滤」作用范围，
    # 同分句内的「和 / 与 / 、」继承该分句修饰词，但不会跨越逗号或新指令外溢到后续分句。
    meta_clauses: list[dict] = []
    topical_clauses: list[dict] = []
    paper_pat = r"(?:学术|科研)?论文(?=\s*(?:$|[?？。，,、;；]|中|里|文件|资料|和|或))|文献(?=\s*(?:$|[?？。，,、;；]|中|里|文件|资料))"

    for clause_text in _CLAUSE_SPLIT.split(text):
        segment = _strip(clause_text)
        if not segment:
            continue
        excluded = _EXCLUDE.match(segment)
        if excluded:
            segment = _strip(segment[excluded.end():])
        preferred = not excluded and _PREFER.match(segment)
        if preferred:
            segment = _strip(re.sub(r"^有(?!关)", "", segment[preferred.end():]))

        # 当前分句内部识别语言、格式与文献类型，保留分句自身的偏好/排除属性
        for language in ("英文", "中文"):
            if language in segment:
                if excluded:
                    meta_clauses.append({
                        "kind": "exclude_language",
                        "label": "排除语言 · " + language,
                        "terms": [language],
                    })
                elif preferred:
                    meta_clauses.append({
                        "kind": "prefer",
                        "mode": "language",
                        "label": "优先语言 · " + language,
                        "terms": [language],
                    })
                else:
                    meta_clauses.append({"kind": "language", "label": language, "terms": [language]})
                segment = segment.replace(language, " ")

        formats = [m[1].lower() for m in _FORMAT.finditer(segment)]
        if formats:
            exts = list(dict.fromkeys(x for fmt in formats for x in _FORMATS.get(fmt, [fmt])))
            label_fmt = " / ".join(dict.fromkeys(fmt.upper() for fmt in formats)) if (preferred or excluded) else " / ".join(exts).upper()
            if excluded:
                meta_clauses.append({"kind": "exclude_format", "label": "排除格式 · " + label_fmt, "terms": exts})
            elif preferred:
                meta_clauses.append({"kind": "prefer", "mode": "format", "label": "优先格式 · " + label_fmt, "terms": exts})
            else:
                meta_clauses.append({"kind": "format", "label": "格式 · " + " / ".join(exts).upper(), "terms": exts})
            segment = _FORMAT.sub(" ", segment)

        if re.search(paper_pat, segment):
            if excluded:
                meta_clauses.append(keyword("exclude", ["论文"]))
            else:
                meta_clauses.append({"kind": "paper", "label": "论文 / 文献"})
            segment = re.sub(paper_pat, " ", segment)

        clause_method = _METHOD.match(segment)
        if clause_method:
            segment = segment[clause_method.end():].strip()
        literal_excl = bool(excluded and _LITERAL_EXCLUDE.match(excluded[0]))
        base_using = bool(clause_method or (excluded and not literal_excl and re.search(r"使用|采用", excluded[0])))

        # 第二层按句内并列词切分：保留同一分句内的否定/偏好范围，并在 _strip 前先检查非方法引导词，
        # 避免「采用 A 并且包含 B 和 C」因先剥离「包含」而把 B、C 误继承为方法。
        item_using = base_using
        for raw_item in _split_items(segment):
            stripped_raw = raw_item.strip(" :：?？!")
            if not stripped_raw:
                continue
            had_quote = bool(_PLACEHOLDER.search(stripped_raw))
            non_method = _NON_METHOD_LEAD.match(stripped_raw)
            if non_method:
                item_using = False
                phrase = _strip(stripped_raw[non_method.end():])
            else:
                phrase = _strip(stripped_raw)
            if not phrase:
                continue
            sub_method = _METHOD.match(phrase)
            if sub_method:
                item_using = True
                phrase = phrase[sub_method.end():].strip()
            phrase = re.sub(r"(?:的|相关|有关|格式|文件|文档|资料|的文章|的研究|吧|呢|吗|\s)+$", "", phrase)
            if item_using:
                phrase = re.sub(r"(?<=[a-zA-Z])\s*(?:模型|方法|法)$", "", phrase)
            terms = []
            for word in _OR.split(phrase):
                word = _strip(word)
                for key, value in quoted.items():
                    word = word.replace(key, value)
                if word and word not in ("中", "里", "内", "的", "并", "在", "再", "都", "有"):
                    terms.append(word)
            if not terms:
                continue
            if len(terms) > 5 or any(len(t) > 120 for t in terms):
                raise ValueError("每项最多 5 个备选短语，每个短语最多 120 字")
            # 处理「使用<方法>的<主题>」句式（如「使用合成控制法的数字经济文件」）
            if (not excluded and item_using and len(terms) == 1 and "的" in terms[0]):
                left_m, right_t = terms[0].split("的", 1)
                left_m = re.sub(r"(?<=[a-zA-Z])\s*(?:模型|方法|法)$", "", left_m.strip())
                right_t = _strip(right_t)
                if len(left_m) >= 2 and len(right_t) >= 2 and right_t not in ("文件", "文档", "资料", "文章", "研究", "论文"):
                    topical_clauses.append(keyword("prefer" if preferred else "method", [left_m]))
                    topical_clauses.append(keyword("prefer" if preferred else "term", [right_t]))
                    continue
            if excluded:
                is_avoid_method = (
                    not had_quote
                    and not literal_excl
                    and (item_using or all(t.casefold() in KNOWN_METHODS for t in terms))
                )
                kind = "avoid_method" if is_avoid_method else "exclude"
            else:
                kind = "method" if item_using else "term"
            if (not excluded and not item_using and not preferred and not had_quote and len(terms) == 1
                    and terms[0].casefold() not in KNOWN_METHODS):
                ana = _ANALYTICAL_HEAD.fullmatch(terms[0])
                if (ana and ana[2].casefold() not in KNOWN_METHODS
                        and ana[1] not in _MODIFIER_PREFIX
                        and not ana[1].endswith(("的", "与", "和", "及", "对", "在"))):
                    topical_clauses.append(keyword("term", [ana[1]]))
                    topical_clauses.append(keyword("term", [ana[2]]))
                    continue
            item = keyword("prefer" if preferred else kind, terms)
            if preferred and item_using:
                item.update(mode="method", label="优先使用 · " + " 或 ".join(terms))
            topical_clauses.append(item)

    # 保持稳定的条件输出顺序：year -> language/format/paper -> topical；
    # 新增硬 language/format 时同时替换冲突的旧硬条件或同维度偏好。
    meta_rank = {"language": 0, "exclude_language": 0, "format": 1, "exclude_format": 1, "paper": 2, "prefer": 1}
    meta_clauses.sort(key=lambda c: (meta_rank.get(c["kind"], 3), 0 if c.get("mode") == "language" else 1))
    for item in [*meta_clauses, *topical_clauses]:
        if item["kind"] in ("language", "format"):
            target_kind = item["kind"]
            clauses = [
                c for c in clauses
                if c["kind"] != target_kind and not (c["kind"] == "prefer" and c.get("mode") == target_kind)
            ]
        add(item)
    if not changed or not any(c["kind"] in ("term", "method", "paper", "format", "year", "language") for c in clauses):
        raise ValueError("请补充要查找的主题、方法或文件格式")
    if len(clauses) > 10:
        raise ValueError("条件超过 10 项，请移除部分条件或新建检索")
    return clauses
