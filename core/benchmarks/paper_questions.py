"""从论文 chunk 生成可机器核验的 silver 问题（样本量/分组/方法/指标）。

每个问题都带：论文资产、版本、页码、最小充分引文、chunk_id、章节、答案、
以及答案所在的组别/单位/条件。问题与答案来自同一句原文，因此可以严格核验；
它们不是人工 Gold，只用于定位「解析 / 召回 / 排序 / 读数」四步瓶颈。

同时生成“论文未报告”的反例问题（如论文没有 BLEU 却问 BLEU），用于测误答率。
"""

from __future__ import annotations

import hashlib
import re

MAX_SENTENCE = 420
MIN_SENTENCE = 40

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])|(?<=[。！？；])")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_SAMPLE_N = re.compile(r"\b[Nn]\s*=\s*(\d[\d,]{0,7})")
_SAMPLE_UNIT = re.compile(
    r"(\d[\d,]{1,7})\s+(participants|patients|subjects|examples|samples|"
    r"documents|sentences|images|instances|pairs|questions|articles|records|"
    r"tweets|reviews|studies|volunteers|annotators|models|datasets)\b",
    re.IGNORECASE)
SAMPLE_UNITS = {"participants", "patients", "subjects", "examples", "samples",
                "documents", "sentences", "images", "instances", "pairs",
                "questions", "articles", "records", "tweets", "reviews",
                "studies", "volunteers", "annotators", "models", "datasets"}
_GROUPS = (
    re.compile(
        r"(\d[\d,]{0,6})\s+(?:participants|patients|subjects)[^.]{0,40}?"
        r"\b(?:in|assigned to|received|were)\s+(?:the\s+)?([a-z][\w\- ]{2,25}?)"
        r"\s+group", re.IGNORECASE),
    re.compile(
        r"\b(group|arm|cohort)\s+([A-Z0-9][\w\-/]{0,15})\s*(?:\(|,|:)?\s*"
        r"(?:n\s*=\s*)?(\d[\d,]{0,6})", re.IGNORECASE),
    re.compile(
        r"\b(experimental|control|treatment|placebo)\s+group[^.]{0,30}?"
        r"(\d[\d,]{0,6})", re.IGNORECASE),
)
_METHOD = re.compile(
    r"(?:we|this work|this paper|our (?:model|approach|method|system))\s+"
    r"(?:use|used|adopt|adopted|employ|employed|train|trained|fine-tune|"
    r"fine-tuned|propose|proposed|introduce|introduced|design|designed)\s+"
    r"([A-Z][A-Za-z0-9][A-Za-z0-9\-_.]{1,30})", re.IGNORECASE)

METRICS = ("accuracy", "macro-f1", "micro-f1", "f1-score", "f1", "precision",
           "recall", "auc", "roc-auc", "bleu", "rouge-1", "rouge-2", "rouge-l",
           "meteor", "bertscore", "exact match", "em", "perplexity")
_SAMPLE_CONTEXT = re.compile(
    r"\b(participants|patients|subjects|examples|samples|documents|sentences|"
    r"images|instances|pairs|questions|articles|records|tweets|reviews|"
    r"volunteers|annotators|datasets|tokens)\b", re.IGNORECASE)
_SAMPLE_BAD = re.compile(
    r"\b(tile|width|dimension|hidden|layers?|batch|beam|epochs?|heads?|"
    r"d_model|precision|float|bits?|embedding|context|truncat\w*|window|"
    r"maximum|max|minimum|min|limit)\b", re.IGNORECASE)
_NUM = re.compile(r"(?<![\w-])(\d{1,3}(?:\.\d+)?)(?![\w-])\s*(%|percent)?",
                  re.IGNORECASE)
_METRIC_WORD = re.compile(
    r"\b(" + "|".join(re.escape(item) for item in
                     sorted(METRICS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE)
_BAD_LEFT = re.compile(r"(versus|vs\.?|than|compared|from|to|between)\s*$|[-−]\s*$",
                       re.IGNORECASE)

_STOP = set("a an the we our this that these those of for on in to and or with "
            "by from as at is are be been using use used paper via towards "
            "toward based without under between into over".split())


def normalize(text: str) -> str:
    """合并 PDF 断行与断词连字符，否则引文会带 `partici-\\npants` 这类噪声。"""
    value = re.sub(r"-\s*\n\s*(?=[a-z])", "", text or "")
    value = re.sub(r"-\s*\n\s*(?=[A-Z])", "-", value)
    value = re.sub(r"\s*\n\s*", " ", value)
    return re.sub(r"\s{2,}", " ", value).strip()


def sentences(text: str) -> list[str]:
    parts = [part.strip() for part in _SENT_SPLIT.split(normalize(text))]
    return [part for part in parts if MIN_SENTENCE <= len(part) <= MAX_SENTENCE]


def _clean_answer(value: str) -> str:
    return value.strip().strip(",;:")


def _group_of(sentence: str, value: str) -> str:
    """给样本量/指标类事实补一个组别线索；拿不到就留空。"""
    parsed = _group_fact(sentence)
    return parsed[1] if parsed else ""


def _condition_of(sentence: str, value: str) -> str:
    if value and value in sentence:
        left = sentence[:sentence.index(value)]
    else:
        left = sentence
    match = re.search(r"\b(?:on|under|with|without|for|using|across)\s+"
                      r"([A-Za-z0-9][\w\-/ ]{1,30})$", left[-60:])
    return match.group(1).strip() if match else ""


def _topic(title: str, limit: int = 6) -> str:
    words = [word for word in re.findall(r"[A-Za-z][A-Za-z\-]{1,}", title or "")
             if word.lower() not in _STOP]
    return " ".join(words[:limit])


def _dataset_hint(sentence: str) -> str:
    # 关键词大小写不敏感，但数据集名必须大写开头，避免把 "on two" 当成数据集。
    match = re.search(
        r"\b(?i:on|dataset|benchmark|corpus|test set of|evaluated on)\s+"
        r"(?:the\s+)?([A-Z][A-Za-z0-9\-]{2,24})", sentence)
    if match:
        return match.group(1)
    return ""


def _model_hint(sentence: str, value: str) -> str:
    """答案数字前面最近的大写/连字符标识，作为问句里的模型名。"""
    index = sentence.find(value) if value else -1
    left = sentence[:index] if index > 0 else sentence
    tokens = re.findall(r"\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9.]+)+\b|"
                        r"\b[A-Z][A-Za-z0-9]{2,}\b", left)
    skip = {"The", "We", "Our", "This", "Table", "Figure", "Section", "In",
            "On", "For", "Using", "With", "Additionally", "However"}
    for token in reversed(tokens):
        if token not in skip:
            return token[:40]
    return ""


def _anchors(sentence: str, answer: str, limit: int = 5) -> str:
    """从原句提取检索锚点（去掉答案数字与停用词），让问题仍可被词法检索命中。"""
    value = sentence.replace(answer, " ") if answer else sentence
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", value)
    picked: list[str] = []
    for token in tokens:
        low = token.lower()
        if low in _STOP or low in picked:
            continue
        picked.append(low)
        if len(picked) >= limit:
            break
    return " ".join(picked)


def _fact(kind: str, chunk: dict, section: dict, sentence: str, *,
          answer: str, unit: str, group: str, condition: str,
          query_en: str, query_zh: str, extra: dict | None = None) -> dict:
    digest = hashlib.sha1(
        f"{chunk.get('chunk_id')}|{kind}|{sentence}".encode("utf-8")).hexdigest()[:12]
    return {
        "question_id": f"q_{digest}",
        "type": kind,
        "answerable": True,
        "query": query_en,
        "query_zh": query_zh,
        "answer": answer,
        "unit": unit,
        "group": group,
        "condition": condition,
        "quote": sentence,
        "page": chunk.get("page"),
        "chunk_id": chunk.get("chunk_id"),
        "section_title": section.get("title"),
        "section_kind": section.get("kind"),
        "extra": extra or {},
    }


def _group_fact(sentence: str) -> tuple[str, str] | None:
    """只接受“计数 + 组别”紧邻的写法；返回 (人数, 组别)。"""
    for index, pattern in enumerate(_GROUPS):
        match = pattern.search(sentence)
        if not match:
            continue
        if index == 0:
            answer, label = match.group(1), match.group(2)
        elif index == 1:
            answer, label = match.group(3), match.group(2)
        else:
            answer, label = match.group(2), match.group(1)
        try:
            count = int(answer.replace(",", ""))
        except ValueError:
            continue
        if count < 2:
            continue
        return str(count), label.strip()[:30]
    return None


def _sample_fact(sentence: str) -> tuple[str, str] | None:
    if _SAMPLE_BAD.search(sentence):
        return None
    match = _SAMPLE_UNIT.search(sentence)
    if match:
        answer, unit = _clean_answer(match.group(1)), match.group(2).lower()
    else:
        match = _SAMPLE_N.search(sentence)
        if not match or not _SAMPLE_CONTEXT.search(sentence):
            return None
        answer, unit = _clean_answer(match.group(1)), "samples"
    try:
        if int(answer.replace(",", "")) < 10:
            return None
    except ValueError:
        return None
    index = sentence.find(answer)
    if index > 0 and re.search(r"\d[\d,]*,\s*(?:and\s+)?$",
                               sentence[max(0, index - 30):index]):
        return None
    return answer, unit


_TABLE_REF = re.compile(r"\b(?:Table|Figure|Fig\.)\s*\d+")
_ACHIEVE = re.compile(r"achiev|reache|obtain|scor|yield|report|improv|"
                      r"outperform|gain", re.IGNORECASE)


def _achievement_context(sentence: str, value: str) -> bool:
    """数值前 120 字符里要有“达到/报告”类动词，避免把表头或编号当结果。"""
    index = sentence.find(value) if value else -1
    left = sentence[:index] if index > 0 else sentence
    return bool(_ACHIEVE.search(left[-120:]))


def _metric_fact(sentence: str) -> tuple[str, str, str] | None:
    """选离指标名最近的数字；跳过 versus/than 之后与年份。"""
    if _TABLE_REF.search(sentence):
        return None
    compact = re.sub(r"\s+", "", sentence)
    if len(compact) >= 100 and sum(
            char.isdigit() for char in compact) / len(compact) > 0.25:
        return None
    best = None
    for metric in _METRIC_WORD.finditer(sentence):
        name = metric.group(1).lower()
        for number in _NUM.finditer(sentence):
            value = number.group(1)
            if re.fullmatch(r"(19|20)\d{2}", value):
                continue
            left = sentence[max(0, number.start() - 16):number.start()]
            if _BAD_LEFT.search(left):
                continue
            # “600, 250, and 153 participants”这种并列里，取哪一个都是猜。
            if re.search(r"\d[\d,]*,\s*(?:and\s+)?$", left):
                continue
            if number.start() >= metric.end():
                gap = number.start() - metric.end()
                rank = (0, gap)
            elif number.end() <= metric.start():
                gap = metric.start() - number.end()
                rank = (1, gap)
            else:
                continue
            if gap > 24:
                continue
            if best is None or rank < best[0]:
                best = (rank, name, value, number.group(2))
    if best is None:
        return None
    _, name, value, percent = best
    return name, _clean_answer(value), ("%" if percent else name)


def facts_from_chunk(chunk: dict, section: dict, title: str) -> list[dict]:
    """从一个 chunk 抽出至多四类事实，每类只保留第一条。"""
    found: dict[str, dict] = {}
    topic = _topic(title)
    for sentence in sentences(chunk.get("text") or ""):
        if "references" in (section.get("kind") or ""):
            continue
        if "sample" not in found:
            parsed = _sample_fact(sentence)
            if parsed:
                answer, unit = parsed
                anchor = _anchors(sentence, answer) or topic[:40]
                found["sample_size"] = _fact(
                    "sample_size", chunk, section, sentence, answer=answer,
                    unit=unit, group=_group_of(sentence, answer),
                    condition=_condition_of(sentence, answer),
                    query_en=f"How many {unit} are used for {anchor}?",
                    query_zh=f"{anchor} 的样本量（{unit}）是多少？")
        if "metric" not in found:
            parsed = _metric_fact(sentence)
            if parsed:
                metric, answer, unit = parsed
                dataset = _dataset_hint(sentence)
                model = _model_hint(sentence, answer)
                # 人工复核反馈：没有明确对象/数据集的指标值无法判定归属，直接不生成。
                if (model and dataset and _achievement_context(sentence, answer)
                        and model != dataset):
                    anchor = _anchors(sentence, answer, limit=4) or topic[:30]
                    subject = f"{model} on {dataset}"
                    query_en = f"What {metric} is reported for {subject}?"
                    query_zh = f"{subject} 的 {metric} 是多少？"
                    found["metric"] = _fact(
                        "metric", chunk, section, sentence, answer=answer,
                        unit=unit, group=_group_of(sentence, answer),
                        condition=_condition_of(sentence, answer),
                        query_en=query_en, query_zh=query_zh,
                        extra={"metric": metric, "dataset": dataset,
                               "model": model, "anchor": anchor})
        if "method" not in found:
            match = _METHOD.search(sentence)
            if match:
                answer = _clean_answer(match.group(1))
                # 只保留像方法名的专有名词，避免 preregistered / character 这类修饰词。
                if re.fullmatch(r"[A-Z][A-Za-z0-9\-\.]{1,20}", answer):
                    anchor = _anchors(sentence, answer, limit=4) or topic[:30]
                    found["method"] = _fact(
                        "method", chunk, section, sentence, answer=answer,
                        unit="method", group="", condition="",
                        query_en=f"What method is used for {anchor}?",
                        query_zh=f"{anchor} 使用了什么方法？")
    return list(found.values())


def dedupe(facts: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    kept = []
    for fact in facts:
        key = (fact["type"], fact["answer"],
               re.sub(r"\W+", "", (fact["quote"] or "").lower())[:120])
        if key in seen:
            continue
        seen.add(key)
        kept.append(fact)
    return kept


_SECTION_ORDER = {"abstract": 0, "results": 1, "methods": 2, "other": 3}


def build_for_paper(chunks: list[dict], sections: list[dict],
                    mapping: dict[str, str], title: str,
                    max_per_type: int = 3) -> list[dict]:
    """每篇论文每类最多取 max_per_type 条，按 abstract→results→methods 排序。"""
    section_of = {section["section_id"]: section for section in sections}
    ordered = sorted(chunks, key=lambda item: _SECTION_ORDER.get(
        section_of[mapping[item["chunk_id"]]]["kind"], 9))
    found: list[dict] = []
    counts: dict[str, int] = {}
    for chunk in ordered:
        section = section_of[mapping[chunk["chunk_id"]]]
        if section["kind"] not in _SECTION_ORDER:
            continue
        for fact in facts_from_chunk(chunk, section, title):
            if counts.get(fact["type"], 0) >= max_per_type:
                continue
            counts[fact["type"]] = counts.get(fact["type"], 0) + 1
            found.append(fact)
    return dedupe(found)


def missing_type_fact(paper: dict, present: set[str]) -> dict | None:
    """为论文挑一个未报告的指标，生成不可答题（答案为空）。"""
    candidates = [item for item in ("bleu", "rouge-l", "auc", "f1", "accuracy")
                  if item not in present]
    if not candidates:
        return None
    metric = candidates[0]
    digest = hashlib.sha1(f"{paper['version_id']}|absent|{metric}".encode("utf-8")
                          ).hexdigest()[:12]
    return {
        "question_id": f"q_absent_{digest}",
        "type": "absent",
        "answerable": False,
        "query": f"What {metric} does {paper.get('topic') or 'the paper'} report?",
        "query_zh": f"{paper.get('topic') or '这篇论文'} 报告的 {metric} 是多少？",
        "answer": "",
        "unit": metric,
        "group": "",
        "condition": "",
        "quote": "",
        "page": None,
        "chunk_id": None,
        "section_title": "",
        "section_kind": "",
        "extra": {"metric": metric},
    }
